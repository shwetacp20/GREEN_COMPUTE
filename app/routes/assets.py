import os
from datetime import date

from flask import (
    Blueprint,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required
from PIL import Image, UnidentifiedImageError
from sqlalchemy import or_
from werkzeug.utils import secure_filename

from ..models import Asset, Department, Maintenance, db
from ..services.energy_service import (
    create_initial_energy_record,
    ensure_energy_up_to_date,
    get_energy_series,
)
from ..services.greengrade import get_asset_green_metrics, get_green_metrics_map
from ..services.predictor import get_asset_health_badge
from .auth import role_required

bp = Blueprint("assets", __name__, url_prefix="/assets")
device_bp = Blueprint("device_health", __name__)

ASSET_TYPES = [
    "PC",
    "Desktop",
    "Laptop",
    "Workstation",
    "Monitor",
    "Server",
    "Router",
    "Switch",
    "Printer",
    "UPS",
]
ASSET_STATUSES = ["Active", "Repair", "E-waste", "Disposed"]

DESKTOP_TYPES = {"pc", "desktop", "desktop pc", "workstation"}
LAPTOP_TYPES = {"laptop", "notebook"}
COMPUTER_POWER_TYPES = DESKTOP_TYPES | LAPTOP_TYPES | {"server"}
MAX_RATED_WATTS = 10000.0
ALLOWED_IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp"}
ALLOWED_PIL_FORMATS = {"JPEG", "PNG", "WEBP"}

HEALTH_RECOMMENDATIONS = {
    "Healthy": "Continue routine preventive maintenance schedule.",
    "Service Soon": "Schedule diagnostic inspection or preventive servicing soon.",
    "Replace": "Evaluate hardware for repair or e-waste transition.",
}


def _typical_power_for_type(asset_type):
    """Return assumed typical power specs from config for the given asset type."""
    table = current_app.config.get("TYPICAL_POWER_BY_TYPE", {})
    if asset_type in table:
        return table[asset_type]
    lower = (asset_type or "").strip().lower()
    for key, vals in table.items():
        if key.lower() == lower:
            return vals
    return {"rated_watts": 100.0, "daily_hours": 6.0}


def _classify_computer_kind(asset_type):
    """Return 'desktop', 'laptop', or None (non-computer peripherals/infra)."""
    normalized = (asset_type or "").strip().lower()
    if normalized in DESKTOP_TYPES:
        return "desktop"
    if normalized in LAPTOP_TYPES:
        return "laptop"
    return None


def _upload_dir():
    """Return and ensure the asset photo upload directory."""
    path = os.path.join(current_app.static_folder, "uploads", "assets")
    os.makedirs(path, exist_ok=True)
    return path


def _validate_image_upload(file_storage):
    """Validate optional photo upload extension and real image content.

    Returns (clean_filename, error_message). Both are None if no file was chosen.
    """
    if not file_storage or not file_storage.filename:
        return None, None

    clean_name = secure_filename(file_storage.filename)
    ext = os.path.splitext(clean_name)[1].lower()
    if not clean_name or ext not in ALLOWED_IMAGE_EXTENSIONS:
        return None, "Photo must be a .jpg, .jpeg, .png, or .webp image."

    try:
        file_storage.stream.seek(0)
        with Image.open(file_storage.stream) as img:
            img_format = img.format
            img.verify()
        file_storage.stream.seek(0)
    except (UnidentifiedImageError, OSError, ValueError):
        return None, "Uploaded file is not a valid image."

    if img_format not in ALLOWED_PIL_FORMATS:
        return None, "Photo format must be JPEG, PNG, or WEBP."

    return clean_name, None


def _delete_asset_photo(asset):
    """Remove an asset's stored photo from disk if it exists."""
    if not asset.image_filename:
        return
    file_path = os.path.join(_upload_dir(), asset.image_filename)
    if os.path.isfile(file_path):
        try:
            os.remove(file_path)
        except OSError:
            pass
    asset.image_filename = None


def _save_asset_photo(asset, file_storage, clean_name):
    """Replace any previous photo and save <asset_id>_<name> to disk."""
    _delete_asset_photo(asset)
    stored_name = f"{asset.asset_id}_{clean_name}"
    dest_path = os.path.join(_upload_dir(), stored_name)
    file_storage.stream.seek(0)
    file_storage.save(dest_path)
    asset.image_filename = stored_name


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
            "detail": (
                f"Purchased {asset.purchase_date.isoformat()}"
                if asset.purchase_date
                else "Recorded in inventory"
            ),
        },
        {
            "label": "Active",
            "state": active_state,
            "detail": (
                f"{asset.rated_watts:.0f} W, {asset.daily_hours:.1f} hrs/day"
                if asset.rated_watts and asset.daily_hours
                else "Power rating not set"
            ),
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


def _build_action_log(asset, maintenance_logs):
    """Build a date-only list of recent lifecycle events for the asset."""
    events = []
    if asset.purchase_date:
        events.append(
            {
                "date": asset.purchase_date,
                "label": f"Registered ({asset.type or 'Hardware'})",
            }
        )

    for m in maintenance_logs:
        if m.maint_date:
            events.append(
                {
                    "date": m.maint_date,
                    "label": f"Maintenance ({m.status}): {m.issue}",
                }
            )

    if asset.disposal:
        for log in asset.disposal.logs:
            log_date = log.changed_at.date() if log.changed_at else date.today()
            events.append(
                {
                    "date": log_date,
                    "label": f"E-waste: {log.to_state}",
                }
            )
        if not asset.disposal.logs and asset.disposal.storage_start:
            events.append(
                {
                    "date": asset.disposal.storage_start,
                    "label": f"E-waste status: {asset.disposal.status}",
                }
            )

    events.sort(key=lambda item: item["date"], reverse=True)
    return events[:10]


def _parse_asset_form(form, asset=None):
    """Validate and apply asset form fields; return (errors, parsed_values)."""
    errors = []
    asset_name = form.get("asset_name", "").strip()
    asset_type = form.get("type", "").strip()
    specifications = form.get("specifications", "").strip()
    status = form.get("status", "Active").strip() or "Active"
    dept_raw = form.get("dept_id", "").strip()
    purchase_raw = form.get("purchase_date", "").strip()

    host_name = form.get("host_name", "").strip() or None
    os_name = form.get("os", "").strip() or None
    processor = form.get("processor", "").strip() or None
    storage = form.get("storage", "").strip() or None
    ram_raw = form.get("ram_gb", "").strip()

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

    ram_gb = None
    if ram_raw:
        try:
            ram_gb = int(ram_raw)
            if ram_gb < 0:
                errors.append("RAM (GB) cannot be negative.")
        except ValueError:
            errors.append("RAM (GB) must be a whole number.")

    try:
        expected_life_years = int(form.get("expected_life_years") or 5)
        if expected_life_years <= 0:
            errors.append("Expected life must be greater than 0 years.")
    except ValueError:
        expected_life_years = 5
        errors.append("Expected life must be a whole number.")

    typical = _typical_power_for_type(asset_type or "PC")

    if "rated_watts" in form:
        watts_raw = form.get("rated_watts", "").strip()
        if not watts_raw:
            rated_watts = None
            errors.append("Rated power (Watts) is required and must be greater than 0.")
        else:
            try:
                rated_watts = float(watts_raw)
                if rated_watts <= 0 or rated_watts > MAX_RATED_WATTS:
                    errors.append(
                        f"Rated power (Watts) must be greater than 0 and at most {int(MAX_RATED_WATTS)}."
                    )
            except ValueError:
                rated_watts = None
                errors.append("Rated watts must be a valid number.")
    else:
        rated_watts = asset.rated_watts if asset is not None else typical["rated_watts"]

    if "daily_hours" in form:
        hours_raw = form.get("daily_hours", "").strip()
        if not hours_raw:
            daily_hours = None
            errors.append("Daily usage (Hours) is required and must be greater than 0.")
        else:
            try:
                daily_hours = float(hours_raw)
                if daily_hours <= 0 or daily_hours > 24:
                    errors.append("Daily usage (Hours) must be greater than 0 and at most 24.")
            except ValueError:
                daily_hours = None
                errors.append("Daily hours must be a valid number.")
    else:
        daily_hours = asset.daily_hours if asset is not None else typical["daily_hours"]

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
    target.host_name = host_name
    target.os = os_name
    target.processor = processor
    target.ram_gb = ram_gb
    target.storage = storage
    return [], target


@device_bp.route("/devices")
@login_required
def legacy_devices_redirect():
    """Redirect legacy /devices path to /device-health."""
    return redirect(url_for("device_health.index", **request.args))


@device_bp.route("/device-health", strict_slashes=False)
@login_required
def index():
    """Labs-first Device Health view showing department computer counts and lab assets."""
    departments = Department.query.order_by(Department.dept_name.asc()).all()
    all_assets = Asset.query.order_by(Asset.asset_id.asc()).all()

    dept_stats = {}
    for dept in departments:
        dept_stats[dept.dept_id] = {
            "dept": dept,
            "desktops": 0,
            "laptops": 0,
            "total_computers": 0,
        }

    for asset in all_assets:
        if asset.dept_id not in dept_stats:
            continue
        kind = _classify_computer_kind(asset.type)
        if kind == "desktop":
            dept_stats[asset.dept_id]["desktops"] += 1
            dept_stats[asset.dept_id]["total_computers"] += 1
        elif kind == "laptop":
            dept_stats[asset.dept_id]["laptops"] += 1
            dept_stats[asset.dept_id]["total_computers"] += 1

    dept_list = [dept_stats[d.dept_id] for d in departments]

    selected_dept = None
    requested_dept_id = request.args.get("dept", type=int)
    if requested_dept_id and requested_dept_id in dept_stats:
        selected_dept = dept_stats[requested_dept_id]["dept"]
    elif departments:
        selected_dept = departments[0]

    selected_summary = (
        dept_stats[selected_dept.dept_id]
        if selected_dept
        else {"dept": None, "desktops": 0, "laptops": 0, "total_computers": 0}
    )

    lab_assets = (
        Asset.query.filter_by(dept_id=selected_dept.dept_id)
        .order_by(Asset.asset_id.asc())
        .all()
        if selected_dept
        else []
    )
    green_grades = get_green_metrics_map(lab_assets)
    predictions = {
        a.asset_id: get_asset_health_badge(a, a.maintenance) for a in lab_assets
    }

    return render_template(
        "assets/device_health.html",
        dept_list=dept_list,
        selected_dept=selected_dept,
        selected_summary=selected_summary,
        lab_assets=lab_assets,
        green_grades=green_grades,
        predictions=predictions,
    )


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
            or_(
                Asset.asset_name.ilike(pattern),
                Asset.specifications.ilike(pattern),
                Asset.host_name.ilike(pattern),
            )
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
    db_types = [
        row[0] for row in db.session.query(Asset.type).distinct().all() if row[0]
    ]
    all_types = sorted(set(ASSET_TYPES) | set(db_types))
    green_grades = get_green_metrics_map(assets)
    predictions = {a.asset_id: get_asset_health_badge(a, a.maintenance) for a in assets}

    return render_template(
        "assets/list.html",
        assets=assets,
        departments=departments,
        asset_types=all_types,
        statuses=ASSET_STATUSES,
        green_grades=green_grades,
        predictions=predictions,
        filters={"q": q, "dept_id": dept_id, "type": asset_type, "status": status},
    )


@bp.route("/new", methods=["GET", "POST"])
@login_required
def create_asset():
    """Register a new lab asset with optional specs and photo."""
    departments = Department.query.order_by(Department.dept_name).all()

    if request.method == "POST":
        errors, asset = _parse_asset_form(request.form)
        photo_file = request.files.get("photo")
        clean_name, photo_err = _validate_image_upload(photo_file)
        if photo_err:
            errors.append(photo_err)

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
                typical_power_map=current_app.config.get("TYPICAL_POWER_BY_TYPE", {}),
                computer_power_types=sorted(COMPUTER_POWER_TYPES),
                today=date.today().isoformat(),
            )

        asset.created_by = current_user.user_id
        asset.updated_by = current_user.user_id
        db.session.add(asset)
        db.session.flush()
        if clean_name:
            _save_asset_photo(asset, photo_file, clean_name)
        create_initial_energy_record(asset, today=date.today(), commit=False)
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
        typical_power_map=current_app.config.get("TYPICAL_POWER_BY_TYPE", {}),
        computer_power_types=sorted(COMPUTER_POWER_TYPES),
        today=date.today().isoformat(),
    )


