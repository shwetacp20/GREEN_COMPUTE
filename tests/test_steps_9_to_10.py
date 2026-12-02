from datetime import date, timedelta

import pytest
from sqlalchemy import func

from app import create_app
from app.models import Asset, EnergyRecord, db
from app.services.energy_calc import (
    EMISSION_FACTOR,
    carbon_from_kwh,
    daily_energy,
    generate_daily_records,
)
from app.services.greengrade import grade, green_score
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


# --- Step 9 unit tests ---


def test_daily_energy_and_carbon_formula():
    asset_exact = Asset(rated_watts=250.0, daily_hours=8.0)
    kwh, co2 = daily_energy(asset_exact)
    assert kwh == 2.0
    assert co2 == round(2.0 * EMISSION_FACTOR, 3)

    asset_fractional = Asset(rated_watts=180.0, daily_hours=6.0)
    kwh2, co2_2 = daily_energy(asset_fractional)
    assert kwh2 == 1.08
    assert co2_2 == 0.767
    assert carbon_from_kwh(1.08) == 0.767


# --- Step 10 unit tests (3 hand-computed Green-Grade cases + boundaries) ---


def test_green_score_hand_computed_case_1_grade_a():
    # Energy: ratio=0.8 <= 1 -> 40.0
    # Lifespan: 1460/365 = 4.0 yrs, expected=5 -> 30 * 4/5 = 24.0
    # Maint: 2 / max(4.0, 0.5) = 0.5/yr -> 20 - 5*0.5 = 17.5
    # Circularity: Active -> 10.0
    # Total: 40.0 + 24.0 + 17.5 + 10.0 = 91.5 -> Grade A
    ref = date(2026, 12, 1)
    asset = Asset(
        purchase_date=ref - timedelta(days=1460),
        expected_life_years=5,
        status="Active",
    )
    score = green_score(asset, avg_daily_kwh=0.8, dept_avg_kwh=1.0, maint_count=2, today=ref)
    assert score == 91.5
    assert grade(score) == "A"


def test_green_score_hand_computed_case_2_grade_c():
    # Energy: ratio=1.5 -> 40 * (2 - 1.5) = 20.0
    # Lifespan: 730/365 = 2.0 yrs, expected=4 -> 30 * 2/4 = 15.0
    # Maint: 3 / 2.0 = 1.5/yr -> 20 - 5*1.5 = 12.5
    # Circularity: Repair -> 10.0
    # Total: 20.0 + 15.0 + 12.5 + 10.0 = 57.5 -> Grade C
    ref = date(2026, 12, 1)
    asset = Asset(
        purchase_date=ref - timedelta(days=730),
        expected_life_years=4,
        status="Repair",
    )
    score = green_score(asset, avg_daily_kwh=1.5, dept_avg_kwh=1.0, maint_count=3, today=ref)
    assert score == 57.5
    assert grade(score) == "C"


def test_green_score_hand_computed_case_3_grade_e():
    # Energy: ratio=2.5 -> clamped to 0.0
    # Lifespan: 365/365 = 1.0 yr, expected=5 -> 30 * 1/5 = 6.0
    # Maint: 5 / 1.0 = 5.0/yr -> max(0, 20 - 25) = 0.0
    # Circularity: E-waste -> 5.0
    # Total: 0.0 + 6.0 + 0.0 + 5.0 = 11.0 -> Grade E
    ref = date(2026, 12, 1)
    asset = Asset(
        purchase_date=ref - timedelta(days=365),
        expected_life_years=5,
        status="E-waste",
    )
    score = green_score(asset, avg_daily_kwh=2.5, dept_avg_kwh=1.0, maint_count=5, today=ref)
    assert score == 11.0
    assert grade(score) == "E"


def test_grade_letter_boundaries():
    assert grade(80) == "A"
    assert grade(65) == "B"
    assert grade(50) == "C"
    assert grade(35) == "D"
    assert grade(34.9) == "E"


# --- Functional / integration tests ---


def test_seed_creates_90_days_of_energy_records_idempotently(app):
    with app.app_context():
        distinct_days = db.session.query(func.count(func.distinct(EnergyRecord.date))).scalar()
        total_before = EnergyRecord.query.count()
        assert distinct_days == 90
        assert total_before >= 90 * 10

        seed_data()
        assert EnergyRecord.query.count() == total_before


def test_generate_daily_records_is_idempotent_and_manual_entry_updates(app, client):
    login_as(client, "staff@greencompute.local", "staff123")

    with app.app_context():
        # Future date has no seeded records yet
        target = date.today() + timedelta(days=1)
        created_first = generate_daily_records(target)
        assert created_first == 12  # 10 Active + 2 Repair in seed data
        assert generate_daily_records(target) == 0

        asset = Asset.query.filter_by(asset_name="CS-WS-01").first()
        asset_id = asset.asset_id

    # Generate today via route (already seeded for today, should not duplicate)
    resp = client.post("/energy/generate-daily", follow_redirects=True)
    assert resp.status_code == 200

    # Manual meter reading overwrites today's record for CS-WS-01
    today_iso = date.today().isoformat()
    resp = client.post(
        "/energy/manual",
        data={
            "asset_id": str(asset_id),
            "date": today_iso,
            "power_consumption": "4.000",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200

    with app.app_context():
        rec = EnergyRecord.query.filter_by(asset_id=asset_id, date=date.today()).first()
        assert rec is not None
        assert rec.power_consumption == 4.0
        assert rec.carbon_emission == round(4.0 * EMISSION_FACTOR, 3)

    # Energy page, asset list, and asset detail render Green-Grade cleanly
    assert client.get("/energy").status_code == 200
    assert client.get("/assets").status_code == 200
    detail_resp = client.get(f"/assets/{asset_id}")
    assert detail_resp.status_code == 200
    assert b"Green-Grade" in detail_resp.data
