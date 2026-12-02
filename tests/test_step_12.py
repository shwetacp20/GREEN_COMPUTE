from datetime import date, timedelta

import pytest

from app import create_app
from app.models import Asset, Department, DisposalRecord, Maintenance, Recycler, db
from app.services.predictor import predict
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


def test_rule_based_predictor_placeholder():
    today = date(2026, 12, 1)
    healthy = Asset(status="Active", purchase_date=today - timedelta(days=90))
    assert predict(healthy, last_service=today - timedelta(days=30), past_issues=0, today=today) == "Healthy"

    overdue_service = Asset(status="Active", purchase_date=today - timedelta(days=400))
    assert predict(overdue_service, last_service=today - timedelta(days=200), past_issues=1, today=today) == "Service Soon"

    repair_asset = Asset(status="Repair", purchase_date=today - timedelta(days=100))
    assert predict(repair_asset, last_service=today - timedelta(days=10), past_issues=1, today=today) == "Service Soon"

    ewaste_asset = Asset(status="E-waste", purchase_date=today - timedelta(days=400))
    assert predict(ewaste_asset, last_service=today - timedelta(days=10), past_issues=1, today=today) == "Replace"


def test_asset_detail_shows_health_prediction_badge(app, client):
    login_as(client, "staff@greencompute.local", "staff123")
    with app.app_context():
        asset = Asset.query.filter_by(asset_name="CS-WS-01").first()
        aid = asset.asset_id

    resp = client.get(f"/assets/{aid}")
    assert resp.status_code == 200
    assert b"Health:" in resp.data


def test_role_guards_for_ewaste_inspection_disposal_and_recyclers(app, client):
    with app.app_context():
        asset = Asset.query.filter_by(asset_name="CS-PC-03").first()
        aid = asset.asset_id
        stored_disp = DisposalRecord.query.filter_by(status="Stored").first()
        disp_id = stored_disp.disp_id

    login_as(client, "staff@greencompute.local", "staff123")
    assert client.get("/ewaste/inspect").status_code == 403
    assert client.post("/ewaste/inspect", data={"asset_id": str(aid)}).status_code == 403
    assert client.post(f"/ewaste/{disp_id}/dispose").status_code == 403
    assert (
        client.post(
            "/ewaste/recyclers",
            data={"name": "Unauthorized Co", "auth_number": "X-1"},
        ).status_code
        == 403
    )


