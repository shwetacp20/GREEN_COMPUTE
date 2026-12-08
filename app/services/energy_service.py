"""Single-source-of-truth energy series, catch-up, emission settings, audit, and backfill."""

import logging
import random
from datetime import date, timedelta
from types import SimpleNamespace

from flask import current_app, has_app_context
from sqlalchemy import func

from ..models import AppSetting, Asset, EnergyRecord, db

logger = logging.getLogger(__name__)


def get_emission_settings():
    """Return the Admin Settings row, creating a placeholder row if missing."""
    if not has_app_context():
        default_factor = float(AppSetting.emission_factor.default.arg)
        default_source = str(AppSetting.factor_source.default.arg)
        default_year = int(AppSetting.factor_year.default.arg)
        return SimpleNamespace(
            emission_factor=default_factor,
            factor_source=default_source,
            factor_year=default_year,
            is_placeholder=True,
        )

    setting = AppSetting.query.order_by(AppSetting.setting_id.asc()).first()
    if setting is None:
        setting = AppSetting(is_placeholder=True)
        db.session.add(setting)
        db.session.commit()
    return setting


def get_emission_factor():
    """Return the active kg CO2 / kWh emission factor from Admin Settings."""
    return float(get_emission_settings().emission_factor)


def _parse_holiday_dates(holidays=None):
    """Return a set of holiday date objects from argument or ENERGY_HOLIDAYS config."""
    raw = holidays
    if raw is None and has_app_context():
        raw = current_app.config.get("ENERGY_HOLIDAYS", ())
    parsed = set()
    for item in raw or ():
        if isinstance(item, date):
            parsed.add(item)
        elif isinstance(item, str):
            try:
                parsed.add(date.fromisoformat(item.strip()))
            except ValueError:
                continue
    return parsed


def estimate_daily_kwh_for_date(asset, rec_date, holiday_dates=None):
    """Estimate daily kWh for an asset on rec_date with weekday/weekend pattern and seeded jitter.

    24-hour devices (daily_hours >= 24) have no weekend drop. Other devices drop
    to 20-40% of baseline on weekends/holidays, with +/-5% seeded daily variation.
    """
    watts = asset.rated_watts or 0.0
    hours = asset.daily_hours or 0.0
    base_kwh = (float(watts) * float(hours)) / 1000.0
    if base_kwh <= 0:
        return 0.0

    rng = random.Random(f"green-compute-{asset.asset_id}-{rec_date.isoformat()}")
    is_24h = float(hours) >= 24.0
    is_off_day = (not is_24h) and (
        rec_date.weekday() >= 5 or rec_date in (holiday_dates or set())
    )
    level = rng.uniform(0.20, 0.40) if is_off_day else 1.0
    jitter = rng.uniform(0.95, 1.05)
    return round(base_kwh * level * jitter, 3)


def create_initial_energy_record(asset, today=None, commit=True):
    """Create today's baseline EnergyRecord when a new asset is registered."""
    if not asset or not asset.asset_id:
        return None
    if asset.rated_watts is None or asset.rated_watts <= 0:
        return None
    if asset.daily_hours is None or asset.daily_hours <= 0:
        return None

    rec_date = today or date.today()
    existing = EnergyRecord.query.filter_by(
        asset_id=asset.asset_id, date=rec_date
    ).first()
    if existing is not None:
        return existing

    factor = get_emission_factor()
    kwh = round((float(asset.rated_watts) * float(asset.daily_hours)) / 1000.0, 3)
    co2 = round(kwh * factor, 3)
    record = EnergyRecord(
        asset_id=asset.asset_id,
        date=rec_date,
        power_consumption=kwh,
        carbon_emission=co2,
        source="estimated",
        emission_factor_used=factor,
        backfilled=False,
    )
    db.session.add(record)
    if commit:
        db.session.commit()
    return record


def _service_end_date_for_asset(asset, ref_today):
    """Return the last date the asset was in service, or None if already retired with no date."""
    if asset.status in ("Active", "Repair"):
        return ref_today

    if asset.status in ("E-waste", "Disposed"):
        candidates = []
        disposal = asset.disposal
        if disposal is not None:
            if disposal.disposal_date:
                candidates.append(disposal.disposal_date)
            if disposal.storage_start:
                candidates.append(disposal.storage_start)
            for log in disposal.logs:
                if log.changed_at:
                    candidates.append(log.changed_at.date())
        if not candidates:
            return None
        return min(ref_today, min(candidates))

    return None


