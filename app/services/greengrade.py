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

from ..models import Asset, EnergyRecord, Maintenance, db
from .energy_calc import daily_energy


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


def get_asset_green_metrics(asset, today=None):
    """Fetch energy/maintenance aggregates for `asset` and return its Green-Grade report."""
    avg_row = (
        db.session.query(func.avg(EnergyRecord.power_consumption))
        .filter(EnergyRecord.asset_id == asset.asset_id)
        .scalar()
    )
    est_kwh, _ = daily_energy(asset)
    avg_daily_kwh = round(float(avg_row), 3) if avg_row is not None else est_kwh

    dept_avg_kwh = avg_daily_kwh
    if asset.dept_id is not None:
        dept_row = (
            db.session.query(func.avg(EnergyRecord.power_consumption))
            .join(Asset, EnergyRecord.asset_id == Asset.asset_id)
            .filter(Asset.dept_id == asset.dept_id)
            .scalar()
        )
        if dept_row is not None:
            dept_avg_kwh = round(float(dept_row), 3)
        else:
            peer_assets = Asset.query.filter_by(dept_id=asset.dept_id).all()
            if peer_assets:
                dept_avg_kwh = round(
                    sum(daily_energy(p)[0] for p in peer_assets) / len(peer_assets), 3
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
    """Return {asset_id: green_grade_report} for a sequence of assets using batch queries."""
    if not assets:
        return {}

    asset_avg_rows = (
        db.session.query(EnergyRecord.asset_id, func.avg(EnergyRecord.power_consumption))
        .group_by(EnergyRecord.asset_id)
        .all()
    )
    asset_avg_map = {aid: float(avg) for aid, avg in asset_avg_rows if avg is not None}

    dept_avg_rows = (
        db.session.query(Asset.dept_id, func.avg(EnergyRecord.power_consumption))
        .join(EnergyRecord, EnergyRecord.asset_id == Asset.asset_id)
        .group_by(Asset.dept_id)
        .all()
    )
    dept_avg_map = {did: float(avg) for did, avg in dept_avg_rows if did is not None and avg is not None}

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
