from datetime import date, timedelta

import pytest

from app import create_app
from app.models import Asset, Department, Maintenance, User, db
from seed import seed_data


class TestConfig:
    TESTING = True
    SECRET_KEY = "test-secret"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_TRACK_MODIFICATIONS = False


@pytest.fixture()
def app():
    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        seed_data()
        yield app
        db.session.remove()
        db.drop_all()


@pytest.fixture()
def client(app):
    return app.test_client()


def login_as(client, email, password):
    return client.post(
        "/auth/login",
        data={"email": email, "password": password},
        follow_redirects=True,
    )


def test_unauthenticated_assets_redirects_to_login(client):
    resp = client.get("/assets", follow_redirects=False)
    assert resp.status_code == 302
    assert "/auth/login" in resp.headers["Location"]


def test_seed_creates_3_departments_and_15_assets(app):
    with app.app_context():
        assert Department.query.count() == 3
        assert Asset.query.count() == 15
        assert User.query.filter_by(role="Admin").count() == 1
        assert User.query.filter_by(role="LabStaff").count() == 1
        # Verify idempotency
        seed_data()
        assert Department.query.count() == 3
        assert Asset.query.count() == 15


def test_role_guard_only_admin_can_delete_asset(app, client):
    with app.app_context():
        asset = Asset.query.first()
        asset_id = asset.asset_id

    # LabStaff cannot delete
    login_as(client, "staff@greencompute.local", "staff123")
    resp = client.post(f"/assets/{asset_id}/delete")
    assert resp.status_code == 403

    with app.app_context():
        assert db.session.get(Asset, asset_id) is not None

    # Admin can delete
    client.get("/auth/logout")
    login_as(client, "admin@greencompute.local", "admin123")
    resp = client.post(f"/assets/{asset_id}/delete", follow_redirects=True)
    assert resp.status_code == 200

    with app.app_context():
        assert db.session.get(Asset, asset_id) is None


def test_asset_crud_filters_and_lifecycle_detail(app, client):
    login_as(client, "staff@greencompute.local", "staff123")

    with app.app_context():
        dept = Department.query.filter_by(dept_name="Computer Science Lab").first()
        dept_id = dept.dept_id

    # Create
    resp = client.post(
        "/assets/new",
        data={
            "asset_name": "CS-TEST-PC",
            "dept_id": str(dept_id),
            "type": "PC",
            "status": "Active",
            "purchase_date": date.today().isoformat(),
            "expected_life_years": "5",
            "rated_watts": "150",
            "daily_hours": "6",
            "specifications": "Ryzen 5, 16GB RAM",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"CS-TEST-PC" in resp.data
    assert b"Lifecycle Timeline" in resp.data

    with app.app_context():
        created = Asset.query.filter_by(asset_name="CS-TEST-PC").first()
        assert created is not None
        created_id = created.asset_id

    # Filter by search + department + type + status
    resp = client.get(
        f"/assets?q=CS-TEST&dept_id={dept_id}&type=PC&status=Active"
    )
    assert resp.status_code == 200
    assert b"CS-TEST-PC" in resp.data

    # Edit
    resp = client.post(
        f"/assets/{created_id}/edit",
        data={
            "asset_name": "CS-TEST-PC-UPDATED",
            "dept_id": str(dept_id),
            "type": "Workstation",
            "status": "Active",
            "purchase_date": date.today().isoformat(),
            "expected_life_years": "6",
            "rated_watts": "220",
            "daily_hours": "8",
            "specifications": "Updated specs",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"CS-TEST-PC-UPDATED" in resp.data


def test_maintenance_open_sets_repair_and_complete_restores_active(app, client):
    login_as(client, "staff@greencompute.local", "staff123")

    with app.app_context():
        asset = Asset.query.filter_by(asset_name="CS-WS-01").first()
        assert asset.status == "Active"
        asset_id = asset.asset_id

    # Log open maintenance -> asset becomes Repair
    resp = client.post(
        "/maintenance/new",
        data={
            "asset_id": str(asset_id),
            "maint_date": date.today().isoformat(),
            "next_maint_date": (date.today() + timedelta(days=15)).isoformat(),
            "status": "Open",
            "issue": "PSU fan rattling",
            "action_taken": "Disassembling power supply",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200

    with app.app_context():
        asset = db.session.get(Asset, asset_id)
        assert asset.status == "Repair"
        maint = Maintenance.query.filter_by(asset_id=asset_id, status="Open").first()
        assert maint is not None
        maint_id = maint.maint_id

    # Complete maintenance -> asset returns to Active
    resp = client.post(
        f"/maintenance/{maint_id}/complete",
        data={"action_taken": "Replaced PSU"},
        follow_redirects=True,
    )
    assert resp.status_code == 200

    with app.app_context():
        asset = db.session.get(Asset, asset_id)
        assert asset.status == "Active"


def test_dashboard_shows_overdue_and_upcoming_maintenance(client):
    login_as(client, "staff@greencompute.local", "staff123")
    resp = client.get("/dashboard")
    assert resp.status_code == 200
    assert b"Overdue Maintenance" in resp.data
    assert b"Upcoming Maintenance" in resp.data
    assert b"CS-SRV-05" in resp.data
    assert b"NET-SW-02" in resp.data
