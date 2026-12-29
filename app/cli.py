from datetime import date
from pathlib import Path
import sys

import click
from flask.cli import with_appcontext

from .models import User, db
from .services.energy_calc import generate_daily_records
from .services.energy_service import (
    audit_energy_assets,
    backfill_energy_records,
    cleanup_energy_records,
    count_cleanup_energy_records,
    count_recompute_energy_records,
    recompute_energy_records,
)
from .services.predictor import reload_model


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


@click.command("cleanup-energy")
@click.option(
    "--older-than-days",
    default=90,
    show_default=True,
    type=int,
    help="Delete backfilled rows strictly older than this many days.",
)
@click.option(
    "--backfilled-only",
    is_flag=True,
    default=True,
    help="Restrict deletion strictly to rows where backfilled=True.",
)
@with_appcontext
def cleanup_energy_command(older_than_days, backfilled_only):
    """Delete old backfilled energy rows after printing the count and confirming."""
    if older_than_days < 0:
        raise click.ClickException("--older-than-days must be non-negative.")
    cutoff, count = count_cleanup_energy_records(older_than_days=older_than_days)
    click.echo(
        f"Found {count} backfilled energy row(s) older than {cutoff.isoformat()} "
        f"(>{older_than_days} days)."
    )
    if count == 0:
        return
    if not click.confirm(f"Delete {count} backfilled energy row(s)?", default=False):
        click.echo("Cleanup cancelled. No rows deleted.")
        return
    deleted = cleanup_energy_records(
        older_than_days=older_than_days, backfilled_only=backfilled_only
    )
    click.echo(f"Deleted {deleted} backfilled energy row(s).")


@click.command("train-models")
@with_appcontext
def train_models_command():
    """Generate synthetic dataset if missing, train/compare models, and reload predictor."""
    root_dir = str(Path(__file__).resolve().parents[1])
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    from ml.train import train_and_evaluate

    bundle = train_and_evaluate()
    reload_model()
    click.echo(
        f"Trained {bundle['name']} on {bundle['rows']} synthetic rows "
        f"(saved ml/model.joblib and docs/model_results.md)."
    )


@click.command("recompute-energy")
@click.option("--from", "from_raw", required=True, help="Start date (YYYY-MM-DD).")
@click.option("--to", "to_raw", required=True, help="End date (YYYY-MM-DD).")
@with_appcontext
def recompute_energy_command(from_raw, to_raw):
    """Regenerate estimated/backfilled EnergyRecord rows in [from, to] without touching metered rows."""
    try:
        from_date = date.fromisoformat(from_raw.strip())
        to_date = date.fromisoformat(to_raw.strip())
    except ValueError as exc:
        raise click.ClickException("Dates must be in YYYY-MM-DD format.") from exc

    if to_date < from_date:
        raise click.ClickException("--to date cannot be before --from date.")

    count = count_recompute_energy_records(from_date, to_date)
    click.echo(
        f"Found {count} estimated/backfilled row(s) between {from_date.isoformat()} and {to_date.isoformat()}."
    )
    if count == 0:
        return
    if not click.confirm(f"Recompute {count} estimated energy row(s)?", default=False):
        click.echo("Recompute cancelled. No rows modified.")
        return

    updated = recompute_energy_records(from_date, to_date)
    click.echo(f"Recomputed {updated} estimated energy row(s) (metered rows untouched).")
