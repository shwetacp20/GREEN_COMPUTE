from datetime import date

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import login_required

from ..models import Department, LabClosure, db
from ..services.energy_service import recompute_energy_records
from .auth import role_required

bp = Blueprint("calendar", __name__, url_prefix="/calendar")

CLOSURE_REASONS = ["Exam", "Vacation", "Holiday", "Maintenance"]
USAGE_LEVELS = ["off", "idle"]


def _parse_closure_form(form):
    """Validate and parse LabClosure form inputs; return (errors, values)."""
    errors = []
    dept_raw = form.get("department_id", "").strip()
    start_raw = form.get("start_date", "").strip()
    end_raw = form.get("end_date", "").strip()
    reason = form.get("reason", "").strip()
    usage_level = form.get("usage_level", "off").strip().lower()
    idle_raw = form.get("idle_fraction", "0.3").strip()

    department_id = None
    if dept_raw:
        try:
            dept_id = int(dept_raw)
            dept = db.session.get(Department, dept_id)
            if dept is None:
                errors.append("Selected department does not exist.")
            else:
                department_id = dept.dept_id
        except ValueError:
            errors.append("Invalid department selection.")

    start_date = None
    end_date = None
    try:
        start_date = date.fromisoformat(start_raw)
    except ValueError:
        errors.append("Start date must be in YYYY-MM-DD format.")
    try:
        end_date = date.fromisoformat(end_raw)
    except ValueError:
        errors.append("End date must be in YYYY-MM-DD format.")

    if start_date and end_date and end_date < start_date:
        errors.append("End date cannot be before start date.")

    if not reason:
        errors.append("Closure reason is required.")

    if usage_level not in USAGE_LEVELS:
        errors.append("Usage level must be 'off' or 'idle'.")

    try:
        idle_fraction = float(idle_raw) if idle_raw != "" else 0.3
        if not 0.0 <= idle_fraction <= 1.0:
            errors.append("Idle fraction must be between 0.0 and 1.0.")
    except ValueError:
        idle_fraction = 0.3
        errors.append("Idle fraction must be a valid number.")

    return errors, {
        "department_id": department_id,
        "start_date": start_date,
        "end_date": end_date,
        "reason": reason[:80],
        "usage_level": usage_level,
        "idle_fraction": idle_fraction,
    }


def _find_overlapping_closures(department_id, start_date, end_date, exclude_id=None):
    """Return existing LabClosure rows overlapping [start_date, end_date] for the same lab."""
    query = LabClosure.query.filter(
        LabClosure.start_date <= end_date,
        LabClosure.end_date >= start_date,
    )
    if exclude_id is not None:
        query = query.filter(LabClosure.id != exclude_id)
    if department_id is not None:
        query = query.filter(
            (LabClosure.department_id == department_id)
            | (LabClosure.department_id.is_(None))
        )
    return query.all()


@bp.route("", methods=["GET", "POST"], strict_slashes=False)
@login_required
def index():
    """View Lab Calendar closures (all users) and add a closure (Admin only)."""
    departments = Department.query.order_by(Department.dept_name.asc()).all()
    closures = LabClosure.query.order_by(
        LabClosure.start_date.desc(), LabClosure.id.desc()
    ).all()

    if request.method == "POST":
        return _handle_create(departments, closures)

    return render_template(
        "calendar/index.html",
        departments=departments,
        closures=closures,
        editing=None,
        form_data={},
        reasons=CLOSURE_REASONS,
        today=date.today().isoformat(),
    )


@role_required("admin")
def _handle_create(departments, closures):
    errors, values = _parse_closure_form(request.form)
    if errors:
        for err in errors:
            flash(err, "danger")
        return render_template(
            "calendar/index.html",
            departments=departments,
            closures=closures,
            editing=None,
            form_data=request.form,
            reasons=CLOSURE_REASONS,
            today=date.today().isoformat(),
        )

    overlaps = _find_overlapping_closures(
        values["department_id"], values["start_date"], values["end_date"]
    )
    if overlaps:
        flash(
            f"Warning: This closure overlaps with {len(overlaps)} existing closure(s) for the same lab.",
            "warning",
        )

    closure = LabClosure(**values)
    db.session.add(closure)
    db.session.commit()

    updated = recompute_energy_records(
        closure.start_date, closure.end_date, department_id=closure.department_id
    )
    msg = f"Closure '{closure.reason}' saved."
    if updated:
        msg += f" Recomputed {updated} estimated energy record(s)."
    flash(msg, "success")
    return redirect(url_for("calendar.index"))


@bp.route("/<int:closure_id>/edit", methods=["GET", "POST"])
@login_required
@role_required("admin")
def edit_closure(closure_id):
    """Edit an existing lab closure (Admin only) and recompute affected estimates."""
    closure = db.get_or_404(LabClosure, closure_id)
    departments = Department.query.order_by(Department.dept_name.asc()).all()
    closures = LabClosure.query.order_by(
        LabClosure.start_date.desc(), LabClosure.id.desc()
    ).all()

    if request.method == "POST":
        errors, values = _parse_closure_form(request.form)
        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template(
                "calendar/index.html",
                departments=departments,
                closures=closures,
                editing=closure,
                form_data=request.form,
                reasons=CLOSURE_REASONS,
                today=date.today().isoformat(),
            )

        overlaps = _find_overlapping_closures(
            values["department_id"],
            values["start_date"],
            values["end_date"],
            exclude_id=closure.id,
        )
        if overlaps:
            flash(
                f"Warning: This closure overlaps with {len(overlaps)} existing closure(s) for the same lab.",
                "warning",
            )

        old_start, old_end, old_dept = (
            closure.start_date,
            closure.end_date,
            closure.department_id,
        )
        closure.department_id = values["department_id"]
        closure.start_date = values["start_date"]
        closure.end_date = values["end_date"]
        closure.reason = values["reason"]
        closure.usage_level = values["usage_level"]
        closure.idle_fraction = values["idle_fraction"]
        db.session.commit()

        recompute_dept = (
            None if old_dept != closure.department_id else closure.department_id
        )
        updated = recompute_energy_records(
            min(old_start, closure.start_date),
            max(old_end, closure.end_date),
            department_id=recompute_dept,
        )
        msg = f"Closure '{closure.reason}' updated."
        if updated:
            msg += f" Recomputed {updated} estimated energy record(s)."
        flash(msg, "success")
        return redirect(url_for("calendar.index"))

    return render_template(
        "calendar/index.html",
        departments=departments,
        closures=closures,
        editing=closure,
        form_data={},
        reasons=CLOSURE_REASONS,
        today=date.today().isoformat(),
    )


@bp.route("/<int:closure_id>/delete", methods=["POST"])
@login_required
@role_required("admin")
def delete_closure(closure_id):
    """Delete a lab closure (Admin only) and recompute affected estimates."""
    closure = db.get_or_404(LabClosure, closure_id)
    start_d, end_d, dept_id, reason = (
        closure.start_date,
        closure.end_date,
        closure.department_id,
        closure.reason,
    )
    db.session.delete(closure)
    db.session.commit()

    updated = recompute_energy_records(start_d, end_d, department_id=dept_id)
    msg = f"Closure '{reason}' deleted."
    if updated:
        msg += f" Recomputed {updated} estimated energy record(s)."
    flash(msg, "info")
    return redirect(url_for("calendar.index"))
