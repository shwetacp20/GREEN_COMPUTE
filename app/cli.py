import click
from flask.cli import with_appcontext

from .models import User, db
from .services.energy_calc import generate_daily_records
from .services.energy_service import audit_energy_assets, backfill_energy_records


@click.command("create-admin")
@click.option("--name", prompt="Admin name", default="Admin", show_default=True)
@click.option("--email", prompt="Admin email")
@click.option(
    "--password",
    prompt="Admin password",
    hide_input=True,
    confirmation_prompt=True,
)
@with_appcontext
def create_admin_command(name, email, password):
    """Create the initial admin account interactively from terminal input."""
    clean_name = name.strip() or "Admin"
    clean_email = email.strip().lower()

    if not clean_email or "@" not in clean_email:
        raise click.ClickException("A valid email address is required.")
    if len(password) < 6:
        raise click.ClickException("Password must be at least 6 characters.")
    if User.query.filter_by(email=clean_email).first():
        raise click.ClickException(f"A user with email '{clean_email}' already exists.")

    admin = User(name=clean_name, email=clean_email, role="admin", active=True)
    admin.set_password(password)
    db.session.add(admin)
    db.session.commit()
    click.echo(f"Admin account created for {clean_email}.")


@click.command("record-energy")
@with_appcontext
def record_energy_command():
    """Record today's EnergyRecord for each active asset (safe to run twice)."""
    created = generate_daily_records()
    click.echo(f"Recorded daily energy for {created} active asset(s).")


@click.command("energy-audit")
@with_appcontext
def energy_audit_command():
    """List assets with no EnergyRecord rows or missing rated_watts/daily_hours."""
    findings = audit_energy_assets()
    if not findings:
        click.echo("All assets have energy records and valid power specs.")
        return
    for item in findings:
        asset = item["asset"]
        reasons = []
        if item["record_count"] == 0:
            reasons.append("no EnergyRecord rows")
        if item["missing_specs"]:
            reasons.append("missing rated_watts/daily_hours")
        click.echo(
            f"#{asset.asset_id} {asset.asset_name} ({asset.type}, {asset.status}): "
            + ", ".join(reasons)
        )


@click.command("backfill-energy")
@click.option("--days", default=30, show_default=True, type=int, help="Days to backfill.")
@click.option(
    "--missing-only",
    is_flag=True,
    default=False,
    help="Only backfill assets that currently have zero EnergyRecord rows.",
)
@with_appcontext
def backfill_energy_command(days, missing_only):
    """Backfill estimated baseline EnergyRecord rows without overwriting existing data."""
    if days <= 0:
        raise click.ClickException("--days must be greater than 0.")
    created = backfill_energy_records(days=days, missing_only=missing_only)
    click.echo(f"Backfilled {created} estimated energy record(s) (backfilled=True).")
