from datetime import date

from flask import Blueprint, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, login_required

from ..models import Asset, Department, DisposalLog, DisposalRecord, Maintenance, Recycler, db
from ..services.ewaste_service import (
    CLASSIFICATIONS,
    HAZARD_CATEGORIES,
    HAZARD_GUIDANCE,
    STORAGE_ALERT_DAYS,
    compute_priority,
    days_in_storage,
    generate_disposal_certificate_pdf,
    get_hazard_guidance,
    get_storage_limit_days,
    is_hazardous,
    is_storage_overdue,
    is_valid_hazard_input,
    log_state_change,
    normalize_hazard_category,
    suggest_hazard,
)
from .auth import role_required

bp = Blueprint("ewaste", __name__, url_prefix="/ewaste")


@bp.route("", strict_slashes=False)
@login_required
def index():
    """Display the e-waste workflow board and 90-day storage alerts."""
    today = date.today()
    status_filter = request.args.get("status", "").strip()

    query = DisposalRecord.query.join(Asset)
    if status_filter:
        query = query.filter(DisposalRecord.status == status_filter)

    priority_order = db.case((DisposalRecord.priority == "Handle immediately", 0), else_=1)
    records = query.order_by(priority_order, DisposalRecord.disp_id.desc()).all()
    all_records = DisposalRecord.query.all()
    overdue_storage = [r for r in all_records if is_storage_overdue(r, today=today)]
    storage_days_map = {r.disp_id: days_in_storage(r, today=today) for r in records}
    storage_limit_map = {
        r.disp_id: get_storage_limit_days(r.hazard_category) for r in all_records
    }
    hazardous_storage_limit = get_storage_limit_days("Battery")
    low_hazard_storage_limit = get_storage_limit_days("Low hazard")

    counts = {
        "total": len(all_records),
        "identified_inspected": sum(
            1 for r in all_records if r.status in ("Identified", "Inspected")
        ),
        "classified": sum(1 for r in all_records if r.status == "Classified"),
        "stored": sum(1 for r in all_records if r.status == "Stored"),
        "handed": sum(1 for r in all_records if r.status == "Handed to recycler"),
        "disposed": sum(1 for r in all_records if r.status == "Disposed"),
        "overdue_storage": len(overdue_storage),
    }

    return render_template(
        "ewaste/index.html",
        records=records,
        overdue_storage=overdue_storage,
        storage_days_map=storage_days_map,
        storage_limit_map=storage_limit_map,
        counts=counts,
        status_filter=status_filter,
        storage_limit=low_hazard_storage_limit,
        hazardous_storage_limit=hazardous_storage_limit,
        low_hazard_storage_limit=low_hazard_storage_limit,
        today=today,
    )