def test_full_ewaste_lifecycle_from_active_to_disposed_and_pdf_certificate(app, client):
    login_as(client, "admin@greencompute.local", "admin123")

    with app.app_context():
        asset = Asset.query.filter_by(asset_name="CS-PC-03").first()
        aid = asset.asset_id
        verified_rec = Recycler.query.filter_by(verified=True).first()
        unverified_rec = Recycler.query.filter_by(verified=False).first()
        ver_id = verified_rec.recycler_id
        unver_id = unverified_rec.recycler_id

    # 1. Admin inspects asset (Identified -> Inspected) with Battery hazard
    resp = client.post(
        "/ewaste/inspect",
        data={
            "asset_id": str(aid),
            "hazard_category": "Battery",
            "initial_stage": "Inspected",
            "inspection_notes": "CMOS & UPS battery pack swelling",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Hazardous E-waste Warning (Battery)" in resp.data

    with app.app_context():
        asset = db.session.get(Asset, aid)
        assert asset.status == "E-waste"
        disp = asset.disposal
        assert disp is not None
        assert disp.status == "Inspected"
        disp_id = disp.disp_id

    # 2. Classify as Recyclable
    resp = client.post(
        f"/ewaste/{disp_id}/classify",
        data={"classification": "Recyclable", "hazard_category": "Battery"},
        follow_redirects=True,
    )
    assert resp.status_code == 200

    # 3. Move to storage
    resp = client.post(
        f"/ewaste/{disp_id}/store",
        data={
            "storage_location": "Fireproof Cabinet B",
            "storage_start": (date.today() - timedelta(days=5)).isoformat(),
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200

    # Unverified recycler is blocked from handover
    resp = client.post(
        f"/ewaste/{disp_id}/handover",
        data={"recycler_id": str(unver_id), "method": "Scrap"},
        follow_redirects=True,
    )
    assert b"Only verified recyclers can be selected for handover" in resp.data

    # 4. Hand over to verified recycler
    resp = client.post(
        f"/ewaste/{disp_id}/handover",
        data={"recycler_id": str(ver_id), "method": "Certified Battery Recovery"},
        follow_redirects=True,
    )
    assert resp.status_code == 200

    # 5. Admin confirms final disposal
    resp = client.post(
        f"/ewaste/{disp_id}/dispose",
        data={
            "disposal_date": date.today().isoformat(),
            "method": "Certified Battery Recovery",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200

    with app.app_context():
        asset = db.session.get(Asset, aid)
        assert asset.status == "Disposed"
        disp = db.session.get(DisposalRecord, disp_id)
        assert disp.status == "Disposed"
        states = [log.to_state for log in disp.logs]
        assert states == [
            "Identified",
            "Inspected",
            "Classified",
            "Stored",
            "Handed to recycler",
            "Disposed",
        ]

    # 6. Download PDF disposal certificate
    pdf_resp = client.get(f"/ewaste/{disp_id}/certificate.pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.mimetype == "application/pdf"
    assert pdf_resp.data.startswith(b"%PDF")


def test_storage_alert_over_90_days_shown_on_ewaste_and_dashboard(client):
    login_as(client, "staff@greencompute.local", "staff123")
    ewaste_resp = client.get("/ewaste")
    assert ewaste_resp.status_code == 200
    assert b"Storage Duration Alert" in ewaste_resp.data
    assert b"NET-PC-03" in ewaste_resp.data

    dash_resp = client.get("/dashboard")
    assert dash_resp.status_code == 200
    assert b"E-waste &gt;90d Storage" in dash_resp.data


def test_reuse_path_reallocates_department_and_restores_active(app, client):
    login_as(client, "admin@greencompute.local", "admin123")

    with app.app_context():
        asset = Asset.query.filter_by(asset_name="CS-MON-04").first()
        target_dept = Department.query.filter_by(dept_name="Networking & IoT Lab").first()
        aid = asset.asset_id
        target_dept_id = target_dept.dept_id

    client.post(
        "/ewaste/inspect",
        data={"asset_id": str(aid), "hazard_category": "None", "initial_stage": "Inspected"},
    )
    with app.app_context():
        disp_id = db.session.get(Asset, aid).disposal.disp_id

    client.post(
        f"/ewaste/{disp_id}/classify",
        data={"classification": "Reusable", "hazard_category": "None"},
    )
    resp = client.post(
        f"/ewaste/{disp_id}/reallocate",
        data={"dept_id": str(target_dept_id)},
        follow_redirects=True,
    )
    assert resp.status_code == 200

    with app.app_context():
        reused = db.session.get(Asset, aid)
        assert reused.status == "Active"
        assert reused.dept_id == target_dept_id
        assert reused.disposal.status == "Reallocated"


def test_repairable_path_creates_maintenance_and_sets_repair(app, client):
    login_as(client, "admin@greencompute.local", "admin123")

    with app.app_context():
        asset = Asset.query.filter_by(asset_name="ELX-PC-01").first()
        aid = asset.asset_id

    client.post(
        "/ewaste/inspect",
        data={"asset_id": str(aid), "hazard_category": "Circuit Board", "initial_stage": "Inspected"},
    )
    with app.app_context():
        disp_id = db.session.get(Asset, aid).disposal.disp_id

    client.post(
        f"/ewaste/{disp_id}/classify",
        data={"classification": "Repairable", "hazard_category": "Circuit Board"},
    )
    resp = client.post(
        f"/ewaste/{disp_id}/send-to-maintenance",
        data={"issue": "Replace faulty RAM stick"},
        follow_redirects=True,
    )
    assert resp.status_code == 200

    with app.app_context():
        repaired = db.session.get(Asset, aid)
        assert repaired.status == "Repair"
        open_m = Maintenance.query.filter_by(asset_id=aid, status="Open").first()
        assert open_m is not None
        assert "Replace faulty RAM stick" in open_m.issue
