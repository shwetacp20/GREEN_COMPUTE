from datetime import date

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required
from sqlalchemy import or_

from ..models import Asset, Department, Maintenance, db
from ..services.energy_calc import daily_energy
from ..services.greengrade import get_asset_green_metrics, get_green_metrics_map
from ..services.predictor import get_asset_health_badge
from .auth import role_required

bp = Blueprint("assets", __name__, url_prefix="/assets")

ASSET_TYPES = ["PC", "Monitor", "Server", "Router", "Switch", "Printer", "UPS", "Workstation"]
ASSET_STATUSES = ["Active", "Repair", "E-waste", "Disposed"]


def build_lifecycle_stages(asset):
    """Build ordered lifecycle stage statuses for the asset detail timeline."""
    has_maint = bool(asset.maintenance)
    has_open_maint = any(m.status == "Open" for m in asset.maintenance)
    in_repair = asset.status == "Repair" or has_open_maint
    in_ewaste = asset.status == "E-waste" or (
        asset.disposal is not None and asset.status != "Disposed"
    )
    is_disposed = asset.status == "Disposed" or (
        asset.disposal is not None and asset.disposal.status == "Disposed"
    )

    if is_disposed:
        active_state = "done"
        maint_state = "done" if has_maint else "skipped"
        ewaste_state = "done"
        disposed_state = "current"
    elif in_ewaste:
        active_state = "done"
        maint_state = "done" if has_maint else "skipped"
        ewaste_state = "current"
        disposed_state = "pending"
    elif in_repair:
        active_state = "done"
        maint_state = "current"
        ewaste_state = "pending"
        disposed_state = "pending"
    else:
        active_state = "current"
        maint_state = "done" if has_maint else "pending"
        ewaste_state = "pending"
        disposed_state = "pending"

    return [
        {
            "label": "Registered",
            "state": "done",
            "detail": f"Purchased {asset.purchase_date.isoformat()}" if asset.purchase_date else "Recorded in inventory",
        },
        {
            "label": "Active",
            "state": active_state,
            "detail": f"{asset.rated_watts:.0f} W, {asset.daily_hours:.1f} hrs/day",
        },
        {
            "label": "Maintenance",
            "state": maint_state,
            "detail": (
                "Open repair in progress"
                if in_repair
                else f"{len(asset.maintenance)} service record(s)"
                if has_maint
                else "No service logged yet"
            ),
        },
        {
            "label": "E-waste",
            "state": ewaste_state,
            "detail": (
                asset.disposal.classification or "Pending classification"
                if asset.disposal
                else "Not flagged as e-waste"
            ),
        },
        {
            "label": "Disposed",
            "state": disposed_state,
            "detail": (
                f"Disposed {asset.disposal.disposal_date.isoformat()}"
                if asset.disposal and asset.disposal.disposal_date
                else "In lifecycle"
            ),
        },
    ]


def _parse_asset_form(form, asset=None):
    """Validate and apply asset form fields; return (errors, parsed_values)."""
    errors = []
    asset_name = form.get("asset_name", "").strip()
    asset_type = form.get("type", "").strip()
    specifications = form.get("specifications", "").strip()
    status = form.get("status", "Active").strip() or "Active"
    dept_raw = form.get("dept_id", "").strip()
    purchase_raw = form.get("purchase_date", "").strip()

    if not asset_name:
        errors.append("Asset name is required.")
    if status not in ASSET_STATUSES:
        errors.append("Invalid asset status.")

    dept_id = None
    if dept_raw:
        try:
            dept_id = int(dept_raw)
        except ValueError:
            errors.append("Invalid department selection.")
    else:
        errors.append("Department is required.")

    purchase_date = date.today()
    if purchase_raw:
        try:
            purchase_date = date.fromisoformat(purchase_raw)
        except ValueError:
            errors.append("Purchase date must be in YYYY-MM-DD format.")

    try:
        expected_life_years = int(form.get("expected_life_years") or 5)
        if expected_life_years <= 0:
            errors.append("Expected life must be greater than 0 years.")
    except ValueError:
        expected_life_years = 5
        errors.append("Expected life must be a whole number.")

    try:
        rated_watts = float(form.get("rated_watts") or 100)
        if rated_watts < 0:
            errors.append("Rated watts cannot be negative.")
    except ValueError:
        rated_watts = 100.0
        errors.append("Rated watts must be a valid number.")

    try:
        daily_hours = float(form.get("daily_hours") or 6)
        if not 0 <= daily_hours <= 24:
            errors.append("Daily hours must be between 0 and 24.")
    except ValueError:
        daily_hours = 6.0
        errors.append("Daily hours must be a valid number.")

    if errors:
        return errors, None

    target = asset or Asset()
    target.asset_name = asset_name
    target.type = asset_type or "PC"
    target.specifications = specifications
    target.purchase_date = purchase_date
    target.expected_life_years = expected_life_years
    target.rated_watts = rated_watts
    target.daily_hours = daily_hours
    target.status = status
    target.dept_id = dept_id
    return [], target


