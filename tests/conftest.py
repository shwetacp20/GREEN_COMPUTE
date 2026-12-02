import pytest

from app import create_app
from app.models import User, db
from seed import seed_data


class TestConfig:
    TESTING = True
    SECRET_KEY = "test-secret"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_TRACK_MODIFICATIONS = False


def create_user(name, email, password, role="lab_assistant", active=True):
    """Create and persist a test user with hashed password."""
    user = User(name=name, email=email, role=role, active=active)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return user


@pytest.fixture()
def app():
    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        seed_data()
        create_user("Test Admin", "admin@greencompute.local", "TestAdminPass1!", role="admin")
        create_user(
            "Test Assistant",
            "assistant@greencompute.local",
            "TestAssistPass1!",
            role="lab_assistant",
        )
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def login_as(client, email, password, role=None, follow_redirects=True):
    selected_role = role or ("admin" if "admin" in email else "lab_assistant")
    return client.post(
        "/auth/login",
        data={"email": email, "password": password, "role": selected_role},
        follow_redirects=follow_redirects,
    )
