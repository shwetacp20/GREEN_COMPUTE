from datetime import date, timedelta

from app.models import Asset, Department, DisposalRecord, Recycler, db
from app.services.ewaste_service import (
    get_storage_limit_days,
    is_storage_overdue,
    suggest_hazard,
)
from tests.conftest import login_as


def test_hazard_suggestion_rules_for_asset_types_and_flags():
    assert suggest_hazard("Laptop")["hazard_category"] == "Battery"
    assert suggest_hazard("UPS")["hazard_category"] == "Battery"
    assert suggest_hazard("Desktop")["hazard_category"] == "Circuit boards"
    assert suggest_hazard("Printer")["hazard_category"] == "Toner/ink"
    assert suggest_hazard("Projector")["hazard_category"] == "Mercury lamp"
    assert suggest_hazard("Keyboard")["hazard_category"] == "Low hazard"

    # Component flags override asset-type defaults
    crt = suggest_hazard("Monitor", crt_display=True)
    assert crt["hazard_category"] == "CRT/leaded glass"
    assert "padded shelving" in crt["handling_note"].lower()

    lamp = suggest_hazard("Monitor", has_lamp=True)
    assert lamp["hazard_category"] == "Mercury lamp"

    swollen_batt = suggest_hazard("Desktop", has_battery=True, damaged_swollen=True)
    assert swollen_batt["hazard_category"] == "Battery"
    assert swollen_batt["priority"] == "Handle immediately"


def test_inspect_form_preselects_suggestion_and_allows_override(app, client):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")

    with app.app_context():
        dept = Department.query.first()
        laptop = Asset(
            asset_name="TEST-LAP-HAZ",
            dept_id=dept.dept_id,
            type="Laptop",
            status="Active",
        )
        db.session.add(laptop)
        db.session.commit()
        aid = laptop.asset_id

    # GET pre-selects Battery for Laptop
    get_resp = client.get(f"/ewaste/inspect?asset_id={aid}")
    assert get_resp.status_code == 200
    assert b'<option value="Battery" selected>' in get_resp.data
    assert b'name="has_battery"' in get_resp.data
    assert b'name="crt_display"' in get_resp.data
    assert b'name="has_lamp"' in get_resp.data
    assert b'name="damaged_swollen"' in get_resp.data

    # Inspector overrides suggestion to Circuit boards
    post_resp = client.post(
        "/ewaste/inspect",
        data={
            "asset_id": str(aid),
            "hazard_category": "Circuit boards",
            "initial_stage": "Inspected",
            "inspection_notes": "Battery already removed; mainboard shorted",
        },
        follow_redirects=True,
    )
    assert post_resp.status_code == 200

    with app.app_context():
        disp = DisposalRecord.query.filter_by(asset_id=aid).first()
        assert disp is not None
        assert disp.hazard_category == "Circuit boards"
        assert disp.priority == "Normal"

    # Colored hazard badge & handling note shown on asset page and e-waste pipeline
    asset_resp = client.get(f"/assets/{aid}")
    assert asset_resp.status_code == 200
    assert b"badge-hazard-pcb" in asset_resp.data
    assert b"Circuit boards" in asset_resp.data
    assert b"anti-static bins" in asset_resp.data

    ewaste_resp = client.get("/ewaste")
    assert ewaste_resp.status_code == 200
    assert b"badge-hazard-pcb" in ewaste_resp.data
    assert b"anti-static bins" in ewaste_resp.data


