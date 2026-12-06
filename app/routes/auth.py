from functools import wraps
from urllib.parse import urlparse

from flask import (
    Blueprint,
    abort,
    current_app,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required, login_user, logout_user

from ..models import User

bp = Blueprint("auth", __name__, url_prefix="/auth")

ROLE_LABELS = {
    "admin": "Admin",
    "lab_assistant": "Lab Assistant",
}


def role_required(*roles):
    """Restrict access to authenticated users holding one of `roles`."""

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if not current_user.is_authenticated:
                return current_app.login_manager.unauthorized()
            if current_user.role not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped

    return decorator


def _is_safe_next_url(target):
    """Return True if target is a relative path on this application."""
    if not target:
        return False
    parsed = urlparse(target)
    return not parsed.scheme and not parsed.netloc and target.startswith("/")


def _default_home_for_user(user):
    """Return the default landing route for a user's role."""
    if user.is_admin:
        return url_for("dashboard.index")
    return url_for("assets.list_assets")


@bp.route("/login", methods=["GET", "POST"])
def login():
    """Authenticate an active admin or lab_assistant user and start a session."""
    if current_user.is_authenticated:
        return redirect(_default_home_for_user(current_user))

    selected_role = request.form.get("role", "lab_assistant").strip()
    entered_email = None

    if request.method == "POST":
        entered_email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        remember = bool(request.form.get("remember"))

        if selected_role not in ROLE_LABELS:
            flash("Please select a valid login role.", "danger")
            return render_template(
                "auth/login.html",
                next=request.args.get("next", ""),
                selected_role="lab_assistant",
                email=entered_email,
            )

        user = User.query.filter_by(email=entered_email).first()
        if not user or not user.check_password(password):
            flash("Invalid email or password.", "danger")
            return render_template(
                "auth/login.html",
                next=request.args.get("next", ""),
                selected_role=selected_role,
                email=entered_email,
            )

        if user.role != selected_role:
            flash(
                f"This account is not registered as {ROLE_LABELS[selected_role]}",
                "danger",
            )
            return render_template(
                "auth/login.html",
                next=request.args.get("next", ""),
                selected_role=selected_role,
                email=entered_email,
            )

        if not user.is_active:
            flash(
                "Your account has been deactivated. Contact an administrator.",
                "danger",
            )
            return render_template(
                "auth/login.html",
                next=request.args.get("next", ""),
                selected_role=selected_role,
                email=entered_email,
            )

        login_user(user, remember=remember)
        flash(f"Welcome back, {user.name}.", "success")

        next_page = request.args.get("next") or request.form.get("next")
        if user.is_admin and _is_safe_next_url(next_page):
            return redirect(next_page)
        if not user.is_admin and _is_safe_next_url(next_page) and next_page not in ("/", "/dashboard"):
            return redirect(next_page)
        return redirect(_default_home_for_user(user))

    return render_template(
        "auth/login.html",
        next=request.args.get("next", ""),
        selected_role=selected_role if selected_role in ROLE_LABELS else "lab_assistant",
        email=entered_email,
    )


@bp.route("/logout", methods=["GET", "POST"])
@login_required
def logout():
    """End the current user session."""
    logout_user()
    flash("You have been signed out.", "info")
    return redirect(url_for("auth.login"))
