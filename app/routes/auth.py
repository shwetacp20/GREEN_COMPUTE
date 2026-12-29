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
from flask_mail import Message
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from werkzeug.security import generate_password_hash

from ..models import User, db

bp = Blueprint("auth", __name__, url_prefix="/auth")
reset_bp = Blueprint("auth_reset", __name__)

PASSWORD_RESET_SALT = "admin-password-reset"
PASSWORD_RESET_MAX_AGE = 900  # 15 minutes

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


def _get_reset_serializer():
    """Return URLSafeTimedSerializer bound to the current app's SECRET_KEY."""
    return URLSafeTimedSerializer(current_app.config["SECRET_KEY"])


def _verify_admin_reset_token(token):
    """Validate 15-minute signed token and return the active admin User, or None."""
    serializer = _get_reset_serializer()
    try:
        email = serializer.loads(
            token, salt=PASSWORD_RESET_SALT, max_age=PASSWORD_RESET_MAX_AGE
        )
    except (SignatureExpired, BadSignature):
        return None
    user = User.query.filter_by(email=str(email).strip().lower()).first()
    if user is None or user.role != "admin" or not user.is_active:
        return None
    return user


@reset_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    """Admin-only password reset link request (never issues links for lab assistants)."""
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        if not email:
            flash("Please enter your account email address.", "danger")
            return render_template("auth/forgot_password.html")

        user = User.query.filter_by(email=email).first()
        if user and user.role == "lab_assistant":
            flash("Lab Assistants must contact an Admin to reset their password.", "warning")
            return render_template("auth/forgot_password.html", email=email)

        if user and user.role == "admin" and user.is_active:
            from .. import mail

            token = _get_reset_serializer().dumps(user.email, salt=PASSWORD_RESET_SALT)
            reset_url = url_for(
                "auth_reset.reset_password", token=token, _external=True
            )
            msg = Message(
                subject="Green-Compute Admin Password Reset",
                recipients=[user.email],
                body=(
                    "A password reset was requested for your Green-Compute Admin account.\n\n"
                    f"Open this link within 15 minutes to set a new password:\n{reset_url}\n\n"
                    "If you did not request this, you can safely ignore this email."
                ),
            )
            try:
                mail.send(msg)
            except Exception as exc:
                current_app.logger.exception(
                    "Failed to send admin password reset email to %s: %s",
                    user.email,
                    exc,
                )
                flash("Could not send email right now. Please try again later.", "danger")
                return redirect(url_for("auth_reset.forgot_password"))

        flash(
            "If an Admin account exists with that email, a password reset link has been sent to your inbox.",
            "info",
        )
        return redirect(url_for("auth_reset.forgot_password"))

    return render_template("auth/forgot_password.html")


@reset_bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    """Verify 15-minute signed token and reset an Admin user's password."""
    user = _verify_admin_reset_token(token)
    if user is None:
        flash("That password reset link is invalid or has expired.", "danger")
        return redirect(url_for("auth_reset.forgot_password"))

    if request.method == "POST":
        new_password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")

        if len(new_password) < 8:
            flash("New password must be at least 8 characters.", "danger")
        elif new_password != confirm:
            flash("Passwords do not match.", "danger")
        else:
            user.password_hash = generate_password_hash(new_password)
            db.session.commit()
            flash("Admin password has been reset. You can now sign in.", "success")
            return redirect(url_for("auth.login"))

    return render_template("auth/reset_password.html", token=token, user=user)
