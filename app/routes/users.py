from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..models import VALID_ROLES, Asset, DisposalRecord, Maintenance, User, db
from .auth import role_required

bp = Blueprint("users", __name__, url_prefix="/users")


@bp.route("", strict_slashes=False)
@login_required
@role_required("admin")
def index():
    """List all admin and lab_assistant accounts."""
    users = User.query.order_by(User.role.asc(), User.name.asc()).all()
    return render_template("users/index.html", users=users)


@bp.route("/new", methods=["GET", "POST"])
@login_required
@role_required("admin")
def create_user():
    """Add a new lab assistant (or admin) account."""
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        role = request.form.get("role", "lab_assistant").strip()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        errors = []
        if not name or not email or not password:
            errors.append("Name, email, and password are required.")
        if role not in VALID_ROLES:
            errors.append("Role must be admin or lab_assistant.")
        if password and len(password) < 6:
            errors.append("Password must be at least 6 characters.")
        if password != confirm:
            errors.append("Passwords do not match.")
        if email and User.query.filter_by(email=email).first():
            errors.append("An account with that email already exists.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template(
                "users/form.html",
                user=None,
                form_data=request.form,
                roles=VALID_ROLES,
            )

        user = User(name=name, email=email, role=role, active=True)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        flash(f"User '{user.name}' ({user.role}) created.", "success")
        return redirect(url_for("users.index"))

    return render_template(
        "users/form.html",
        user=None,
        form_data={},
        roles=VALID_ROLES,
    )


@bp.route("/<int:user_id>/edit", methods=["GET", "POST"])
@login_required
@role_required("admin")
def edit_user(user_id):
    """Edit a user's name, email, or role."""
    user = db.get_or_404(User, user_id)

    if request.method == "POST":
        name = request.form.get("name", "").strip()
        email = request.form.get("email", "").strip().lower()
        role = request.form.get("role", user.role).strip()

        errors = []
        if not name or not email:
            errors.append("Name and email are required.")
        if role not in VALID_ROLES:
            errors.append("Role must be admin or lab_assistant.")
        if user.user_id == current_user.user_id and role != "admin":
            errors.append("You cannot remove your own admin role.")
        existing = User.query.filter_by(email=email).first()
        if existing and existing.user_id != user.user_id:
            errors.append("Another user already uses that email.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template(
                "users/form.html",
                user=user,
                form_data=request.form,
                roles=VALID_ROLES,
            )

        user.name = name
        user.email = email
        user.role = role
        db.session.commit()
        flash(f"Updated account for '{user.name}'.", "success")
        return redirect(url_for("users.index"))

    return render_template(
        "users/form.html",
        user=user,
        form_data={},
        roles=VALID_ROLES,
    )


@bp.route("/<int:user_id>/toggle-active", methods=["POST"])
@login_required
@role_required("admin")
def toggle_active(user_id):
    """Deactivate or reactivate a user account (self-deactivation blocked)."""
    user = db.get_or_404(User, user_id)
    if user.user_id == current_user.user_id:
        flash("You cannot deactivate your own account.", "danger")
        return redirect(url_for("users.index"))

    user.active = not user.active
    db.session.commit()
    state = "reactivated" if user.active else "deactivated"
    flash(f"Account '{user.email}' {state}.", "info")
    return redirect(url_for("users.index"))


@bp.route("/<int:user_id>/reset-password", methods=["GET", "POST"])
@login_required
@role_required("admin")
def reset_password(user_id):
    """Allow an admin to reset another user's password."""
    user = db.get_or_404(User, user_id)

    if request.method == "POST":
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        if len(password) < 6:
            flash("New password must be at least 6 characters.", "danger")
        elif password != confirm:
            flash("Passwords do not match.", "danger")
        else:
            user.set_password(password)
            db.session.commit()
            flash(f"Password reset for '{user.email}'.", "success")
            return redirect(url_for("users.index"))

    return render_template("users/reset_password.html", user=user)


@bp.route("/<int:user_id>/delete", methods=["POST"])
@login_required
@role_required("admin")
def delete_user(user_id):
    """Permanently delete a lab_assistant user after nullifying historical audit FKs."""
    user = db.get_or_404(User, user_id)
    if user.user_id == current_user.user_id:
        flash("You cannot delete your own account.", "danger")
        return redirect(url_for("users.index"))
    if user.role != "lab_assistant":
        flash("Only Lab Assistant accounts can be permanently deleted.", "danger")
        return redirect(url_for("users.index"))

    for model in (Asset, Maintenance, DisposalRecord):
        model.query.filter_by(created_by=user.user_id).update(
            {"created_by": None}, synchronize_session=False
        )
        model.query.filter_by(updated_by=user.user_id).update(
            {"updated_by": None}, synchronize_session=False
        )

    email = user.email
    db.session.delete(user)
    db.session.commit()
    flash(f"Permanently deleted Lab Assistant account '{email}'.", "info")
    return redirect(url_for("users.index"))
