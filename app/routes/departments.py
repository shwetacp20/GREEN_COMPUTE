from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import login_required

from ..models import Asset, Department, db
from .auth import role_required

bp = Blueprint("departments", __name__, url_prefix="/departments")


@bp.route("", methods=["GET", "POST"], strict_slashes=False)
@login_required
@role_required("admin")
def index():
    """List departments and create new departments (Admin only)."""
    if request.method == "POST":
        dept_name = request.form.get("dept_name", "").strip()
        if not dept_name:
            flash("Department name is required.", "danger")
        elif Department.query.filter_by(dept_name=dept_name).first():
            flash(f"Department '{dept_name}' already exists.", "danger")
        else:
            db.session.add(Department(dept_name=dept_name))
            db.session.commit()
            flash(f"Department '{dept_name}' added.", "success")
            return redirect(url_for("departments.index"))

    departments = Department.query.order_by(Department.dept_name.asc()).all()
    asset_counts = {
        d.dept_id: Asset.query.filter_by(dept_id=d.dept_id).count()
        for d in departments
    }
    return render_template(
        "departments/index.html",
        departments=departments,
        asset_counts=asset_counts,
    )


@bp.route("/<int:dept_id>/edit", methods=["GET", "POST"])
@login_required
@role_required("admin")
def edit_department(dept_id):
    """Rename an existing department (Admin only)."""
    dept = db.get_or_404(Department, dept_id)

    if request.method == "POST":
        dept_name = request.form.get("dept_name", "").strip()
        existing = Department.query.filter_by(dept_name=dept_name).first()
        if not dept_name:
            flash("Department name is required.", "danger")
        elif existing and existing.dept_id != dept.dept_id:
            flash(f"Department '{dept_name}' already exists.", "danger")
        else:
            dept.dept_name = dept_name
            db.session.commit()
            flash(f"Department updated to '{dept.dept_name}'.", "success")
            return redirect(url_for("departments.index"))

    return render_template("departments/edit.html", department=dept)


@bp.route("/<int:dept_id>/delete", methods=["POST"])
@login_required
@role_required("admin")
def delete_department(dept_id):
    """Delete an empty department (Admin only)."""
    dept = db.get_or_404(Department, dept_id)
    if Asset.query.filter_by(dept_id=dept.dept_id).count() > 0:
        flash(
            f"Cannot delete '{dept.dept_name}' while assets are assigned to it.",
            "danger",
        )
        return redirect(url_for("departments.index"))

    name = dept.dept_name
    db.session.delete(dept)
    db.session.commit()
    flash(f"Department '{name}' deleted.", "info")
    return redirect(url_for("departments.index"))
