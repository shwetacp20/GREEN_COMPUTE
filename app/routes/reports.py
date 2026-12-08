import calendar
import csv
import io
from datetime import date

from flask import Blueprint, Response, render_template, request
from flask_login import login_required
from sqlalchemy import func

from ..models import Asset, Department, DisposalRecord, EnergyRecord, Maintenance, db
from ..services.energy_service import get_emission_factor
from ..services.ewaste_service import STORAGE_ALERT_DAYS, days_in_storage, is_storage_overdue
from ..services.greengrade import get_green_metrics_map

bp = Blueprint("reports", __name__, url_prefix="/reports")


def _csv_response(filename, headers, rows):
    """Stream a UTF-8 CSV file download from headers and row iterables."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(headers)
    writer.writerows(rows)

    return Response(
        buffer.getvalue(),
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _parse_month_param(month_str):
    """Parse YYYY-MM string into (year, month, start_date, end_date)."""
    today = date.today()
    year, month = today.year, today.month
    if month_str:
        try:
            parts = month_str.split("-")
            if len(parts) == 2:
                y, m = int(parts[0]), int(parts[1])
                if 1 <= m <= 12 and 2000 <= y <= 2100:
                    year, month = y, m
        except ValueError:
            pass
    last_day = calendar.monthrange(year, month)[1]
    return year, month, date(year, month, 1), date(year, month, last_day)


@bp.route("", strict_slashes=False)
@login_required
def index():
    """Render the Reports & CSV Exports hub."""
    today = date.today()
    return render_template(
        "reports/index.html",
        current_month=today.strftime("%Y-%m"),
        counts={
            "assets": Asset.query.count(),
            "energy": EnergyRecord.query.count(),
            "disposals": DisposalRecord.query.count(),
        },
    )


@bp.route("/export/assets.csv")
@login_required
def export_assets_csv():
    """Export all lab assets and their Green-Grade metrics as CSV."""
    assets = Asset.query.order_by(Asset.asset_id.asc()).all()
    metrics = get_green_metrics_map(assets)

    headers = [
        "asset_id",
        "asset_name",
        "type",
        "department",
        "purchase_date",
        "expected_life_years",
        "rated_watts",
        "daily_hours",
        "status",
        "green_score",
        "green_grade",
        "specifications",
    ]
    rows = []
    for a in assets:
        gg = metrics.get(a.asset_id, {})
        rows.append(
            [
                a.asset_id,
                a.asset_name,
                a.type or "",
                a.department.dept_name if a.department else "",
                a.purchase_date.isoformat() if a.purchase_date else "",
                a.expected_life_years,
                a.rated_watts,
                a.daily_hours,
                a.status,
                gg.get("score", ""),
                gg.get("grade", ""),
                a.specifications or "",
            ]
        )
    return _csv_response("green_compute_assets.csv", headers, rows)


@bp.route("/export/energy.csv")
@login_required
def export_energy_csv():
    """Export all energy and carbon records as CSV."""
    records = (
        EnergyRecord.query.join(Asset)
        .order_by(EnergyRecord.date.desc(), EnergyRecord.energy_id.desc())
        .all()
    )
    headers = [
        "energy_id",
        "date",
        "asset_id",
        "asset_name",
        "department",
        "power_consumption_kwh",
        "carbon_emission_kg",
    ]
    rows = [
        [
            r.energy_id,
            r.date.isoformat() if r.date else "",
            r.asset_id,
            r.asset.asset_name if r.asset else "",
            r.asset.department.dept_name if r.asset and r.asset.department else "",
            r.power_consumption,
            r.carbon_emission,
        ]
        for r in records
    ]
    return _csv_response("green_compute_energy.csv", headers, rows)


@bp.route("/export/disposal.csv")
@login_required
def export_disposal_csv():
    """Export all e-waste disposal records as CSV."""
    today = date.today()
    records = (
        DisposalRecord.query.join(Asset)
        .order_by(DisposalRecord.disp_id.desc())
        .all()
    )
    headers = [
        "disp_id",
        "asset_id",
        "asset_name",
        "department",
        "workflow_status",
        "classification",
        "hazard_category",
        "storage_location",
        "storage_start",
        "days_in_storage",
        "recycler_name",
        "recycler_verified",
        "disposal_date",
        "method",
    ]
    rows = [
        [
            r.disp_id,
            r.asset_id,
            r.asset.asset_name if r.asset else "",
            r.asset.department.dept_name if r.asset and r.asset.department else "",
            r.status,
            r.classification or "",
            r.hazard_category or "None",
            r.storage_location or "",
            r.storage_start.isoformat() if r.storage_start else "",
            days_in_storage(r, today=today) if r.storage_start else "",
            r.recycler_name or "",
            "Yes" if r.recycler_verified else "No",
            r.disposal_date.isoformat() if r.disposal_date else "",
            r.method or "",
        ]
        for r in records
    ]
    return _csv_response("green_compute_disposal.csv", headers, rows)


@bp.route("/monthly")
@login_required
def monthly_report():
    """Render a printable monthly sustainability report."""
    month_param = request.args.get("month", "").strip()
    year, month, start_date, end_date = _parse_month_param(month_param)
    month_label = start_date.strftime("%B %Y")
    month_value = f"{year:04d}-{month:02d}"
    today = date.today()

    energy_totals = (
        db.session.query(
            func.coalesce(func.sum(EnergyRecord.power_consumption), 0.0),
            func.coalesce(func.sum(EnergyRecord.carbon_emission), 0.0),
            func.count(EnergyRecord.energy_id),
        )
        .filter(EnergyRecord.date >= start_date, EnergyRecord.date <= end_date)
        .first()
    )

    departments = Department.query.order_by(Department.dept_name).all()
    all_assets = Asset.query.all()
    metrics_map = get_green_metrics_map(all_assets, today=today)

    dept_energy_rows = (
        db.session.query(
            Asset.dept_id,
            func.coalesce(func.sum(EnergyRecord.power_consumption), 0.0),
            func.coalesce(func.sum(EnergyRecord.carbon_emission), 0.0),
        )
        .join(EnergyRecord, EnergyRecord.asset_id == Asset.asset_id)
        .filter(EnergyRecord.date >= start_date, EnergyRecord.date <= end_date)
        .group_by(Asset.dept_id)
        .all()
    )
    dept_energy_map = {
        did: (round(float(kwh), 2), round(float(co2), 2))
        for did, kwh, co2 in dept_energy_rows
    }

    dept_summary = []
    for dept in departments:
        dept_assets = [a for a in all_assets if a.dept_id == dept.dept_id]
        scores = [
            metrics_map[a.asset_id]["score"]
            for a in dept_assets
            if a.asset_id in metrics_map
        ]
        avg_score = round(sum(scores) / len(scores), 1) if scores else 0.0
        kwh_m, co2_m = dept_energy_map.get(dept.dept_id, (0.0, 0.0))
        dept_summary.append(
            {
                "name": dept.dept_name,
                "asset_count": len(dept_assets),
                "active_count": sum(1 for a in dept_assets if a.status == "Active"),
                "avg_green_score": avg_score,
                "kwh": kwh_m,
                "co2": co2_m,
            }
        )

    maint_logged_month = Maintenance.query.filter(
        Maintenance.maint_date >= start_date, Maintenance.maint_date <= end_date
    ).count()
    open_repairs = Maintenance.query.filter_by(status="Open").count()
    overdue_maint = (
        Maintenance.query.join(Asset)
        .filter(
            Maintenance.next_maint_date.isnot(None),
            Maintenance.next_maint_date < today,
            Asset.status != "Disposed",
        )
        .count()
    )

    disposals = DisposalRecord.query.all()
    disposed_in_month = [
        d
        for d in disposals
        if d.disposal_date and start_date <= d.disposal_date <= end_date
    ]
    stored_items = [d for d in disposals if d.status == "Stored"]
    overdue_storage = [d for d in stored_items if is_storage_overdue(d, today=today)]
    reused_count = sum(1 for d in disposals if d.status == "Reallocated")

    return render_template(
        "reports/monthly.html",
        month_value=month_value,
        month_label=month_label,
        start_date=start_date,
        end_date=end_date,
        today=today,
        emission_factor=get_emission_factor(),
        storage_limit=STORAGE_ALERT_DAYS,
        summary={
            "total_assets": len(all_assets),
            "kwh": round(float(energy_totals[0]), 2),
            "co2": round(float(energy_totals[1]), 2),
            "energy_entries": int(energy_totals[2]),
            "maint_logged": maint_logged_month,
            "open_repairs": open_repairs,
            "overdue_maint": overdue_maint,
            "stored_count": len(stored_items),
            "overdue_storage_count": len(overdue_storage),
            "disposed_month_count": len(disposed_in_month),
            "reused_count": reused_count,
        },
        dept_summary=dept_summary,
        disposed_in_month=disposed_in_month,
    )
