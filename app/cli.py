import click
from flask.cli import with_appcontext

from .models import User, db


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