@bp.route("/inspect", methods=["GET", "POST"])
@login_required
def inspect_asset():
    """Submit an asset for e-waste inspection (admin or lab_assistant)."""
    eligible_assets = (
        Asset.query.filter(Asset.status.in_(["Active", "Repair"]))
        .order_by(Asset.asset_name)
        .all()
    )
    preselected_asset_id = request.args.get("asset_id", "").strip()
    suggested_hazard = "Low hazard"
    if preselected_asset_id:
        try:
            pre_asset = db.session.get(Asset, int(preselected_asset_id))
            if pre_asset is not None:
                suggested_hazard = suggest_hazard(pre_asset.type)["hazard_category"]
        except ValueError:
            pass
    asset_types_map = {str(a.asset_id): a.type for a in eligible_assets}

    if request.method == "POST":
        asset_raw = request.form.get("asset_id", "").strip()
        hazard_raw = request.form.get("hazard_category", "Low hazard").strip()
        notes = request.form.get("inspection_notes", "").strip()
        initial_stage = request.form.get("initial_stage", "Inspected").strip()
        has_battery = bool(request.form.get("has_battery"))
        crt_display = bool(request.form.get("crt_display"))
        has_lamp = bool(request.form.get("has_lamp"))
        damaged_swollen = bool(request.form.get("damaged_swollen"))

        errors = []
        asset = None
        if not asset_raw:
            errors.append("Please select an asset.")
        else:
            try:
                asset = db.session.get(Asset, int(asset_raw))
                if asset is None:
                    errors.append("Selected asset does not exist.")
                elif asset.status in ("E-waste", "Disposed"):
                    errors.append("Asset is already in the e-waste or disposed workflow.")
            except ValueError:
                errors.append("Invalid asset selection.")

        if not is_valid_hazard_input(hazard_raw):
            errors.append("Invalid hazard category.")
        hazard = normalize_hazard_category(hazard_raw)
        if initial_stage not in ("Identified", "Inspected"):
            initial_stage = "Inspected"

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template(
                "ewaste/inspect.html",
                assets=eligible_assets,
                selected_asset_id=asset_raw,
                hazard_categories=HAZARD_CATEGORIES,
                hazard_guidance_map=HAZARD_GUIDANCE,
                asset_types_map=asset_types_map,
                suggested_hazard=suggested_hazard,
                form_data=request.form,
            )

        priority = compute_priority(
            hazard, has_battery=has_battery, damaged_swollen=damaged_swollen
        )
        prev_status = asset.status
        asset.status = "E-waste"
        asset.updated_by = current_user.user_id

        if asset.disposal:
            record = asset.disposal
            record.classification = None
            record.hazard_category = hazard
            record.has_battery = has_battery
            record.crt_display = crt_display
            record.has_lamp = has_lamp
            record.damaged_swollen = damaged_swollen
            record.priority = priority
            record.inspection_notes = notes
            record.storage_location = None
            record.storage_start = None
            record.disposal_date = None
            record.method = None
            record.recycler_id = None
            record.recycler_name = None
            record.recycler_verified = False
            if record.created_by is None:
                record.created_by = current_user.user_id
            record.updated_by = current_user.user_id
        else:
            record = DisposalRecord(
                asset_id=asset.asset_id,
                hazard_category=hazard,
                has_battery=has_battery,
                crt_display=crt_display,
                has_lamp=has_lamp,
                damaged_swollen=damaged_swollen,
                priority=priority,
                inspection_notes=notes,
                status=prev_status,
                created_by=current_user.user_id,
                updated_by=current_user.user_id,
            )
            db.session.add(record)
            db.session.flush()

        log_state_change(
            record,
            "Identified",
            note=notes or f"Marked non-functional/outdated from {prev_status}",
            changed_by=current_user.name,
        )
        if initial_stage == "Inspected":
            priority_note = " [Handle immediately]" if priority == "Handle immediately" else ""
            log_state_change(
                record,
                "Inspected",
                note=f"Inspected; hazard tagged as {hazard}{priority_note}",
                changed_by=current_user.name,
            )

        db.session.commit()
        flash(
            f"Asset '{asset.asset_name}' moved to E-waste ({record.status}).",
            "warning" if is_hazardous(hazard) else "success",
        )
        return redirect(url_for("ewaste.detail", disp_id=record.disp_id))

    return render_template(
        "ewaste/inspect.html",
        assets=eligible_assets,
        selected_asset_id=preselected_asset_id,
        hazard_categories=HAZARD_CATEGORIES,
        hazard_guidance_map=HAZARD_GUIDANCE,
        asset_types_map=asset_types_map,
        suggested_hazard=suggested_hazard,
        form_data={},
    )


@bp.route("/<int:disp_id>")
@login_required
def detail(disp_id):
    """Display e-waste item workflow, hazard guidance, actions, and state log."""
    record = db.get_or_404(DisposalRecord, disp_id)
    today = date.today()
    verified_recyclers = (
        Recycler.query.filter_by(verified=True).order_by(Recycler.name).all()
    )
    departments = Department.query.order_by(Department.dept_name).all()
    storage_days = days_in_storage(record, today=today)
    storage_limit = get_storage_limit_days(record.hazard_category)
    overdue = is_storage_overdue(record, today=today, limit=storage_limit)

    return render_template(
        "ewaste/detail.html",
        record=record,
        hazard_categories=HAZARD_CATEGORIES,
        classifications=CLASSIFICATIONS,
        verified_recyclers=verified_recyclers,
        departments=departments,
        is_hazardous=is_hazardous(record.hazard_category),
        hazard_guidance=get_hazard_guidance(record.hazard_category),
        storage_days=storage_days,
        storage_overdue=overdue,
        storage_limit=storage_limit,
        today=today,
    )


