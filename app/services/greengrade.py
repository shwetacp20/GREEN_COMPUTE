"""Green-Grade sustainability scoring service (0-100 scale, grades A-E).

Weighting rationale (total = 100 points):
- Energy efficiency (40 points / 40%): Operational electricity consumption
  dominates a lab asset's ongoing carbon footprint and utility cost, so it
  carries the largest weight. Comparing an asset's average daily kWh against
  its department peer average rewards low-power hardware and efficient usage
  schedules without penalizing compute-heavy labs unfairly.
- Lifespan utilization (30 points / 30%): Manufacturing IT hardware carries
  high embodied carbon. Keeping equipment in service toward its expected
  lifespan amortizes that embodied footprint and earns up to 30 points.
- Maintenance burden (20 points / 20%): Frequent repairs indicate reliability
  degradation, downtime, and replacement-part waste. Scoring penalizes high
  annualized repair frequency while flooring age at 0.5 years so new assets
  are not disproportionately penalized.
- Circularity / active retention (10 points / 10%): Keeping assets Active or
  in Repair (10 points) rather than discarding them to E-waste or Disposed
  (5 points) reflects circular-economy retention.
"""

from datetime import date

from sqlalchemy import func

from ..models import Asset, EnergyRecord, LabClosure, Maintenance, db
from .energy_calc import daily_energy
from .energy_service import _parse_holiday_dates, is_working_day


def green_score_breakdown(asset, avg_daily_kwh, dept_avg_kwh, maint_count, today=None):
    """Compute the 0-100 Green-Grade score and component breakdown for an asset.

    Weights (total = 100):
    1. Energy efficiency (40): compares `avg_daily_kwh` to `dept_avg_kwh`.
       Ratio <= 1.0 earns 40 points; ratio >= 2.0 earns 0 points.
    2. Lifespan utilization (30): rewards approaching `expected_life_years`
       (`min(30, 30 * age_years / expected_life_years)`).
    3. Maintenance burden (20): penalizes frequent repairs per year
       (`max(0, 20 - 5 * (maint_count / max(age_years, 0.5)))`).
    4. Circularity (10): 10 points when status is `Active` or `Repair`,
       5 points otherwise (`E-waste` or `Disposed`).
    """
    ref_date = today or date.today()

    # 1) Energy efficiency (40)
    ratio = (avg_daily_kwh / dept_avg_kwh) if dept_avg_kwh else 1.0
    energy = max(0.0, min(40.0, 40.0 * (2.0 - ratio) if ratio > 1.0 else 40.0))

    # 2) Lifespan utilization (30)
    if asset.purchase_date:
        age = max(0.0, (ref_date - asset.purchase_date).days / 365.0)
    else:
        age = 0.0
    expected_life = (
        asset.expected_life_years
        if asset.expected_life_years and asset.expected_life_years > 0
        else 5
    )
    life = min(30.0, 30.0 * age / expected_life)

    # 3) Maintenance burden (20)
    per_year = maint_count / max(age, 0.5)
    maint = max(0.0, 20.0 - 5.0 * per_year)

    # 4) Circularity (10)
    circ = 10.0 if asset.status in ("Active", "Repair") else 5.0

    total = round(energy + life + maint + circ, 1)
    return {
        "score": total,
        "grade": grade(total),
        "energy": round(energy, 1),
        "life": round(life, 1),
        "maint": round(maint, 1),
        "circ": round(circ, 1),
    }


def green_score(asset, avg_daily_kwh, dept_avg_kwh, maint_count, today=None):
    """Calculate the 0-100 Green-Grade score for an asset.

    See `green_score_breakdown` and module docstring for the 40/30/20/10
    component weights and justification.
    """
    return green_score_breakdown(
        asset, avg_daily_kwh, dept_avg_kwh, maint_count, today=today
    )["score"]


def grade(score):
    """Map a 0-100 Green-Grade score to a letter grade (A through E)."""
    if score >= 80:
        return "A"
    if score >= 65:
        return "B"
    if score >= 50:
        return "C"
    if score >= 35:
        return "D"
    return "E"


