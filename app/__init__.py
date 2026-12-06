from flask import Flask, render_template
from flask_login import LoginManager
from flask_migrate import Migrate

from config import Config
from .cli import create_admin_command
from .models import User, db

migrate = Migrate()
login_manager = LoginManager()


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

    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    login_manager.login_message = "Please sign in to access this page."
    login_manager.login_message_category = "warning"

    from .routes import (
        assets,
        auth,
        dashboard,
        departments,
        energy,
        ewaste,
        maintenance,
        reports,
        users,
    )

    for bp in (
        auth.bp,
        assets.bp,
        assets.device_bp,
        maintenance.bp,
        energy.bp,
        ewaste.bp,
        dashboard.bp,
        reports.bp,
        users.bp,
        departments.bp,
    ):
        app.register_blueprint(bp)

    app.cli.add_command(create_admin_command)

    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("errors/403.html"), 403

    @app.errorhandler(413)
    def payload_too_large(_error):
        return "Uploaded file exceeds the 2 MB size limit.", 413

    return app