@bp.route("/<int:disp_id>/mark-inspected", methods=["POST"])
@login_required
def mark_inspected(disp_id):
    """Complete inspection on an Identified e-waste item."""
    record = db.get_or_404(DisposalRecord, disp_id)
    hazard_raw = request.form.get("hazard_category", record.hazard_category or "Low hazard").strip()
    notes = request.form.get("inspection_notes", "").strip()

    if not is_valid_hazard_input(hazard_raw):
        flash("Invalid hazard category.", "danger")
        return redirect(url_for("ewaste.detail", disp_id=disp_id))
    hazard = normalize_hazard_category(hazard_raw)

    record.hazard_category = hazard
    record.priority = compute_priority(
        hazard, has_battery=record.has_battery, damaged_swollen=record.damaged_swollen
    )
    if notes:
        record.inspection_notes = notes
    record.updated_by = current_user.user_id
    log_state_change(
        record,
        "Inspected",
        note=notes or f"Inspected; hazard tagged as {hazard}",
        changed_by=current_user.name,
    )
    db.session.commit()
    flash("Item marked as Inspected.", "success")
    return redirect(url_for("ewaste.detail", disp_id=disp_id))


@bp.route("/<int:disp_id>/classify", methods=["POST"])
@login_required
def classify(disp_id):
    """Classify an inspected item as Reusable, Repairable, or Recyclable."""
    record = db.get_or_404(DisposalRecord, disp_id)
    classification = request.form.get("classification", "").strip()
    hazard_raw = request.form.get("hazard_category", record.hazard_category or "Low hazard").strip()

    if classification not in CLASSIFICATIONS:
        flash("Please choose Reusable, Repairable, or Recyclable.", "danger")
        return redirect(url_for("ewaste.detail", disp_id=disp_id))
    if not is_valid_hazard_input(hazard_raw):
        flash("Invalid hazard category.", "danger")
        return redirect(url_for("ewaste.detail", disp_id=disp_id))
    hazard = normalize_hazard_category(hazard_raw)

    record.classification = classification
    record.hazard_category = hazard
    record.priority = compute_priority(
        hazard, has_battery=record.has_battery, damaged_swollen=record.damaged_swollen
    )
    record.updated_by = current_user.user_id
    log_state_change(
        record,
        "Classified",
        note=f"Classified as {classification} (Hazard: {hazard})",
        changed_by=current_user.name,
    )
    db.session.commit()
    flash(f"Classified as {classification}.", "success")
    return redirect(url_for("ewaste.detail", disp_id=disp_id))


@bp.route("/<int:disp_id>/reallocate", methods=["POST"])
@login_required
def reallocate(disp_id):
    """Reuse path: reallocate a Reusable item to a department and return to Active."""
    record = db.get_or_404(DisposalRecord, disp_id)
    if record.classification != "Reusable":
        flash("Only items classified as Reusable can be reallocated.", "danger")
        return redirect(url_for("ewaste.detail", disp_id=disp_id))

    dept_raw = request.form.get("dept_id", "").strip()
    try:
        dept = db.session.get(Department, int(dept_raw))
    except (TypeError, ValueError):
        dept = None

    if dept is None:
        flash("Please select a valid target department.", "danger")
        return redirect(url_for("ewaste.detail", disp_id=disp_id))

    asset = record.asset
    old_dept = asset.department.dept_name if asset.department else "Unassigned"
    asset.dept_id = dept.dept_id
    asset.status = "Active"
    asset.updated_by = current_user.user_id
    record.updated_by = current_user.user_id
    log_state_change(
        record,
        "Reallocated",
        note=f"Reused and returned to Active ({old_dept} -> {dept.dept_name})",
        changed_by=current_user.name,
    )
    db.session.commit()
    flash(
        f"Asset '{asset.asset_name}' reallocated to {dept.dept_name} and returned to Active.",
        "success",
    )
    return redirect(url_for("assets.detail_asset", asset_id=asset.asset_id))


