from datetime import date, timedelta

from flask import Blueprint, jsonify, render_template, request
from flask_login import login_required
from sqlalchemy import func

from ..models import Asset, Department, DisposalRecord, EnergyRecord, Maintenance, db
from ..services.energy_service import (
    ensure_all_energy_up_to_date,
    get_carbon_reduction_plan,
    get_dashboard_energy_series,
    get_energy_forecast,
)
from ..services.ewaste_service import WORKFLOW_STATES, is_storage_overdue
from ..services.greengrade import get_green_metrics_map
from ..services.predictor import (
    get_dashboard_attention_data,
    get_maintenance_health_counts,
)

bp = Blueprint("dashboard", __name__)


@bp.route("/")
@bp.route("/dashboard")
@login_required
def index():
    """Render overview metrics, Chart.js analytics, and maintenance alerts."""
    today = date.today()
    ensure_all_energy_up_to_date(today=today)
    month_start = date(today.year, today.month, 1)
    upcoming_cutoff = today + timedelta(days=30)
    last_30 = today - timedelta(days=29)

    total_assets = Asset.query.count()
    active_assets = Asset.query.filter_by(status="Active").count()
    repair_assets = Asset.query.filter_by(status="Repair").count()
    ewaste_assets = Asset.query.filter(Asset.status.in_(["E-waste", "Disposed"])).count()
    total_departments = Department.query.count()

    energy_month = (
        db.session.query(
            func.coalesce(func.sum(EnergyRecord.power_consumption), 0.0),
            func.coalesce(func.sum(EnergyRecord.carbon_emission), 0.0),
        )
        .filter(EnergyRecord.date >= month_start, EnergyRecord.date <= today)
        .first()
    )

    energy_30d = (
        db.session.query(
            func.coalesce(func.sum(EnergyRecord.power_consumption), 0.0),
            func.coalesce(func.sum(EnergyRecord.carbon_emission), 0.0),
        )
        .filter(EnergyRecord.date >= last_30)
        .first()
    )

    overdue_maintenance = (
        Maintenance.query.join(Asset)
        .filter(
            Maintenance.next_maint_date.isnot(None),
            Maintenance.next_maint_date < today,
            Asset.status != "Disposed",
        )
        .order_by(Maintenance.next_maint_date.asc())
        .all()
    )

    upcoming_maintenance = (
        Maintenance.query.join(Asset)
        .filter(
            Maintenance.next_maint_date.isnot(None),
            Maintenance.next_maint_date >= today,
            Maintenance.next_maint_date <= upcoming_cutoff,
            Asset.status != "Disposed",
        )
        .order_by(Maintenance.next_maint_date.asc())
        .all()
    )

    open_repairs = (
        Maintenance.query.join(Asset)
        .filter(Maintenance.status == "Open")
        .order_by(Maintenance.maint_date.desc())
        .all()
    )

    disposal_records = DisposalRecord.query.all()
    items_in_storage = sum(1 for r in disposal_records if r.status == "Stored")
    ewaste_storage_alerts = sum(
        1 for r in disposal_records if is_storage_overdue(r, today=today)
    )
    all_assets = Asset.query.order_by(Asset.asset_id.asc()).all()
    pred_counts, needs_attention = get_dashboard_attention_data(all_assets, today=today)
    forecast = get_energy_forecast(days=7, today=today)
    carbon_plan = get_carbon_reduction_plan(days=30, today=today)

    return render_template(
        "dashboard/index.html",
        stats={
            "total_assets": total_assets,
            "active_assets": active_assets,
            "repair_assets": repair_assets,
            "ewaste_assets": ewaste_assets,
            "total_departments": total_departments,
            "overdue_count": len(overdue_maintenance),
            "upcoming_count": len(upcoming_maintenance),
            "kwh_this_month": round(float(energy_month[0]), 1),
            "co2_this_month": round(float(energy_month[1]), 1),
            "kwh_30d": round(float(energy_30d[0]), 1),
            "co2_30d": round(float(energy_30d[1]), 1),
            "items_in_storage": items_in_storage,
            "ewaste_storage_alerts": ewaste_storage_alerts,
        },
        pred_counts=pred_counts,
        needs_attention=needs_attention,
        forecast=forecast,
        carbon_plan=carbon_plan,
        overdue_maintenance=overdue_maintenance,
        upcoming_maintenance=upcoming_maintenance,
        open_repairs=open_repairs,
        today=today,
    )


@bp.route("/api/energy-trend")
@login_required
def api_energy_trend():
    """Return dashboard energy & carbon series for the requested range (default 30d)."""
    range_param = request.args.get("range", "30d")
    days_raw = request.args.get("days")
    days_val = None
    if days_raw:
        try:
            days_val = int(days_raw)
        except ValueError:
            days_val = None
    return jsonify(get_dashboard_energy_series(range_key=range_param, days=days_val))


@bp.route("/api/green-grade-distribution")
@login_required
def api_green_grade_distribution():
    """Return Green-Grade counts (A-E) and average scores per department."""
    departments = Department.query.order_by(Department.dept_name).all()
    assets = Asset.query.all()
    metrics_map = get_green_metrics_map(assets)

    dept_names = [d.dept_name for d in departments]
    grade_buckets = {g: [0] * len(departments) for g in ("A", "B", "C", "D", "E")}
    score_sums = [0.0] * len(departments)
    score_counts = [0] * len(departments)
    dept_index = {d.dept_id: idx for idx, d in enumerate(departments)}

    for asset in assets:
        idx = dept_index.get(asset.dept_id)
        if idx is None:
            continue
        report = metrics_map.get(asset.asset_id)
        if not report:
            continue
        grade_buckets[report["grade"]][idx] += 1
        score_sums[idx] += report["score"]
        score_counts[idx] += 1

    avg_scores = [
        round(score_sums[i] / score_counts[i], 1) if score_counts[i] else 0.0
        for i in range(len(departments))
    ]

    return jsonify(
        {
            "departments": dept_names,
            "grades": grade_buckets,
            "avg_scores": avg_scores,
        }
    )


@bp.route("/api/maintenance-status")
@login_required
def api_maintenance_status():
    """Return Healthy, Service Soon, and Replace counts across all assets."""
    assets = Asset.query.all()
    counts = get_maintenance_health_counts(assets)
    labels = ["Healthy", "Service Soon", "Replace"]
    return jsonify(
        {
            "labels": labels,
            "counts": [counts[label] for label in labels],
        }
    )


@bp.route("/api/ewaste-pipeline")
@login_required
def api_ewaste_pipeline():
    """Return e-waste item counts across workflow pipeline states."""
    rows = (
        db.session.query(DisposalRecord.status, func.count(DisposalRecord.disp_id))
        .group_by(DisposalRecord.status)
        .all()
    )
    count_map = {status: int(cnt) for status, cnt in rows if status}
    states = list(WORKFLOW_STATES)
    for extra in ("Reallocated", "Returned to Maintenance"):
        if extra in count_map:
            states.append(extra)

    return jsonify(
        {
            "states": states,
            "counts": [count_map.get(s, 0) for s in states],
        }
    )