def test_swollen_battery_sets_handle_immediately_and_sorts_to_top(app, client):
    login_as(client, "admin@greencompute.local", "TestAdminPass1!")

    with app.app_context():
        dept = Department.query.first()
        urgent_asset = Asset(
            asset_name="URGENT-BATT-01",
            dept_id=dept.dept_id,
            type="Laptop",
            status="Active",
        )
        newer_normal = Asset(
            asset_name="NORMAL-KB-02",
            dept_id=dept.dept_id,
            type="Keyboard",
            status="Active",
        )
        db.session.add_all([urgent_asset, newer_normal])
        db.session.commit()
        urgent_id = urgent_asset.asset_id
        normal_id = newer_normal.asset_id

    # Inspect swollen battery first (lower disp_id)
    r1 = client.post(
        "/ewaste/inspect",
        data={
            "asset_id": str(urgent_id),
            "hazard_category": "Battery",
            "has_battery": "on",
            "damaged_swollen": "on",
            "initial_stage": "Inspected",
        },
        follow_redirects=True,
    )
    assert r1.status_code == 200
    assert b"Handle immediately" in r1.data

    # Inspect newer low-hazard item second (higher disp_id)
    r2 = client.post(
        "/ewaste/inspect",
        data={
            "asset_id": str(normal_id),
            "hazard_category": "Low hazard",
            "initial_stage": "Inspected",
        },
        follow_redirects=True,
    )
    assert r2.status_code == 200

    # Pipeline list puts Handle immediately at the very top
    list_resp = client.get("/ewaste")
    assert list_resp.status_code == 200
    html = list_resp.data.decode("utf-8")
    assert html.index("URGENT-BATT-01") < html.index("NORMAL-KB-02")


def test_configurable_shorter_storage_limit_for_hazardous_items(app):
    today = date(2026, 12, 6)
    with app.app_context():
        app.config["EWASTE_HAZARDOUS_STORAGE_LIMIT_DAYS"] = 20
        app.config["EWASTE_LOW_HAZARD_STORAGE_LIMIT_DAYS"] = 90

        assert get_storage_limit_days("Battery") == 20
        assert get_storage_limit_days("Low hazard") == 90

        haz_rec = DisposalRecord(
            status="Stored",
            hazard_category="Battery",
            storage_start=today - timedelta(days=25),
        )
        low_rec = DisposalRecord(
            status="Stored",
            hazard_category="Low hazard",
            storage_start=today - timedelta(days=25),
        )
        assert is_storage_overdue(haz_rec, today=today) is True
        assert is_storage_overdue(low_rec, today=today) is False


def test_recycler_authorization_blocks_unauthorized_hazard_handover(app, client):
    login_as(client, "admin@greencompute.local", "TestAdminPass1!")

    with app.app_context():
        dept = Department.query.first()
        crt_asset = Asset(
            asset_name="CRT-LAB-01",
            dept_id=dept.dept_id,
            type="CRT Monitor",
            status="E-waste",
        )
        db.session.add(crt_asset)
        db.session.flush()
        disp = DisposalRecord(
            asset_id=crt_asset.asset_id,
            classification="Recyclable",
            hazard_category="CRT/leaded glass",
            crt_display=True,
            storage_location="Bay C",
            storage_start=date.today(),
            status="Stored",
        )
        db.session.add(disp)
        # GreenEarth is verified in seed, but only authorized for Circuit boards, Toner/ink, Low hazard
        limited_rec = Recycler.query.filter_by(name="GreenEarth E-Waste Solutions").first()
        full_rec = Recycler.query.filter_by(name="EcoCycle India Pvt Ltd").first()
        db.session.commit()
        disp_id = disp.disp_id
        limited_id = limited_rec.recycler_id
        full_id = full_rec.recycler_id

    # Handover to verified recycler NOT authorized for CRT/leaded glass is blocked
    blocked_resp = client.post(
        f"/ewaste/{disp_id}/handover",
        data={"recycler_id": str(limited_id), "method": "CRT Recycling"},
        follow_redirects=True,
    )
    assert blocked_resp.status_code == 200
    assert b"is not authorized to handle" in blocked_resp.data

    with app.app_context():
        disp = db.session.get(DisposalRecord, disp_id)
        assert disp.status == "Stored"
        assert disp.recycler_id is None

    # Handover to verified recycler authorized for CRT/leaded glass succeeds
    ok_resp = client.post(
        f"/ewaste/{disp_id}/handover",
        data={"recycler_id": str(full_id), "method": "Certified CRT Recovery"},
        follow_redirects=True,
    )
    assert ok_resp.status_code == 200
    assert b"Handed over to verified recycler" in ok_resp.data