def _build_catchup_rows_for_asset(
    asset,
    existing_dates,
    ref_today,
    factor,
    holiday_dates,
):
    """Return new EnergyRecord objects needed to catch an asset up to its service end date."""
    if asset.rated_watts is None or asset.rated_watts <= 0:
        return []
    if asset.daily_hours is None or asset.daily_hours <= 0:
        return []

    end_date = _service_end_date_for_asset(asset, ref_today)
    if end_date is None:
        return []

    if existing_dates:
        start_date = max(existing_dates) + timedelta(days=1)
    else:
        start_date = asset.purchase_date or ref_today

    if asset.purchase_date and start_date < asset.purchase_date:
        start_date = asset.purchase_date

    if start_date > end_date:
        return []

    new_rows = []
    total_days = (end_date - start_date).days + 1
    for offset in range(total_days):
        rec_date = start_date + timedelta(days=offset)
        if rec_date in existing_dates:
            continue
        kwh = estimate_daily_kwh_for_date(asset, rec_date, holiday_dates=holiday_dates)
        co2 = round(kwh * factor, 3)
        new_rows.append(
            EnergyRecord(
                asset_id=asset.asset_id,
                date=rec_date,
                power_consumption=kwh,
                carbon_emission=co2,
                source="estimated",
                emission_factor_used=factor,
                backfilled=False,
            )
        )
    return new_rows


def ensure_energy_up_to_date(asset, today=None, holidays=None):
    """Create missing daily EnergyRecord rows from last record (or purchase date) up to today.

    Uses bulk insert, is safe to call repeatedly, never overwrites existing rows,
    and never writes rows before creation/purchase date or after the asset left service.
    """
    if asset is None or not asset.asset_id:
        return 0

    ref_today = today or date.today()
    factor = get_emission_factor()
    holiday_dates = _parse_holiday_dates(holidays)
    existing_dates = {
        row[0]
        for row in db.session.query(EnergyRecord.date)
        .filter(
            EnergyRecord.asset_id == asset.asset_id,
            EnergyRecord.date.isnot(None),
        )
        .all()
    }
    to_insert = _build_catchup_rows_for_asset(
        asset=asset,
        existing_dates=existing_dates,
        ref_today=ref_today,
        factor=factor,
        holiday_dates=holiday_dates,
    )
    if to_insert:
        db.session.bulk_save_objects(to_insert)
        db.session.commit()
    return len(to_insert)


def ensure_all_energy_up_to_date(today=None, holidays=None):
    """Bulk catch-up for all assets (used on Dashboard load)."""
    ref_today = today or date.today()
    factor = get_emission_factor()
    holiday_dates = _parse_holiday_dates(holidays)

    existing_by_asset = {}
    for aid, rec_date in (
        db.session.query(EnergyRecord.asset_id, EnergyRecord.date)
        .filter(EnergyRecord.date.isnot(None))
        .all()
    ):
        existing_by_asset.setdefault(aid, set()).add(rec_date)

    to_insert = []
    for asset in Asset.query.order_by(Asset.asset_id.asc()).all():
        to_insert.extend(
            _build_catchup_rows_for_asset(
                asset=asset,
                existing_dates=existing_by_asset.get(asset.asset_id, set()),
                ref_today=ref_today,
                factor=factor,
                holiday_dates=holiday_dates,
            )
        )

    if to_insert:
        db.session.bulk_save_objects(to_insert)
        db.session.commit()
    return len(to_insert)


def _classify_record_status(rec):
    """Classify an EnergyRecord row, treating NULL source/backfilled as estimated."""
    rec_source = getattr(rec, "source", None)
    is_backfilled = bool(getattr(rec, "backfilled", False))
    if rec_source == "metered":
        return "metered"
    if is_backfilled:
        return "backfilled"
    return "estimated"


