from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import current_user, login_required

from ..models import db
from ..services.energy_calc import generate_daily_records
from ..services.energy_service import get_emission_settings
from .auth import role_required

bp = Blueprint("settings", __name__, url_prefix="/settings")


@bp.route("", methods=["GET", "POST"], strict_slashes=False)
@login_required
@role_required("admin")
def index():
    """Admin-only settings page for emission factor and daily energy recording."""
    setting = get_emission_settings()

    if request.method == "POST":
        factor_raw = request.form.get("emission_factor", "").strip()
        source_raw = request.form.get("factor_source", "").strip()
        year_raw = request.form.get("factor_year", "").strip()

        errors = []
        factor_val = None
        try:
            factor_val = float(factor_raw)
            if factor_val <= 0 or factor_val > 10:
                errors.append("Emission factor must be greater than 0 and at most 10.")
        except ValueError:
            errors.append("Emission factor must be a valid number.")

        if not source_raw:
            errors.append("Factor source is required.")

        year_val = None
        try:
            year_val = int(year_raw)
            if year_val < 1990 or year_val > 2100:
                errors.append("Factor year must be between 1990 and 2100.")
        except ValueError:
            errors.append("Factor year must be a valid integer year.")

        if errors:
            for err in errors:
                flash(err, "danger")
        else:
            setting.emission_factor = factor_val
            setting.factor_source = source_raw
            setting.factor_year = year_val
            setting.is_placeholder = False
            db.session.commit()
            flash("Emission factor settings updated.", "success")
            return redirect(url_for("settings.index"))

    return render_template("settings/index.html", setting=setting)


@bp.route("/record-energy", methods=["POST"])
@login_required
@role_required("admin")
def record_energy_now():
    """Run today's daily energy recording from the Admin Settings page."""
    created = generate_daily_records()
    if created:
        flash(f"Recorded today's energy for {created} active asset(s).", "success")
    else:
        flash("Today's energy records are already up to date for all active assets.", "info")
    return redirect(url_for("settings.index"))


@bp.route("/change-password", methods=["POST"])
@login_required
@role_required("admin")
def change_admin_password():
    """Allow the signed-in Admin to change their own password."""
    new_password = request.form.get("password", "")
    confirm = request.form.get("confirm_password", "")

    if len(new_password) < 8:
        flash("New password must be at least 8 characters.", "danger")
    elif new_password != confirm:
        flash("Passwords do not match.", "danger")
    else:
        current_user.set_password(new_password)
        db.session.commit()
        flash("Your Admin password has been updated.", "success")
    return redirect(url_for("settings.index"))
