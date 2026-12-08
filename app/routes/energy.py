from datetime import date, timedelta

from flask import Blueprint, flash, redirect, render_template, request, url_for
from flask_login import login_required
from sqlalchemy import func

from ..models import Asset, EnergyRecord, db
from ..services.energy_calc import (
    daily_energy,
    generate_daily_records,
    upsert_manual_reading,
)
from ..services.energy_service import get_emission_factor

bp = Blueprint("energy", __name__, url_prefix="/energy")


@bp.route("", strict_slashes=False)
@login_required
def index():
    """Display energy consumption estimates, carbon footprint, and recent records."""
    today = date.today()
    last_30 = today - timedelta(days=29)
    asset_id_raw = request.args.get("asset_id", "").strip()

    records_query = EnergyRecord.query.join(Asset)
    selected_asset_id = ""
    if asset_id_raw:
        try:
            aid = int(asset_id_raw)
            records_query = records_query.filter(EnergyRecord.asset_id == aid)
            selected_asset_id = str(aid)
        except ValueError:
            pass

    recent_records = (
        records_query.order_by(EnergyRecord.date.desc(), EnergyRecord.energy_id.desc())
        .limit(60)
        .all()
    )

    totals_30d = (
        db.session.query(
            func.coalesce(func.sum(EnergyRecord.power_consumption), 0.0),
            func.coalesce(func.sum(EnergyRecord.carbon_emission), 0.0),
        )
        .filter(EnergyRecord.date >= last_30)
        .first()
    )

    today_totals = (
        db.session.query(
            func.coalesce(func.sum(EnergyRecord.power_consumption), 0.0),
            func.coalesce(func.sum(EnergyRecord.carbon_emission), 0.0),
            func.count(EnergyRecord.energy_id),
        )
        .filter(EnergyRecord.date == today)
        .first()
    )

    operational_assets = Asset.query.filter(
        Asset.status.in_(["Active", "Repair"])
    ).order_by(Asset.asset_name).all()
    est_daily_kwh = round(sum(daily_energy(a)[0] for a in operational_assets), 3)
    est_daily_co2 = round(sum(daily_energy(a)[1] for a in operational_assets), 3)

    all_assets = Asset.query.order_by(Asset.asset_name).all()
    recorded_days = db.session.query(func.count(func.distinct(EnergyRecord.date))).scalar() or 0

    return render_template(
        "energy/index.html",
        recent_records=recent_records,
        assets=all_assets,
        selected_asset_id=selected_asset_id,
        stats={
            "kwh_30d": round(float(totals_30d[0]), 2),
            "co2_30d": round(float(totals_30d[1]), 2),
            "today_kwh": round(float(today_totals[0]), 2),
            "today_co2": round(float(today_totals[1]), 2),
            "today_count": int(today_totals[2]),
            "est_daily_kwh": est_daily_kwh,
            "est_daily_co2": est_daily_co2,
            "recorded_days": recorded_days,
            "emission_factor": get_emission_factor(),
        },
        today=today,
    )


@bp.route("/generate-daily", methods=["POST"])
@login_required
def generate_daily():
    """Generate today's estimated EnergyRecord for all operational assets."""
    created = generate_daily_records(date.today())
    if created:
        flash(f"Recorded daily energy estimates for {created} operational asset(s).", "success")
    else:
        flash("Today's energy records are already recorded for all operational assets.", "info")
    return redirect(url_for("energy.index"))


@bp.route("/manual", methods=["GET", "POST"])
@login_required
def manual_entry():
    """Log or overwrite an EnergyRecord with a manual smart-plug / meter reading."""
    assets = Asset.query.order_by(Asset.asset_name).all()
    preselected_asset_id = request.args.get("asset_id", "")

    if request.method == "POST":
        asset_raw = request.form.get("asset_id", "").strip()
        date_raw = request.form.get("date", "").strip()
        kwh_raw = request.form.get("power_consumption", "").strip()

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

        record_date = date.today()
        if date_raw:
            try:
                record_date = date.fromisoformat(date_raw)
            except ValueError:
                errors.append("Date must be in YYYY-MM-DD format.")

        kwh = 0.0
        try:
            kwh = float(kwh_raw)
            if kwh < 0:
                errors.append("Power consumption cannot be negative.")
        except ValueError:
            errors.append("Power consumption (kWh) must be a valid number.")

        if errors:
            for err in errors:
                flash(err, "danger")
            return render_template(
                "energy/manual.html",
                assets=assets,
                selected_asset_id=asset_raw,
                form_data=request.form,
                today=date.today().isoformat(),
                emission_factor=get_emission_factor(),
            )

        record = upsert_manual_reading(asset, record_date, kwh)
        flash(
            f"Saved reading for '{asset.asset_name}' on {record.date.isoformat()}: "
            f"{record.power_consumption} kWh ({record.carbon_emission} kg CO2).",
            "success",
        )
        return redirect(url_for("energy.index", asset_id=asset.asset_id))

    return render_template(
        "energy/manual.html",
        assets=assets,
        selected_asset_id=preselected_asset_id,
        form_data={},
        today=date.today().isoformat(),
        emission_factor=EMISSION_FACTOR,
    )