@bp.route("/<int:disp_id>/send-to-maintenance", methods=["POST"])
@login_required
def send_to_maintenance(disp_id):
    """Send a Repairable item back to maintenance and set asset.status = Repair."""
    record = db.get_or_404(DisposalRecord, disp_id)
    if record.classification != "Repairable":
        flash("Only items classified as Repairable can be sent to maintenance.", "danger")
        return redirect(url_for("ewaste.detail", disp_id=disp_id))

    issue = request.form.get("issue", "").strip() or (
        record.inspection_notes or "Returned from e-waste inspection for repair"
    )
    asset = record.asset
    asset.status = "Repair"
    asset.updated_by = current_user.user_id
    record.updated_by = current_user.user_id
    db.session.add(
        Maintenance(
            asset_id=asset.asset_id,
            maint_date=date.today(),
            issue=issue[:200],
            action_taken="Sent from e-waste inspection",
            status="Open",
            created_by=current_user.user_id,
            updated_by=current_user.user_id,
        )
    )
    log_state_change(
        record,
        "Returned to Maintenance",
        note=issue,
        changed_by=current_user.name,
    )
    db.session.commit()
    flash(f"Asset '{asset.asset_name}' sent to Maintenance (status: Repair).", "info")
    return redirect(url_for("assets.detail_asset", asset_id=asset.asset_id))


@bp.route("/<int:disp_id>/store", methods=["POST"])
@login_required
def move_to_storage(disp_id):
    """Move a classified e-waste item into tracked storage."""
    record = db.get_or_404(DisposalRecord, disp_id)
    location = request.form.get("storage_location", "").strip()
    start_raw = request.form.get("storage_start", "").strip()

    if not location:
        flash("Storage location is required.", "danger")
        return redirect(url_for("ewaste.detail", disp_id=disp_id))

    storage_start = date.today()
    if start_raw:
        try:
            storage_start = date.fromisoformat(start_raw)
        except ValueError:
            flash("Storage start date must be YYYY-MM-DD.", "danger")
            return redirect(url_for("ewaste.detail", disp_id=disp_id))

    record.storage_location = location
    record.storage_start = storage_start
    record.updated_by = current_user.user_id
    log_state_change(
        record,
        "Stored",
        note=f"Stored at {location} since {storage_start.isoformat()}",
        changed_by=current_user.name,
    )
    db.session.commit()
    flash(f"Moved to storage at '{location}'.", "success")
    return redirect(url_for("ewaste.detail", disp_id=disp_id))


@bp.route("/<int:disp_id>/handover", methods=["POST"])
@login_required
def handover(disp_id):
    """Hand over a stored e-waste item to a verified recycler only."""
    record = db.get_or_404(DisposalRecord, disp_id)
    recycler_raw = request.form.get("recycler_id", "").strip()
    method = request.form.get("method", "").strip() or "Certified Recycling"

    try:
        recycler = db.session.get(Recycler, int(recycler_raw))
    except (TypeError, ValueError):
        recycler = None

    if recycler is None:
        flash("Please select a valid recycler.", "danger")
        return redirect(url_for("ewaste.detail", disp_id=disp_id))
    if not recycler.verified:
        flash("Only verified recyclers can be selected for handover.", "danger")
        return redirect(url_for("ewaste.detail", disp_id=disp_id))
    if not recycler.is_authorized_for(record.hazard_category):
        norm_hazard = normalize_hazard_category(record.hazard_category)
        flash(
            f"Recycler '{recycler.name}' is not authorized to handle '{norm_hazard}' hazards.",
            "danger",
        )
        return redirect(url_for("ewaste.detail", disp_id=disp_id))

    record.recycler_id = recycler.recycler_id
    record.recycler_name = recycler.name
    record.recycler_verified = True
    record.method = method
    record.updated_by = current_user.user_id
    log_state_change(
        record,
        "Handed to recycler",
        note=f"Handed to {recycler.name} ({recycler.auth_number}) via {method}",
        changed_by=current_user.name,
    )
    db.session.commit()
    flash(f"Handed over to verified recycler '{recycler.name}'.", "success")
    return redirect(url_for("ewaste.detail", disp_id=disp_id))