@bp.route("/<int:asset_id>")
@login_required
def detail_asset(asset_id):
    """Display 3-column asset detail view with specs, Green-Grade, prediction, chart, and action log."""
    asset = db.get_or_404(Asset, asset_id)
    today = date.today()
    ensure_energy_up_to_date(asset, today=today)
    lifecycle = build_lifecycle_stages(asset)
    green_report = get_asset_green_metrics(asset, today=today)
    asset_energy_chart = get_energy_series(asset, days=30, today=today)
    est_kwh = asset_energy_chart["baseline_kwh"]
    est_co2 = asset_energy_chart["baseline_co2"]
    maintenance_logs = (
        Maintenance.query.filter_by(asset_id=asset.asset_id)
        .order_by(Maintenance.maint_date.desc(), Maintenance.maint_id.desc())
        .all()
    )
    health_badge = get_asset_health_badge(asset, maintenance_logs, today=today)
    recommendation = HEALTH_RECOMMENDATIONS.get(
        health_badge["label"], HEALTH_RECOMMENDATIONS["Healthy"]
    )

    if asset.purchase_date and asset.expected_life_years:
        age_years = max(0.0, (today - asset.purchase_date).days / 365.0)
        rem_years = round(asset.expected_life_years - age_years, 1)
        remaining_life = f"{rem_years} years" if rem_years > 0 else "Past expected life"
    else:
        remaining_life = "—"

    action_log = _build_action_log(asset, maintenance_logs)

    return render_template(
        "assets/detail.html",
        asset=asset,
        lifecycle=lifecycle,
        green_report=green_report,
        health_badge=health_badge,
        recommendation=recommendation,
        remaining_life=remaining_life,
        asset_energy_chart=asset_energy_chart,
        action_log=action_log,
        est_kwh=est_kwh,
        est_co2=est_co2,
        maintenance_logs=maintenance_logs,
        today=today,
    )


