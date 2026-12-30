from datetime import date, timedelta

from app.models import Asset, Department, EnergyRecord, LabClosure, db
from app.services.energy_calc import generate_daily_records, upsert_manual_reading
from app.services.energy_service import (
    expected_kwh,
    get_carbon_reduction_plan,
    get_dashboard_energy_series,
    get_energy_forecast,
    get_energy_series,
    recompute_existing_closures_energy,
)
from app.services.greengrade import get_asset_green_metrics
from tests.conftest import login_as


def test_expected_kwh_closure_dept_all_labs_and_always_on(app):
    # Fixed weekdays in Dec 2026
    monday = date(2026, 12, 28)
    tuesday = date(2026, 12, 29)

    with app.app_context():
        depts = Department.query.order_by(Department.dept_id.asc()).all()
        dept_a = depts[0]
        dept_b = depts[1] if len(depts) > 1 else Department(dept_name="Physics Lab")
        if dept_b.dept_id is None:
            db.session.add(dept_b)
            db.session.flush()

        pc_a = Asset(
            asset_name="CAL-PC-A",
            dept_id=dept_a.dept_id,
            type="PC",
            rated_watts=200.0,
            daily_hours=5.0,  # base = 1.0 kWh
            status="Active",
        )
        pc_b = Asset(
            asset_name="CAL-PC-B",
            dept_id=dept_b.dept_id,
            type="PC",
            rated_watts=200.0,
            daily_hours=5.0,  # base = 1.0 kWh
            status="Active",
        )
        server = Asset(
            asset_name="CAL-SRV-24H",
            dept_id=dept_a.dept_id,
            type="Server",
            rated_watts=100.0,
            daily_hours=24.0,  # base = 2.4 kWh, always-on
            status="Active",
        )
        db.session.add_all([pc_a, pc_b, server])
        db.session.flush()

        # Department-specific closure on Monday for dept_a -> pc_a is 0.0, pc_b is normal, server unaffected
        c_dept = LabClosure(
            department_id=dept_a.dept_id,
            start_date=monday,
            end_date=monday,
            reason="Exam",
        )
        # All-labs closure on Tuesday -> both pc_a and pc_b are 0.0, server unaffected
        c_all = LabClosure(
            department_id=None,
            start_date=tuesday,
            end_date=tuesday,
            reason="Maintenance",
        )
        db.session.add_all([c_dept, c_all])
        db.session.commit()

        assert expected_kwh(pc_a, monday) == 0.0
        assert 0.95 <= expected_kwh(pc_b, monday) <= 1.05

        assert expected_kwh(pc_a, tuesday) == 0.0
        assert expected_kwh(pc_b, tuesday) == 0.0

        srv_mon = expected_kwh(server, monday)
        srv_tue = expected_kwh(server, tuesday)
        assert 2.28 <= srv_mon <= 2.52
        assert 2.28 <= srv_tue <= 2.52