@bp.route("/<int:disp_id>/dispose", methods=["POST"])
@login_required
@role_required("admin")
def confirm_disposal(disp_id):
    """Admin-only final approval marking the item and asset as Disposed."""
    record = db.get_or_404(DisposalRecord, disp_id)
    if not record.recycler_verified or not record.recycler_name:
        flash("Item must be handed over to a verified recycler before disposal.", "danger")
        return redirect(url_for("ewaste.detail", disp_id=disp_id))

    date_raw = request.form.get("disposal_date", "").strip()
    method = request.form.get("method", "").strip() or record.method or "Certified Recycling"

    disposal_date = date.today()
    if date_raw:
        try:
            disposal_date = date.fromisoformat(date_raw)
        except ValueError:
            flash("Disposal date must be YYYY-MM-DD.", "danger")
            return redirect(url_for("ewaste.detail", disp_id=disp_id))

    record.disposal_date = disposal_date
    record.method = method
    record.updated_by = current_user.user_id
    record.asset.status = "Disposed"
    record.asset.updated_by = current_user.user_id
    log_state_change(
        record,
        "Disposed",
        note=f"Disposed on {disposal_date.isoformat()} via {method} ({record.recycler_name})",
        changed_by=current_user.name,
    )
    db.session.commit()
    flash(f"Asset '{record.asset.asset_name}' marked as Disposed.", "success")
    return redirect(url_for("ewaste.detail", disp_id=disp_id))


@bp.route("/<int:disp_id>/certificate.pdf")
@login_required
@role_required("admin")
def certificate_pdf(disp_id):
    """Download a ReportLab PDF disposal certificate for a disposed asset."""
    record = db.get_or_404(DisposalRecord, disp_id)
    if record.status != "Disposed":
        flash("Disposal certificate is only available after final disposal.", "warning")
        return redirect(url_for("ewaste.detail", disp_id=disp_id))

    pdf_buffer = generate_disposal_certificate_pdf(record)
    safe_name = (record.asset.asset_name if record.asset else f"asset-{disp_id}").replace(" ", "_")
    return send_file(
        pdf_buffer,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=f"disposal-certificate-{safe_name}.pdf",
    )


@bp.route("/recyclers", methods=["GET", "POST"])
@login_required
@role_required("admin")
def recyclers():
    """List authorized recyclers and allow Admins to register new recyclers."""
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        auth_number = request.form.get("auth_number", "").strip()
        contact_info = request.form.get("contact_info", "").strip()
        verified = bool(request.form.get("verified"))
        authorized_list = [
            h for h in request.form.getlist("authorized_hazards") if h in HAZARD_CATEGORIES
        ]
        authorized_hazards = ", ".join(authorized_list)

        if not name or not auth_number:
            flash("Recycler name and authorisation number are required.", "danger")
        elif Recycler.query.filter(
            (Recycler.name == name) | (Recycler.auth_number == auth_number)
        ).first():
            flash("A recycler with that name or authorisation number already exists.", "danger")
        else:
            db.session.add(
                Recycler(
                    name=name,
                    auth_number=auth_number,
                    contact_info=contact_info,
                    verified=verified,
                    authorized_hazards=authorized_hazards,
                )
            )
            db.session.commit()
            flash(f"Recycler '{name}' added to register.", "success")
            return redirect(url_for("ewaste.recyclers"))

    all_recyclers = Recycler.query.order_by(Recycler.verified.desc(), Recycler.name).all()
    return render_template(
        "ewaste/recyclers.html",
        recyclers=all_recyclers,
        hazard_categories=HAZARD_CATEGORIES,
    )


@bp.route("/recyclers/<int:recycler_id>/toggle-verify", methods=["POST"])
@login_required
@role_required("admin")
def toggle_recycler_verified(recycler_id):
    """Admin-only toggle for a recycler's verified status."""
    recycler = db.get_or_404(Recycler, recycler_id)
    recycler.verified = not recycler.verified
    db.session.commit()
    state = "Verified" if recycler.verified else "Unverified"
    flash(f"Recycler '{recycler.name}' marked as {state}.", "info")
    return redirect(url_for("ewaste.recyclers"))
