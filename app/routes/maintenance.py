from datetime import date

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..models import Asset, Maintenance, db

bp = Blueprint("maintenance", __name__, url_prefix="/maintenance")


def _sync_asset_repair_status(asset, user_id=None):
    """Set asset status to Repair while open work exists, or Active once resolved."""
    has_open = (
        Maintenance.query.filter_by(asset_id=asset.asset_id, status="Open").first()
        is not None
    )
    if has_open:
        if asset.status != "Repair" and user_id is not None:
            asset.updated_by = user_id
        asset.status = "Repair"
    elif asset.status == "Repair":
        asset.status = "Active"
        if user_id is not None:
            asset.updated_by = user_id


@bp.route("", strict_slashes=False)
@login_required
def list_maintenance():
    """List maintenance records with optional status or due-state filters."""
    status_filter = request.args.get("status", "").strip()
    today = date.today()

    query = Maintenance.query.join(Asset)
    if status_filter in ("Open", "Completed"):
        query = query.filter(Maintenance.status == status_filter)
    elif status_filter == "overdue":
        query = query.filter(
            Maintenance.next_maint_date.isnot(None),
            Maintenance.next_maint_date < today,
            Asset.status != "Disposed",
        )

    records = query.order_by(
        Maintenance.maint_date.desc(), Maintenance.maint_id.desc()
    ).all()

    return render_template(
        "maintenance/list.html",
        records=records,
        status_filter=status_filter,
        today=today,
    )


@bp.route("/new", methods=["GET", "POST"])
@login_required
def log_maintenance():
    """Log a new maintenance entry and update the asset status if work is open."""
    assets = Asset.query.order_by(Asset.asset_name).all()
    preselected_asset_id = request.args.get("asset_id", "")

    if request.method == "POST":
        asset_raw = request.form.get("asset_id", "").strip()
        maint_date_raw = request.form.get("maint_date", "").strip()
        next_date_raw = request.form.get("next_maint_date", "").strip()
        issue = request.form.get("issue", "").strip()
        action_taken = request.form.get("action_taken", "").strip()
        work_status = request.form.get("status", "Open").strip()

        errors = []
        asset = None
        if not asset_raw:
            errors.append("Please select an asset.")
        else:
            try:
                asset = db.session.get(Asset, int(asset_raw))
                if asset is None:
                    errors.append("Selected asset does not exist.")
            except ValueError:
                errors.append("Invalid asset selection.")

        if not issue:
            errors.append("Issue description is required.")
        if work_status not in ("Open", "Completed"):
            errors.append("Invalid maintenance status.")

        maint_date = date.today()
        if maint_date_raw:
            try:
                maint_date = date.fromisoformat(maint_date_raw)
            except ValueError:
                errors.append("Maintenance date must be in YYYY-MM-DD format.")

        next_maint_date = None
        if next_date_raw:
            try:
                next_maint_date = date.fromisoformat(next_date_raw)
            except ValueError:
                errors.append("Next due date must be in YYYY-MM-DD format.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template(
                "maintenance/form.html",
                assets=assets,
                selected_asset_id=asset_raw,
                form_data=request.form,
                today=date.today().isoformat(),
            )

        record = Maintenance(
            asset_id=asset.asset_id,
            maint_date=maint_date,
            issue=issue,
            action_taken=action_taken,
            next_maint_date=next_maint_date,
            status=work_status,
            created_by=current_user.user_id,
            updated_by=current_user.user_id,
        )
        db.session.add(record)
        db.session.flush()
        _sync_asset_repair_status(asset, user_id=current_user.user_id)
        db.session.commit()

        flash(f"Maintenance logged for '{asset.asset_name}'.", "success")
        return redirect(url_for("assets.detail_asset", asset_id=asset.asset_id))

    return render_template(
        "maintenance/form.html",
        assets=assets,
        selected_asset_id=preselected_asset_id,
        form_data={},
        today=date.today().isoformat(),
    )


@bp.route("/<int:maint_id>")
@login_required
def detail_maintenance(maint_id):
    """Display full maintenance record details including audit trail."""
    record = db.get_or_404(Maintenance, maint_id)
    return render_template(
        "maintenance/detail.html",
        record=record,
        today=date.today(),
    )


@bp.route("/<int:maint_id>/complete", methods=["POST"])
@login_required
def complete_maintenance(maint_id):
    """Mark an open maintenance record as Completed and sync asset status."""
    record = db.get_or_404(Maintenance, maint_id)
    action = request.form.get("action_taken", "").strip()
    if action:
        record.action_taken = action
    record.status = "Completed"
    record.updated_by = current_user.user_id
    _sync_asset_repair_status(record.asset, user_id=current_user.user_id)
    db.session.commit()

    flash(f"Maintenance #{record.maint_id} marked as Completed.", "success")
    return redirect(
        request.referrer or url_for("maintenance.list_maintenance")
    )
