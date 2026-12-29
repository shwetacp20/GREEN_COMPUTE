from flask import Flask, render_template
from flask_login import LoginManager
from flask_mail import Mail
from flask_migrate import Migrate

from config import Config
from .cli import (
    backfill_energy_command,
    cleanup_energy_command,
    create_admin_command,
    energy_audit_command,
    recompute_energy_command,
    record_energy_command,
    train_models_command,
)
from .models import User, db
from .services.energy_service import get_emission_settings

migrate = Migrate()
login_manager = LoginManager()
mail = Mail()


@login_manager.user_loader
def load_user(user_id):
    """Load the authenticated user from the database by ID."""
    if not user_id:
        return None
    return db.session.get(User, int(user_id))


def create_app(config_class=Config):
    """Create and configure the Flask application instance."""
    app = Flask(__name__)
    app.config.from_object(config_class)

    db.init_app(app)
    migrate.init_app(app, db)
    mail.init_app(app)

    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Please sign in to access this page."
    login_manager.login_message_category = "warning"

    from .routes import (
        ai_models,
        assets,
        auth,
        calendar,
        dashboard,
        departments,
        energy,
        ewaste,
        maintenance,
        reports,
        settings,
        users,
    )

    for bp in (
        auth.bp,
        auth.reset_bp,
        assets.bp,
        assets.device_bp,
        maintenance.bp,
        energy.bp,
        calendar.bp,
        ewaste.bp,
        dashboard.bp,
        reports.bp,
        settings.bp,
        ai_models.bp,
        users.bp,
        departments.bp,
    ):
        app.register_blueprint(bp)

    app.cli.add_command(create_admin_command)
    app.cli.add_command(record_energy_command)
    app.cli.add_command(energy_audit_command)
    app.cli.add_command(backfill_energy_command)
    app.cli.add_command(cleanup_energy_command)
    app.cli.add_command(recompute_energy_command)
    app.cli.add_command(train_models_command)

    @app.context_processor
    def inject_emission_settings():
        from flask_login import current_user

        if current_user.is_authenticated and current_user.is_admin:
            try:
                return {"emission_settings": get_emission_settings()}
            except Exception:
                return {"emission_settings": None}
        return {"emission_settings": None}

    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("errors/403.html"), 403

    @app.errorhandler(413)
    def payload_too_large(_error):
        return "Uploaded file exceeds the 2 MB size limit.", 413

    return app