def get_energy_series(asset, days=30, today=None):
    """Return the single-source-of-truth daily energy series and baseline for an asset.

    Always returns recorded rows if any exist, fills gaps with projected baseline when
    rated_watts and daily_hours are > 0, or returns an instructional message and logs
    to the terminal when no data can be shown. Does not persist projected days.
    """
    settings = get_emission_settings()
    factor = float(settings.emission_factor)
    has_real_source = (
        not settings.is_placeholder
        and bool(settings.factor_source)
        and bool(settings.factor_year)
    )
    factor_text = (
        f"Factor: {factor} kg CO2/kWh ({settings.factor_source}, {settings.factor_year})"
        if has_real_source
        else f"Factor: {factor} kg CO2/kWh (placeholder, not an official value)"
    )

    watts = asset.rated_watts
    hours = asset.daily_hours
    has_valid_specs = (
        watts is not None and watts > 0 and hours is not None and hours > 0
    )

    ref_date = today or date.today()
    start_date = ref_date - timedelta(days=days - 1)

    rows = (
        EnergyRecord.query.filter(
            EnergyRecord.asset_id == asset.asset_id,
            EnergyRecord.date >= start_date,
            EnergyRecord.date <= ref_date,
        )
        .order_by(EnergyRecord.date.asc())
        .all()
    )
    by_date = {r.date: r for r in rows if r.date is not None}

    if not has_valid_specs and not by_date:
        reason = (
            f"Energy series empty for asset #{asset.asset_id} ({asset.asset_name}): "
            f"missing or non-positive rated_watts ({watts}) / daily_hours ({hours}) "
            "and no EnergyRecord rows in window."
        )
        logger.warning(reason)
        if has_app_context():
            current_app.logger.warning(reason)
        return {
            "has_series": False,
            "missing_specs": True,
            "message": "Add rated watts and daily hours to see an energy estimate",
            "all_projected": False,
            "has_recorded": False,
            "has_backfilled": False,
            "dates": [],
            "short_dates": [],
            "recorded_estimated_kwh": [],
            "recorded_metered_kwh": [],
            "recorded_backfilled_kwh": [],
            "projected_kwh": [],
            "kwh": [],
            "co2": [],
            "points": [],
            "legend_items": [],
            "baseline_kwh": None,
            "baseline_co2": None,
            "badge": "estimated",
            "emission_factor": factor,
            "factor_source": settings.factor_source,
            "factor_year": settings.factor_year,
            "is_placeholder": not has_real_source,
            "factor_text": factor_text,
        }

    baseline_kwh = (
        round((float(watts) * float(hours)) / 1000.0, 3) if has_valid_specs else None
    )
    baseline_co2 = (
        round(baseline_kwh * factor, 3) if baseline_kwh is not None else None
    )

    points = []
    if has_valid_specs:
        for offset in range(days):
            d = start_date + timedelta(days=offset)
            rec = by_date.get(d)
            if rec is not None:
                kwh = round(float(rec.power_consumption or 0.0), 3)
                co2 = round(float(rec.carbon_emission or 0.0), 3)
                status = _classify_record_status(rec)
            else:
                kwh = baseline_kwh
                co2 = baseline_co2
                status = "projected"

            points.append(
                {
                    "date": d.isoformat(),
                    "short_date": d.strftime("%d %b"),
                    "kwh": kwh,
                    "co2": co2,
                    "status": status,
                }
            )
    else:
        for d in sorted(by_date.keys()):
            rec = by_date[d]
            points.append(
                {
                    "date": d.isoformat(),
                    "short_date": d.strftime("%d %b"),
                    "kwh": round(float(rec.power_consumption or 0.0), 3),
                    "co2": round(float(rec.carbon_emission or 0.0), 3),
                    "status": _classify_record_status(rec),
                }
            )

    recorded_points = [p for p in points if p["status"] != "projected"]
    has_recorded_estimated = any(p["status"] == "estimated" for p in points)
    has_recorded_metered = any(p["status"] == "metered" for p in points)
    has_backfilled = any(p["status"] == "backfilled" for p in points)
    has_projected = any(p["status"] == "projected" for p in points)
    has_recorded = bool(recorded_points)
    all_projected = has_projected and not has_recorded

    legend_items = []
    if has_recorded_estimated:
        legend_items.append(
            {
                "key": "estimated",
                "label": "Recorded (estimated)",
                "style": "solid",
                "color": "#1F7A4D",
            }
        )
    if has_recorded_metered:
        legend_items.append(
            {
                "key": "metered",
                "label": "Recorded (metered)",
                "style": "solid",
                "color": "#0284C7",
            }
        )
    if has_backfilled:
        legend_items.append(
            {
                "key": "backfilled",
                "label": "Recorded (backfilled)",
                "style": "solid",
                "color": "#34D399",
            }
        )
    if has_projected:
        legend_items.append(
            {
                "key": "projected",
                "label": "Projected from rated power",
                "style": "dashed",
                "color": "#94A3B8",
            }
        )

    projected_kwh = [p["kwh"] if p["status"] == "projected" else None for p in points]
    last_recorded_idx = None
    for idx, p in enumerate(points):
        if p["status"] != "projected":
            last_recorded_idx = idx
    if (
        last_recorded_idx is not None
        and last_recorded_idx + 1 < len(points)
        and points[last_recorded_idx + 1]["status"] == "projected"
    ):
        projected_kwh[last_recorded_idx] = points[last_recorded_idx]["kwh"]

    badge = (
        "metered"
        if recorded_points and all(p["status"] == "metered" for p in recorded_points)
        else "estimated"
    )

    return {
        "has_series": True,
        "missing_specs": not has_valid_specs,
        "message": None,
        "all_projected": all_projected,
        "has_recorded": has_recorded,
        "has_backfilled": has_backfilled,
        "dates": [p["date"] for p in points],
        "short_dates": [p["short_date"] for p in points],
        "recorded_estimated_kwh": [
            p["kwh"] if p["status"] == "estimated" else None for p in points
        ],
        "recorded_metered_kwh": [
            p["kwh"] if p["status"] == "metered" else None for p in points
        ],
        "recorded_backfilled_kwh": [
            p["kwh"] if p["status"] == "backfilled" else None for p in points
        ],
        "projected_kwh": projected_kwh,
        "kwh": [p["kwh"] for p in points],
        "co2": [p["co2"] for p in points],
        "points": points,
        "legend_items": legend_items,
        "baseline_kwh": baseline_kwh,
        "baseline_co2": baseline_co2,
        "badge": badge,
        "emission_factor": factor,
        "factor_source": settings.factor_source,
        "factor_year": settings.factor_year,
        "is_placeholder": not has_real_source,
        "factor_text": factor_text,
    }


