import csv
import io
from datetime import date, timedelta

import pytest

from app import create_app
from app.models import Asset, db
from app.services.predictor import _load_model, predict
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


def test_predictor_falls_back_safely_when_model_missing(tmp_path):
    missing_path = tmp_path / "does_not_exist.joblib"
    assert _load_model(missing_path) is None

    corrupt_path = tmp_path / "corrupt.joblib"
    corrupt_path.write_text("not-a-joblib-file")
    assert _load_model(corrupt_path) is None

    today = date(2026, 12, 2)
    asset = Asset(status="Active", purchase_date=today - timedelta(days=300), daily_hours=6.0)
    assert predict(asset, last_service=today - timedelta(days=200), past_issues=1, today=today) == "Service Soon"
    assert predict(asset, last_service=today - timedelta(days=20), past_issues=1, today=today) == "Healthy"


def test_dashboard_renders_summary_cards_and_all_four_charts(client):
    login_as(client, "staff@greencompute.local", "staff123")
    resp = client.get("/dashboard")
    assert resp.status_code == 200

    for snippet in (
        b"Total Assets",
        b"Overdue Maintenance",
        b"This Month",
        b"Items in Storage",
        b'id="energyChart"',
        b'id="greenGradeChart"',
        b'id="maintenanceChart"',
        b'id="ewasteChart"',
    ):
        assert snippet in resp.data


def test_dashboard_json_endpoints_require_login_and_return_expected_schemas(client):
    for endpoint in (
        "/api/energy-trend",
        "/api/green-grade-distribution",
        "/api/maintenance-status",
        "/api/ewaste-pipeline",
    ):
        unauth = client.get(endpoint, follow_redirects=False)
        assert unauth.status_code == 302

    login_as(client, "staff@greencompute.local", "staff123")

    energy = client.get("/api/energy-trend").get_json()
    assert len(energy["dates"]) == 90
    assert len(energy["kwh"]) == 90
    assert len(energy["co2"]) == 90

    gg = client.get("/api/green-grade-distribution").get_json()
    assert len(gg["departments"]) == 3
    assert set(gg["grades"].keys()) == {"A", "B", "C", "D", "E"}
    total_graded = sum(sum(vals) for vals in gg["grades"].values())
    assert total_graded == 15

    maint = client.get("/api/maintenance-status").get_json()
    assert maint["labels"] == ["Healthy", "Service Soon", "Replace"]
    assert sum(maint["counts"]) == 15

    ewaste = client.get("/api/ewaste-pipeline").get_json()
    assert "Stored" in ewaste["states"]
    assert "Disposed" in ewaste["states"]
    assert sum(ewaste["counts"]) == 3


def test_csv_exports_for_assets_energy_and_disposal(client):
    login_as(client, "staff@greencompute.local", "staff123")

    assets_resp = client.get("/reports/export/assets.csv")
    assert assets_resp.status_code == 200
    assert "text/csv" in assets_resp.content_type
    assets_rows = list(csv.reader(io.StringIO(assets_resp.get_data(as_text=True))))
    assert assets_rows[0][0] == "asset_id"
    assert "green_grade" in assets_rows[0]
    assert len(assets_rows) == 16  # header + 15 assets

    energy_resp = client.get("/reports/export/energy.csv")
    assert energy_resp.status_code == 200
    assert "text/csv" in energy_resp.content_type
    energy_rows = list(csv.reader(io.StringIO(energy_resp.get_data(as_text=True))))
    assert energy_rows[0][0] == "energy_id"
    assert len(energy_rows) > 900

    disposal_resp = client.get("/reports/export/disposal.csv")
    assert disposal_resp.status_code == 200
    assert "text/csv" in disposal_resp.content_type
    disposal_rows = list(csv.reader(io.StringIO(disposal_resp.get_data(as_text=True))))
    assert disposal_rows[0][0] == "disp_id"
    assert len(disposal_rows) == 4  # header + 3 seeded disposal records


def test_reports_hub_and_printable_monthly_sustainability_report(client):
    login_as(client, "staff@greencompute.local", "staff123")

    hub_resp = client.get("/reports")
    assert hub_resp.status_code == 200
    assert b"Download Assets CSV" in hub_resp.data

    current_month = date.today().strftime("%Y-%m")
    report_resp = client.get(f"/reports/monthly?month={current_month}")
    assert report_resp.status_code == 200
    assert b"Monthly Sustainability Report" in report_resp.data
    assert b"Department Sustainability" in report_resp.data
    assert b"Computer Science Lab" in report_resp.data
    assert b"window.print()" in report_resp.data
