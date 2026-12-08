from datetime import date, timedelta

from ..models import AppSetting, Asset, EnergyRecord, db
from .energy_service import (
    _parse_holiday_dates,
    estimate_daily_kwh_for_date,
    get_emission_factor,
)

# Kept for backward-compatible imports; calculations read from AppSetting via get_emission_factor().
EMISSION_FACTOR = float(AppSetting.emission_factor.default.arg)


def daily_energy(asset):
    """Estimate daily energy (kWh) and carbon emissions (kg CO2) from rated specs."""
    watts = asset.rated_watts or 0.0
    hours = asset.daily_hours or 0.0
    kwh = watts * hours / 1000.0
    factor = get_emission_factor()
    return round(kwh, 3), round(kwh * factor, 3)


def carbon_from_kwh(kwh, emission_factor=None):
    """Compute kg CO2 emissions for a measured or estimated kWh value."""
    factor = float(emission_factor) if emission_factor is not None else get_emission_factor()
    return round(float(kwh) * factor, 3)


def generate_daily_records(target_date=None, telemetry=None):
    """Write one EnergyRecord per operational asset for target_date.

    Uses telemetry kWh (source='metered') if provided for an asset, otherwise
    uses rated_watts * daily_hours / 1000 (source='estimated'). Safe to run twice
    for the same date.
    """
    record_date = target_date or date.today()
    factor = get_emission_factor()
    telemetry = telemetry or {}
    operational_assets = Asset.query.filter(
        Asset.status.in_(["Active", "Repair"])
    ).all()

    existing_asset_ids = {
        row[0]
        for row in db.session.query(EnergyRecord.asset_id)
        .filter(EnergyRecord.date == record_date)
        .all()
    }

    created = 0
    for asset in operational_assets:
        if asset.asset_id in existing_asset_ids:
            continue
        if asset.asset_id in telemetry:
            kwh = round(float(telemetry[asset.asset_id]), 3)
            co2 = carbon_from_kwh(kwh, emission_factor=factor)
            rec_source = "metered"
        else:
            watts = asset.rated_watts or 0.0
            hours = asset.daily_hours or 0.0
            if watts <= 0 or hours <= 0:
                continue
            kwh = round(watts * hours / 1000.0, 3)
            co2 = carbon_from_kwh(kwh, emission_factor=factor)
            rec_source = "estimated"

        db.session.add(
            EnergyRecord(
                asset_id=asset.asset_id,
                date=record_date,
                power_consumption=kwh,
                carbon_emission=co2,
                source=rec_source,
                emission_factor_used=factor,
                backfilled=False,
            )
        )
        created += 1

    if created:
        db.session.commit()
    return created


def upsert_manual_reading(asset, record_date, kwh):
    """Create or update a single day's EnergyRecord from a manual meter reading."""
    factor = get_emission_factor()
    kwh_val = round(float(kwh), 3)
    co2_val = carbon_from_kwh(kwh_val, emission_factor=factor)

    existing = EnergyRecord.query.filter_by(
        asset_id=asset.asset_id, date=record_date
    ).first()
    if existing:
        existing.power_consumption = kwh_val
        existing.carbon_emission = co2_val
        existing.source = "metered"
        existing.emission_factor_used = factor
        existing.backfilled = False
        record = existing
    else:
        record = EnergyRecord(
            asset_id=asset.asset_id,
            date=record_date,
            power_consumption=kwh_val,
            carbon_emission=co2_val,
            source="metered",
            emission_factor_used=factor,
            backfilled=False,
        )
        db.session.add(record)

    db.session.commit()
    return record


def seed_energy_history(days=90, end_date=None):
    """Seed `days` days of historical EnergyRecord data deterministically and idempotently."""
    ref_end = end_date or date.today()
    factor_val = get_emission_factor()
    holiday_dates = _parse_holiday_dates()
    assets = Asset.query.order_by(Asset.asset_id).all()
    if not assets:
        return 0

    existing_pairs = set(
        db.session.query(EnergyRecord.asset_id, EnergyRecord.date).all()
    )

    to_insert = []
    for asset in assets:
        base_kwh, _ = daily_energy(asset)
        if base_kwh <= 0:
            continue

        # Operational assets log all `days` days; retired/e-waste assets log earlier history.
        if asset.status == "Disposed":
            day_offsets = range(days - 1, 29, -1)
        elif asset.status == "E-waste":
            day_offsets = range(days - 1, 13, -1)
        else:
            day_offsets = range(days - 1, -1, -1)

        for offset in day_offsets:
            rec_date = ref_end - timedelta(days=offset)
            if (asset.asset_id, rec_date) in existing_pairs:
                continue

            kwh = estimate_daily_kwh_for_date(asset, rec_date, holiday_dates=holiday_dates)
            co2 = carbon_from_kwh(kwh, emission_factor=factor_val)
            to_insert.append(
                EnergyRecord(
                    asset_id=asset.asset_id,
                    date=rec_date,
                    power_consumption=kwh,
                    carbon_emission=co2,
                    source="estimated",
                    emission_factor_used=factor_val,
                    backfilled=False,
                )
            )

    if to_insert:
        db.session.bulk_save_objects(to_insert)
        db.session.commit()
    return len(to_insert)