def test_real_telemetry_wins_and_closure_recompute_preserves_metered_rows(app, client):
    login_as(client, "admin@greencompute.local", "TestAdminPass1!")
    today = date.today()
    # Pick a weekday inside the last 7 days
    target_day = today - timedelta(days=2)
    while target_day.weekday() >= 5:
        target_day -= timedelta(days=1)

    with app.app_context():
        dept = Department.query.first()
        pc_est = Asset(
            asset_name="RECOMP-EST-PC",
            dept_id=dept.dept_id,
            type="PC",
            rated_watts=200.0,
            daily_hours=5.0,
            status="Active",
        )
        pc_metered = Asset(
            asset_name="RECOMP-MET-PC",
            dept_id=dept.dept_id,
            type="PC",
            rated_watts=200.0,
            daily_hours=5.0,
            status="Active",
        )
        db.session.add_all([pc_est, pc_metered])
        db.session.commit()
        est_id = pc_est.asset_id
        met_id = pc_metered.asset_id

        # One day has both an estimated row (for pc_est) and telemetry/metered row (for pc_metered)
        db.session.add(
            EnergyRecord(
                asset_id=est_id,
                date=target_day,
                power_consumption=1.0,
                carbon_emission=0.71,
                source="estimated",
                emission_factor_used=0.71,
                backfilled=False,
            )
        )
        upsert_manual_reading(pc_metered, target_day, 1.85)
        db.session.commit()

        # Telemetry in generate_daily_records uses real reading rather than estimate
        tele_day = target_day - timedelta(days=1)
        generate_daily_records(target_date=tele_day, telemetry={met_id: 2.22})
        tele_rec = EnergyRecord.query.filter_by(asset_id=met_id, date=tele_day).first()
        assert tele_rec.power_consumption == 2.22
        assert tele_rec.source == "metered"
        dept_id = dept.dept_id

    # Admin adds an Exam closure covering target_day -> auto-recomputes estimated rows ONLY
    resp = client.post(
        "/calendar",
        data={
            "department_id": str(dept_id),
            "start_date": target_day.isoformat(),
            "end_date": target_day.isoformat(),
            "reason": "Exam",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Exam" in resp.data

    with app.app_context():
        est_rec = EnergyRecord.query.filter_by(asset_id=est_id, date=target_day).first()
        met_rec = EnergyRecord.query.filter_by(asset_id=met_id, date=target_day).first()
        assert est_rec.power_consumption == 0.0
        assert est_rec.source == "estimated"
        assert met_rec.power_consumption == 1.85
        assert met_rec.source == "metered"

        # Asset chart & dashboard chart expose Lab closed band and legend entry
        pc_est_obj = db.session.get(Asset, est_id)
        a_series = get_energy_series(pc_est_obj, days=30, today=today)
        assert a_series["has_closures"] is True
        assert any(b["label"] == "Lab closed (Exam)" for b in a_series["closure_bands"])
        assert any(i["label"] == "Lab closed" for i in a_series["legend_items"])

        d_series = get_dashboard_energy_series(range_key="30d", today=today)
        assert d_series["has_closures"] is True
        assert any(b["label"] == "Lab closed (Exam)" for b in d_series["closure_bands"])

    # Also test flask recompute-energy CLI preserves metered rows
    runner = app.test_cli_runner()
    with app.app_context():
        rec = EnergyRecord.query.filter_by(asset_id=est_id, date=target_day).first()
        rec.power_consumption = 9.99  # stale estimate to verify recompute fixes it back to 0.0
        db.session.commit()

    cli_res = runner.invoke(
        args=[
            "recompute-energy",
            "--from",
            target_day.isoformat(),
            "--to",
            target_day.isoformat(),
        ],
        input="y\n",
    )
    assert cli_res.exit_code == 0
    assert "Recomputed" in cli_res.output
    with app.app_context():
        assert EnergyRecord.query.filter_by(asset_id=est_id, date=target_day).first().power_consumption == 0.0
        assert EnergyRecord.query.filter_by(asset_id=met_id, date=target_day).first().power_consumption == 1.85

        # recompute_existing_closures_energy() updates stale estimated rows and leaves metered alone
        rec = EnergyRecord.query.filter_by(asset_id=est_id, date=target_day).first()
        rec.power_consumption = 0.42
        db.session.commit()
        changed = recompute_existing_closures_energy()
        assert changed >= 1
        assert EnergyRecord.query.filter_by(asset_id=est_id, date=target_day).first().power_consumption == 0.0
        assert EnergyRecord.query.filter_by(asset_id=met_id, date=target_day).first().power_consumption == 1.85


def test_working_day_averages_forecast_and_idle_pc_waste_on_closure(app):
    # Fixed Mon, Tue, Wed in Dec 2026
    mon = date(2026, 12, 7)
    tue = date(2026, 12, 8)
    wed = date(2026, 12, 9)

    with app.app_context():
        dept = Department.query.first()
        pc = Asset(
            asset_name="FAIR-AVG-PC",
            dept_id=dept.dept_id,
            type="PC",
            rated_watts=200.0,
            daily_hours=5.0,
            status="Active",
        )
        db.session.add(pc)
        db.session.flush()

        # Working days: Mon (1.0 kWh), Tue (1.2 kWh). Closed day: Wed (0.0 kWh, 'off').
        # Also test idle PC telemetry waste on a closed day.
        db.session.add_all(
            [
                EnergyRecord(
                    asset_id=pc.asset_id,
                    date=mon,
                    power_consumption=1.0,
                    carbon_emission=0.71,
                    source="estimated",
                ),
                EnergyRecord(
                    asset_id=pc.asset_id,
                    date=tue,
                    power_consumption=1.2,
                    carbon_emission=0.852,
                    source="estimated",
                ),
                EnergyRecord(
                    asset_id=pc.asset_id,
                    date=wed,
                    power_consumption=0.25,
                    carbon_emission=0.178,
                    source="metered",  # Telemetry shows PC was on & idle during closure!
                ),
                LabClosure(
                    department_id=dept.dept_id,
                    start_date=wed,
                    end_date=wed,
                    reason="Vacation",
                ),
            ]
        )
        db.session.commit()

        # Clear older seeded records for this dept if checking asset avg directly
        metrics = get_asset_green_metrics(pc, today=wed)
        # Working-day avg of Mon(1.0) & Tue(1.2) is 1.1, NOT (1.0+1.2+0.25)/3 = 0.817
        assert metrics["avg_daily_kwh"] == 1.1

        # 7-day forecast starting Tuesday includes Wednesday's closure day
        forecast = get_energy_forecast(days=7, today=tue)
        assert forecast["closed_days_count"] >= 1
        assert forecast["days"][0]["date"] == wed.isoformat()
        assert forecast["days"][0]["closed"] is True
        assert "Vacation" in forecast["days"][0]["closure_reasons"]

        # Carbon plan counts idle PC with metered telemetry on closure day as wasted energy
        plan = get_carbon_reduction_plan(days=30, today=wed)
        assert plan["closure_waste_kwh"] >= 0.25
        assert any(item["asset"].asset_id == pc.asset_id for item in plan["wasted_items"])


def test_lab_calendar_permissions_validation_and_overlap_warning(app, client):
    # 1. Lab Assistant can view /calendar (200), but gets 403 on add/edit/delete
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")
    assert client.get("/calendar").status_code == 200
    assert (
        client.post(
            "/calendar",
            data={
                "start_date": "2026-12-20",
                "end_date": "2026-12-21",
                "reason": "Exam",
            },
        ).status_code
        == 403
    )

    with app.app_context():
        c = LabClosure(
            start_date=date(2026, 12, 20),
            end_date=date(2026, 12, 22),
            reason="Holiday",
        )
        db.session.add(c)
        db.session.commit()
        cid = c.id

    assert client.post(f"/calendar/{cid}/edit", data={}).status_code == 403
    assert client.post(f"/calendar/{cid}/delete").status_code == 403

    # 2. Admin page hides usage_level/idle_fraction, shows new wording & columns, and ignores extra fields
    client.get("/auth/logout")
    login_as(client, "admin@greencompute.local", "TestAdminPass1!")

    page = client.get("/calendar")
    assert page.status_code == 200
    assert b"Energy for PCs and monitors is estimated as 0 kWh on closed days." in page.data
    assert b"usage_level" not in page.data
    assert b"idle_fraction" not in page.data
    assert b"<th>Days</th>" in page.data

    bad_dates = client.post(
        "/calendar",
        data={
            "department_id": "",
            "start_date": "2026-12-25",
            "end_date": "2026-12-20",
            "reason": "Vacation",
        },
        follow_redirects=True,
    )
    assert bad_dates.status_code == 200
    assert b"End date cannot be before start date" in bad_dates.data

    overlap_resp = client.post(
        "/calendar",
        data={
            "department_id": "",
            "start_date": "2026-12-21",
            "end_date": "2026-12-23",
            "reason": "Exam",
            "usage_level": "idle",
            "idle_fraction": "0.5",
        },
        follow_redirects=True,
    )
    assert overlap_resp.status_code == 200
    assert b"overlaps with" in overlap_resp.data
    with app.app_context():
        saved = LabClosure.query.filter_by(reason="Exam").first()
        assert saved is not None
        assert not hasattr(saved, "usage_level")
        assert not hasattr(saved, "idle_fraction")