@bp.route("", strict_slashes=False)
@login_required
def list_assets():
    """List assets with search and department, type, and status filters."""
    q = request.args.get("q", "").strip()
    dept_id = request.args.get("dept_id", "").strip()
    asset_type = request.args.get("type", "").strip()
    status = request.args.get("status", "").strip()

    query = Asset.query.join(Department, isouter=True)

    if q:
        pattern = f"%{q}%"
        query = query.filter(
            or_(Asset.asset_name.ilike(pattern), Asset.specifications.ilike(pattern))
        )
    if dept_id:
        try:
            query = query.filter(Asset.dept_id == int(dept_id))
        except ValueError:
            pass
    if asset_type:
        query = query.filter(Asset.type == asset_type)
    if status:
        query = query.filter(Asset.status == status)

    assets = query.order_by(Asset.asset_id.desc()).all()
    departments = Department.query.order_by(Department.dept_name).all()
    db_types = [row[0] for row in db.session.query(Asset.type).distinct().all() if row[0]]
    all_types = sorted(set(ASSET_TYPES) | set(db_types))
    green_grades = get_green_metrics_map(assets)

    return render_template(
        "assets/list.html",
        assets=assets,
        departments=departments,
        asset_types=all_types,
        statuses=ASSET_STATUSES,
        green_grades=green_grades,
        filters={"q": q, "dept_id": dept_id, "type": asset_type, "status": status},
    )


@bp.route("/new", methods=["GET", "POST"])
@login_required
def create_asset():
    """Register a new lab asset."""
    departments = Department.query.order_by(Department.dept_name).all()

    if request.method == "POST":
        errors, asset = _parse_asset_form(request.form)
        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template(
                "assets/form.html",
                asset=None,
                form_data=request.form,
                departments=departments,
                asset_types=ASSET_TYPES,
                statuses=ASSET_STATUSES,
                today=date.today().isoformat(),
            )
        asset.created_by = current_user.user_id
        asset.updated_by = current_user.user_id
        db.session.add(asset)
        db.session.commit()
        flash(f"Asset '{asset.asset_name}' registered.", "success")
        return redirect(url_for("assets.detail_asset", asset_id=asset.asset_id))

    return render_template(
        "assets/form.html",
        asset=None,
        form_data={},
        departments=departments,
        asset_types=ASSET_TYPES,
        statuses=ASSET_STATUSES,
        today=date.today().isoformat(),
    )


@bp.route("/<int:asset_id>")
@login_required
def detail_asset(asset_id):
    """Display asset details, lifecycle timeline, Green-Grade, and maintenance history."""
    asset = db.get_or_404(Asset, asset_id)
    lifecycle = build_lifecycle_stages(asset)
    green_report = get_asset_green_metrics(asset)
    est_kwh, est_co2 = daily_energy(asset)
    maintenance_logs = (
        Maintenance.query.filter_by(asset_id=asset.asset_id)
        .order_by(Maintenance.maint_date.desc(), Maintenance.maint_id.desc())
        .all()
    )
    health_badge = get_asset_health_badge(asset, maintenance_logs)
    return render_template(
        "assets/detail.html",
        asset=asset,
        lifecycle=lifecycle,
        green_report=green_report,
        health_badge=health_badge,
        est_kwh=est_kwh,
        est_co2=est_co2,
        maintenance_logs=maintenance_logs,
        today=date.today(),
    )


@bp.route("/<int:asset_id>/edit", methods=["GET", "POST"])
@login_required
def edit_asset(asset_id):
    """Edit an existing asset's details."""
    asset = db.get_or_404(Asset, asset_id)
    departments = Department.query.order_by(Department.dept_name).all()

    if request.method == "POST":
        errors, updated = _parse_asset_form(request.form, asset=asset)
        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template(
                "assets/form.html",
                asset=asset,
                form_data=request.form,
                departments=departments,
                asset_types=ASSET_TYPES,
                statuses=ASSET_STATUSES,
                today=date.today().isoformat(),
            )
        updated.updated_by = current_user.user_id
        db.session.commit()
        flash(f"Asset '{updated.asset_name}' updated.", "success")
        return redirect(url_for("assets.detail_asset", asset_id=asset.asset_id))

    return render_template(
        "assets/form.html",
        asset=asset,
        form_data={},
        departments=departments,
        asset_types=ASSET_TYPES,
        statuses=ASSET_STATUSES,
        today=date.today().isoformat(),
    )


@bp.route("/<int:asset_id>/delete", methods=["POST"])
@login_required
@role_required("admin")
def delete_asset(asset_id):
    """Delete an asset (Admin only)."""
    asset = db.get_or_404(Asset, asset_id)
    name = asset.asset_name
    db.session.delete(asset)
    db.session.commit()
    flash(f"Asset '{name}' deleted.", "info")
    return redirect(url_for("assets.list_assets"))