def _working_day_avgs_for_assets(assets):
    """Return ({asset_id: working_avg_kwh}, {dept_id: working_avg_kwh}) excluding closures & weekends."""
    asset_ids = [a.asset_id for a in assets if a.asset_id is not None]
    if not asset_ids:
        return {}, {}

    rows = (
        db.session.query(
            EnergyRecord.asset_id,
            Asset.dept_id,
            EnergyRecord.date,
            EnergyRecord.power_consumption,
        )
        .join(Asset, EnergyRecord.asset_id == Asset.asset_id)
        .filter(
            EnergyRecord.date.isnot(None),
            EnergyRecord.power_consumption.isnot(None),
        )
        .all()
    )
    if not rows:
        return {}, {}

    min_date = min(r[2] for r in rows)
    max_date = max(r[2] for r in rows)
    closures = LabClosure.query.filter(
        LabClosure.start_date <= max_date,
        LabClosure.end_date >= min_date,
    ).all()
    holiday_dates = _parse_holiday_dates()

    asset_work = {}
    asset_all = {}
    dept_work = {}
    dept_all = {}

    for aid, did, rec_date, kwh in rows:
        val = float(kwh)
        asset_all.setdefault(aid, []).append(val)
        if did is not None:
            dept_all.setdefault(did, []).append(val)

        if is_working_day(rec_date, dept_id=did, closures=closures, holiday_dates=holiday_dates):
            asset_work.setdefault(aid, []).append(val)
            if did is not None:
                dept_work.setdefault(did, []).append(val)

    asset_avg_map = {}
    for aid, vals in asset_all.items():
        chosen = asset_work.get(aid) or vals
        asset_avg_map[aid] = sum(chosen) / len(chosen)

    dept_avg_map = {}
    for did, vals in dept_all.items():
        chosen = dept_work.get(did) or vals
        dept_avg_map[did] = sum(chosen) / len(chosen)

    return asset_avg_map, dept_avg_map


def get_asset_green_metrics(asset, today=None):
    """Fetch working-day energy/maintenance aggregates for `asset` and return Green-Grade."""
    peers = [asset]
    if asset.dept_id is not None:
        peers = Asset.query.filter_by(dept_id=asset.dept_id).all() or [asset]

    asset_avg_map, dept_avg_map = _working_day_avgs_for_assets(peers)
    est_kwh, _ = daily_energy(asset)
    avg_daily_kwh = round(asset_avg_map.get(asset.asset_id, est_kwh), 3)

    dept_avg_kwh = avg_daily_kwh
    if asset.dept_id is not None:
        if asset.dept_id in dept_avg_map:
            dept_avg_kwh = round(dept_avg_map[asset.dept_id], 3)
        elif peers:
            dept_avg_kwh = round(
                sum(daily_energy(p)[0] for p in peers) / len(peers), 3
            )

    maint_count = Maintenance.query.filter_by(asset_id=asset.asset_id).count()
    report = green_score_breakdown(
        asset, avg_daily_kwh, dept_avg_kwh, maint_count, today=today
    )
    report["avg_daily_kwh"] = avg_daily_kwh
    report["dept_avg_kwh"] = dept_avg_kwh
    report["maint_count"] = maint_count
    return report


def get_green_metrics_map(assets, today=None):
    """Return {asset_id: green_grade_report} using working-day-only averages."""
    if not assets:
        return {}

    asset_avg_map, dept_avg_map = _working_day_avgs_for_assets(assets)

    maint_rows = (
        db.session.query(Maintenance.asset_id, func.count(Maintenance.maint_id))
        .group_by(Maintenance.asset_id)
        .all()
    )
    maint_map = {aid: int(cnt) for aid, cnt in maint_rows}

    results = {}
    for asset in assets:
        est_kwh, _ = daily_energy(asset)
        avg_kwh = round(asset_avg_map.get(asset.asset_id, est_kwh), 3)
        dept_kwh = round(dept_avg_map.get(asset.dept_id, avg_kwh), 3)
        m_count = maint_map.get(asset.asset_id, 0)
        report = green_score_breakdown(asset, avg_kwh, dept_kwh, m_count, today=today)
        report["avg_daily_kwh"] = avg_kwh
        report["dept_avg_kwh"] = dept_kwh
        report["maint_count"] = m_count
        results[asset.asset_id] = report

    return results