@bp.route("/<int:asset_id>/edit", methods=["GET", "POST"])
@login_required
def edit_asset(asset_id):
    """Edit an existing asset's details and optional photo."""
    asset = db.get_or_404(Asset, asset_id)
    departments = Department.query.order_by(Department.dept_name).all()

    if request.method == "POST":
        errors, updated = _parse_asset_form(request.form, asset=asset)
        photo_file = request.files.get("photo")
        clean_name, photo_err = _validate_image_upload(photo_file)
        if photo_err:
            errors.append(photo_err)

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
                typical_power_map=current_app.config.get("TYPICAL_POWER_BY_TYPE", {}),
                computer_power_types=sorted(COMPUTER_POWER_TYPES),
                today=date.today().isoformat(),
            )

        if clean_name:
            _save_asset_photo(updated, photo_file, clean_name)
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
        typical_power_map=current_app.config.get("TYPICAL_POWER_BY_TYPE", {}),
        computer_power_types=sorted(COMPUTER_POWER_TYPES),
        today=date.today().isoformat(),
    )


@bp.route("/<int:asset_id>/delete", methods=["POST"])
@login_required
@role_required("admin")
def delete_asset(asset_id):
    """Delete an asset and its uploaded photo (Admin only)."""
    asset = db.get_or_404(Asset, asset_id)
    name = asset.asset_name
    _delete_asset_photo(asset)
    db.session.delete(asset)
    db.session.commit()
    flash(f"Asset '{name}' deleted.", "info")
    return redirect(url_for("assets.list_assets"))