def audit_energy_assets():
    """Return assets with no EnergyRecord rows or missing rated_watts/daily_hours."""
    counts = dict(
        db.session.query(EnergyRecord.asset_id, func.count(EnergyRecord.energy_id))
        .group_by(EnergyRecord.asset_id)
        .all()
    )
    findings = []
    for asset in Asset.query.order_by(Asset.asset_id.asc()).all():
        record_count = int(counts.get(asset.asset_id, 0))
        missing_specs = (
            asset.rated_watts is None
            or asset.rated_watts <= 0
            or asset.daily_hours is None
            or asset.daily_hours <= 0
        )
        if record_count == 0 or missing_specs:
            findings.append(
                {
                    "asset": asset,
                    "record_count": record_count,
                    "missing_specs": missing_specs,
                }
            )
    return findings


def backfill_energy_records(days=30, missing_only=True, end_date=None, holidays=None):
    """Backfill realistic estimated EnergyRecord rows without overwriting existing rows."""
    ref_end = end_date or date.today()
    factor = get_emission_factor()
    holiday_dates = _parse_holiday_dates(holidays)
    existing_pairs = set(
        db.session.query(EnergyRecord.asset_id, EnergyRecord.date).all()
    )
    assets_with_records = {aid for aid, _ in existing_pairs}

    to_insert = []
    for asset in Asset.query.order_by(Asset.asset_id.asc()).all():
        if asset.rated_watts is None or asset.rated_watts <= 0:
            continue
        if asset.daily_hours is None or asset.daily_hours <= 0:
            continue
        if missing_only and asset.asset_id in assets_with_records:
            continue

        for offset in range(days - 1, -1, -1):
            rec_date = ref_end - timedelta(days=offset)
            if (asset.asset_id, rec_date) in existing_pairs:
                continue
            kwh = estimate_daily_kwh_for_date(asset, rec_date, holiday_dates=holiday_dates)
            co2 = round(kwh * factor, 3)
            to_insert.append(
                EnergyRecord(
                    asset_id=asset.asset_id,
                    date=rec_date,
                    power_consumption=kwh,
                    carbon_emission=co2,
                    source="estimated",
                    emission_factor_used=factor,
                    backfilled=True,
                )
            )

    if to_insert:
        db.session.bulk_save_objects(to_insert)
        db.session.commit()
    return len(to_insert)
