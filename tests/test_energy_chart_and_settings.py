from datetime import date, datetime, timedelta, timezone

from app.models import AppSetting, Asset, Department, DisposalRecord, EnergyRecord, db
from app.services.energy_calc import generate_daily_records, upsert_manual_reading
from app.services.energy_service import (
    backfill_energy_records,
    ensure_energy_up_to_date,
    expected_kwh,
    get_dashboard_energy_series,
    get_energy_series,
)
from tests.conftest import login_as


def _utc_on(d):
    return datetime.combine(d, datetime.min.time(), tzinfo=timezone.utc)


def test_asset_with_no_records_shows_projected_series_and_matching_card(app, client):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")

    with app.app_context():
        dept = Department.query.first()
        asset = Asset(
            asset_name="PROJ-PC-01",
            dept_id=dept.dept_id,
            type="PC",
            rated_watts=200.0,
            daily_hours=5.0,
            status="E-waste",
        )
        db.session.add(asset)
        db.session.commit()
        aid = asset.asset_id

        series = get_energy_series(asset, days=30)
        assert series["has_series"] is True
        assert series["all_projected"] is True
        assert series["has_recorded"] is False
        assert series["baseline_kwh"] == 1.0
        assert series["badge"] == "estimated"
        assert len(series["points"]) == 30
        assert all(p["status"] == "projected" for p in series["points"])
        assert [item["label"] for item in series["legend_items"]] == [
            "Projected from rated power"
        ]
        assert "placeholder, not an official value" in series["factor_text"]
        assert "2024" not in series["factor_text"]
        # Projected days must NOT be persisted as EnergyRecord rows
        assert EnergyRecord.query.filter_by(asset_id=aid).count() == 0

    resp = client.get(f"/assets/{aid}")
    assert resp.status_code == 200
    assert b"Est. 1.0 kWh/day" in resp.data
    assert b"No recorded readings yet. Showing the expected daily use from rated power" in resp.data
    assert b"Projected from rated power" in resp.data
    assert b"placeholder, not an official value" in resp.data
    assert b"Includes simulated history (backfilled)" not in resp.data
    # HTML legend must only render series that have data
    legend_block = resp.data.decode("utf-8").split('class="energy-html-legend"')[1].split("</div>")[0]
    assert "Projected from rated power" in legend_block
    assert "Recorded (estimated)" not in legend_block
    assert "Recorded (metered)" not in legend_block


def test_asset_with_partial_mixed_records_and_metered_badge(app, client):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")
    today = date.today()

    with app.app_context():
        dept = Department.query.first()
        asset = Asset(
            asset_name="MIXED-PC-01",
            dept_id=dept.dept_id,
            type="Desktop",
            rated_watts=150.0,
            daily_hours=8.0,
            status="Active",
        )
        db.session.add(asset)
        db.session.commit()
        aid = asset.asset_id

        # Only metered recorded points -> badge is "metered" even with projected days
        upsert_manual_reading(asset, today, 1.45)
        series_metered = get_energy_series(asset, days=10, today=today)
        assert series_metered["badge"] == "metered"
        assert series_metered["has_recorded"] is True
        assert series_metered["all_projected"] is False
        assert [i["label"] for i in series_metered["legend_items"]] == [
            "Recorded (metered)",
            "Projected from rated power",
        ]
        statuses = [p["status"] for p in series_metered["points"]]
        assert statuses.count("metered") == 1
        assert statuses.count("projected") == 9

        # Add an estimated record -> mixed recorded points -> badge becomes "estimated"
        db.session.add(
            EnergyRecord(
                asset_id=aid,
                date=today - timedelta(days=1),
                power_consumption=1.2,
                carbon_emission=0.852,
                source="estimated",
                emission_factor_used=0.71,
            )
        )
        db.session.commit()
        series_mixed = get_energy_series(asset, days=10, today=today)
        assert series_mixed["badge"] == "estimated"
        assert [i["label"] for i in series_mixed["legend_items"]] == [
            "Recorded (estimated)",
            "Recorded (metered)",
            "Projected from rated power",
        ]


def test_admin_sees_record_today_link_and_non_placeholder_factor_shows_year(app, client):
    login_as(client, "admin@greencompute.local", "TestAdminPass1!")

    with app.app_context():
        dept = Department.query.first()
        asset = Asset(
            asset_name="ADMIN-PROJ-PC",
            dept_id=dept.dept_id,
            type="PC",
            rated_watts=150.0,
            daily_hours=8.0,
            status="E-waste",
        )
        db.session.add(asset)
        setting = AppSetting.query.first() or AppSetting()
        setting.emission_factor = 0.79
        setting.factor_source = "CEA Baseline"
        setting.factor_year = 2025
        setting.is_placeholder = False
        db.session.add(setting)
        db.session.commit()
        aid = asset.asset_id

    resp = client.get(f"/assets/{aid}")
    assert resp.status_code == 200
    assert b"Record today&#39;s reading" in resp.data or b"Record today's reading" in resp.data
    assert b"CEA Baseline, 2025" in resp.data


def test_missing_rated_watts_shows_message_and_no_chart(app, client, caplog):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")

    with app.app_context():
        dept = Department.query.first()
        asset = Asset(
            asset_name="NO-WATTS-MON",
            dept_id=dept.dept_id,
            type="Monitor",
            rated_watts=None,
            daily_hours=None,
            status="Active",
        )
        db.session.add(asset)
        db.session.commit()
        aid = asset.asset_id

        series = get_energy_series(asset, days=30)
        assert series["has_series"] is False
        assert series["missing_specs"] is True
        assert "Add rated watts and daily hours to see an energy estimate" in series["message"]
        assert "Energy series empty for asset" in caplog.text

    resp = client.get(f"/assets/{aid}")
    assert resp.status_code == 200
    assert b"Add rated watts and daily hours to see an energy estimate" in resp.data
    assert f"/assets/{aid}/edit".encode("utf-8") in resp.data
    assert b'id="assetEnergyChart"' not in resp.data


def test_emission_factor_from_settings_and_stored_on_records(app, client):
    login_as(client, "admin@greencompute.local", "TestAdminPass1!")

    # Admin sees placeholder warning banner until official CEA value is saved
    dash_resp = client.get("/settings")
    assert dash_resp.status_code == 200
    assert b"Placeholder factor, replace with the official CEA value" in dash_resp.data

    with app.app_context():
        dept = Department.query.first()
        asset = Asset(
            asset_name="FACTOR-PC-01",
            dept_id=dept.dept_id,
            type="PC",
            rated_watts=100.0,
            daily_hours=10.0,
            status="Active",
        )
        db.session.add(asset)
        db.session.commit()
        aid = asset.asset_id

        # Record under initial factor
        old_rec = upsert_manual_reading(asset, date.today() - timedelta(days=2), 2.0)
        old_factor = old_rec.emission_factor_used
        old_co2 = old_rec.carbon_emission
        assert old_factor is not None

    # Admin updates emission factor in Settings
    save_resp = client.post(
        "/settings",
        data={
            "emission_factor": "0.82",
            "factor_source": "CEA CO2 Baseline v19",
            "factor_year": "2025",
        },
        follow_redirects=True,
    )
    assert save_resp.status_code == 200
    assert b"Placeholder factor, replace with the official CEA value" not in save_resp.data

    with app.app_context():
        setting = AppSetting.query.first()
        assert setting.emission_factor == 0.82
        assert setting.factor_source == "CEA CO2 Baseline v19"
        assert setting.factor_year == 2025
        assert setting.is_placeholder is False

        asset = db.session.get(Asset, aid)
        new_rec = upsert_manual_reading(asset, date.today() - timedelta(days=1), 2.0)
        assert new_rec.emission_factor_used == 0.82
        assert new_rec.carbon_emission == 1.64

        # Old record keeps its historical emission_factor_used and carbon_emission
        old_check = EnergyRecord.query.filter_by(
            asset_id=aid, date=date.today() - timedelta(days=2)
        ).first()
        assert old_check.emission_factor_used == old_factor
        assert old_check.carbon_emission == old_co2

        # Chart baseline also uses updated factor from Settings
        series = get_energy_series(asset, days=30)
        assert series["emission_factor"] == 0.82
        assert series["baseline_co2"] == 0.82


def test_record_energy_cli_is_idempotent_and_backfill_never_overwrites(app):
    runner = app.test_cli_runner()
    today = date.today()

    with app.app_context():
        dept = Department.query.first()
        no_hist = Asset(
            asset_name="BACKFILL-PC-01",
            dept_id=dept.dept_id,
            type="PC",
            rated_watts=100.0,
            daily_hours=5.0,
            status="Active",
            created_at=_utc_on(today - timedelta(days=15)),
        )
        no_specs = Asset(
            asset_name="AUDIT-NOSPECS",
            dept_id=dept.dept_id,
            type="Monitor",
            rated_watts=None,
            daily_hours=None,
            status="Active",
        )
        db.session.add_all([no_hist, no_specs])
        db.session.commit()
        bf_id = no_hist.asset_id

        # Create one manual metered record on today - 5 days that must NOT be overwritten
        upsert_manual_reading(no_hist, today - timedelta(days=5), 9.99)

    # 1. record-energy CLI twice for today -> no duplicates
    res1 = runner.invoke(args=["record-energy"])
    assert res1.exit_code == 0
    res2 = runner.invoke(args=["record-energy"])
    assert res2.exit_code == 0
    assert "0 active asset(s)" in res2.output

    with app.app_context():
        assert EnergyRecord.query.filter_by(asset_id=bf_id, date=today).count() == 1

    # 2. energy-audit lists AUDIT-NOSPECS
    audit_res = runner.invoke(args=["energy-audit"])
    assert audit_res.exit_code == 0
    assert "AUDIT-NOSPECS" in audit_res.output

    # 3. backfill-energy (without --missing-only so it fills missing days on BACKFILL-PC-01)
    bf_res = runner.invoke(args=["backfill-energy", "--days", "10"])
    assert bf_res.exit_code == 0

    with app.app_context():
        preserved = EnergyRecord.query.filter_by(
            asset_id=bf_id, date=today - timedelta(days=5)
        ).first()
        assert preserved.power_consumption == 9.99
        assert preserved.source == "metered"
        assert preserved.backfilled is False

        filled = EnergyRecord.query.filter_by(
            asset_id=bf_id, date=today - timedelta(days=2)
        ).first()
        assert filled is not None
        assert 0.08 <= filled.power_consumption <= 0.525
        assert filled.source == "estimated"
        assert filled.backfilled is True


def test_computer_form_requires_valid_watts_and_hours(app, client):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")
    with app.app_context():
        did = Department.query.first().dept_id

    resp = client.post(
        "/assets/new",
        data={
            "asset_name": "BAD-POWER-PC",
            "dept_id": str(did),
            "type": "PC",
            "status": "Active",
            "rated_watts": "0",
            "daily_hours": "25",
        },
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Rated power (Watts) must be greater than 0" in resp.data
    assert b"Daily usage (Hours) must be greater than 0 and at most 24" in resp.data


def test_realistic_backfill_weekend_lower_repeatable_and_simulated_label(app, client):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")
    # Pick a fixed Wednesday so 14-day window has both weekdays and weekends clearly
    ref_end = date(2026, 12, 2)
    holiday_wed = date(2026, 11, 25)

    with app.app_context():
        dept = Department.query.first()
        asset = Asset(
            asset_name="SIM-PATTERN-PC",
            dept_id=dept.dept_id,
            type="PC",
            rated_watts=200.0,
            daily_hours=5.0,  # baseline = 1.0 kWh
            status="Active",
            created_at=_utc_on(ref_end - timedelta(days=13)),
        )
        db.session.add(asset)
        db.session.commit()
        aid = asset.asset_id

        app.config["ENERGY_HOLIDAYS"] = [holiday_wed.isoformat()]
        created = backfill_energy_records(days=14, missing_only=True, end_date=ref_end)
        assert created == 14

        rows = (
            EnergyRecord.query.filter_by(asset_id=aid)
            .order_by(EnergyRecord.date.asc())
            .all()
        )
        assert all(r.backfilled is True for r in rows)
        first_run_values = [(r.date, r.power_consumption) for r in rows]

        weekday_vals = [
            r.power_consumption
            for r in rows
            if r.date.weekday() < 5 and r.date != holiday_wed
        ]
        off_day_vals = [
            r.power_consumption
            for r in rows
            if r.date.weekday() >= 5 or r.date == holiday_wed
        ]
        assert weekday_vals and off_day_vals
        # Weekdays are ~1.0 kWh (±5%), weekends/holidays are 20-40% (±5%)
        assert min(weekday_vals) >= 0.90
        assert max(off_day_vals) <= 0.45
        assert max(off_day_vals) < min(weekday_vals)

        # Same asset seed produces the exact same series when run again cleanly
        EnergyRecord.query.filter_by(asset_id=aid).delete()
        db.session.commit()
        backfill_energy_records(days=14, missing_only=True, end_date=ref_end)
        second_rows = (
            EnergyRecord.query.filter_by(asset_id=aid)
            .order_by(EnergyRecord.date.asc())
            .all()
        )
        assert [(r.date, r.power_consumption) for r in second_rows] == first_run_values

        # Delete the last 3 days before ref_end to verify projected connection from last recorded point
        for offset in range(3):
            d = ref_end - timedelta(days=offset)
            EnergyRecord.query.filter_by(asset_id=aid, date=d).delete()
        db.session.commit()

        series = get_energy_series(asset, days=14, today=ref_end)
        assert series["has_backfilled"] is True
        assert "Recorded (backfilled)" in [i["label"] for i in series["legend_items"]]
        # Projected line starts directly at the last recorded point (index 10)
        assert series["projected_kwh"][10] == series["points"][10]["kwh"]
        assert series["projected_kwh"][11] == expected_kwh(
            asset, date.fromisoformat(series["dates"][11])
        )

    # Simulated note & legend appear on asset page when backfilled points fall inside last 30 days
    with app.app_context():
        dept = Department.query.first()
        recent_asset = Asset(
            asset_name="SIM-RECENT-PC",
            dept_id=dept.dept_id,
            type="PC",
            rated_watts=200.0,
            daily_hours=5.0,
            status="Active",
            created_at=_utc_on(date.today() - timedelta(days=10)),
        )
        db.session.add(recent_asset)
        db.session.commit()
        rec_id = recent_asset.asset_id
        backfill_energy_records(days=10, missing_only=True)

    resp = client.get(f"/assets/{rec_id}")
    assert resp.status_code == 200
    assert b"Includes simulated history (backfilled)" in resp.data
    assert b"Recorded (backfilled)" in resp.data


def test_new_asset_gets_todays_row_and_zero_row_asset_catches_up_on_load(app, client):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")
    today = date.today()

    with app.app_context():
        did = Department.query.first().dept_id

    # 1. Creating asset via Add Asset form immediately writes today's EnergyRecord
    create_resp = client.post(
        "/assets/new",
        data={
            "asset_name": "NEW-CREATE-PC",
            "dept_id": str(did),
            "type": "PC",
            "status": "Active",
            "rated_watts": "180",
            "daily_hours": "5",
        },
        follow_redirects=True,
    )
    assert create_resp.status_code == 200
    with app.app_context():
        new_asset = Asset.query.filter_by(asset_name="NEW-CREATE-PC").first()
        assert new_asset is not None
        today_rec = EnergyRecord.query.filter_by(
            asset_id=new_asset.asset_id, date=today
        ).first()
        assert today_rec is not None
        assert today_rec.power_consumption == 0.9
        assert today_rec.source == "estimated"
        assert today_rec.backfilled is False
        assert today_rec.emission_factor_used is not None

    # 2. Existing active asset with zero rows gets caught up when Asset Detail loads
    with app.app_context():
        zero_asset = Asset(
            asset_name="ZERO-CATCHUP-PC",
            dept_id=did,
            type="PC",
            purchase_date=today - timedelta(days=4),
            created_at=_utc_on(today - timedelta(days=4)),
            rated_watts=100.0,
            daily_hours=5.0,
            status="Active",
        )
        db.session.add(zero_asset)
        db.session.commit()
        zid = zero_asset.asset_id
        assert EnergyRecord.query.filter_by(asset_id=zid).count() == 0

    detail_resp = client.get(f"/assets/{zid}")
    assert detail_resp.status_code == 200
    assert b'id="assetEnergyChart"' in detail_resp.data
    assert b"Recorded (estimated)" in detail_resp.data

    with app.app_context():
        rows = EnergyRecord.query.filter_by(asset_id=zid).all()
        assert len(rows) == 5
        assert min(r.date for r in rows) == today - timedelta(days=4)
        assert max(r.date for r in rows) == today


def test_ensure_energy_up_to_date_fills_gaps_once_and_stops_at_retirement(app):
    # Use a fixed Sunday as ref_today so we also cover weekend vs 24h behavior cleanly
    ref_today = date(2026, 12, 6)  # Sunday

    with app.app_context():
        did = Department.query.first().dept_id

        # 1. Asset with gap since today - 6 (and 1 existing metered row on today - 6)
        gap_asset = Asset(
            asset_name="GAP-PC-01",
            dept_id=did,
            type="PC",
            purchase_date=ref_today - timedelta(days=10),
            created_at=_utc_on(ref_today - timedelta(days=10)),
            rated_watts=200.0,
            daily_hours=5.0,
            status="Active",
        )
        # 2. 24-hour device should have NO weekend drop on Saturday/Sunday
        server_asset = Asset(
            asset_name="SRV-24H-01",
            dept_id=did,
            type="Server",
            purchase_date=ref_today - timedelta(days=6),
            created_at=_utc_on(ref_today - timedelta(days=6)),
            rated_watts=100.0,
            daily_hours=24.0,
            status="Active",
        )
        # 3. Retired asset that left service 4 days ago -> no rows after disposal_date
        retired_asset = Asset(
            asset_name="RET-PC-01",
            dept_id=did,
            type="PC",
            purchase_date=ref_today - timedelta(days=10),
            created_at=_utc_on(ref_today - timedelta(days=10)),
            rated_watts=150.0,
            daily_hours=6.0,
            status="Disposed",
        )
        db.session.add_all([gap_asset, server_asset, retired_asset])
        db.session.flush()

        # Existing metered reading on day -6 must never be overwritten
        upsert_manual_reading(gap_asset, ref_today - timedelta(days=6), 4.321)
        db.session.add(
            DisposalRecord(
                asset_id=retired_asset.asset_id,
                disposal_date=ref_today - timedelta(days=4),
                status="Disposed",
            )
        )
        db.session.commit()

        # Catch-up fills 6 missing days (day -5 .. day 0), then 0 on second call
        created_first = ensure_energy_up_to_date(gap_asset, today=ref_today)
        assert created_first == 6
        assert ensure_energy_up_to_date(gap_asset, today=ref_today) == 0

        preserved = EnergyRecord.query.filter_by(
            asset_id=gap_asset.asset_id, date=ref_today - timedelta(days=6)
        ).first()
        assert preserved.power_consumption == 4.321
        assert preserved.source == "metered"

        # 24h device stays near 2.4 kWh (+/-5%) even on Sunday (no 20-40% weekend drop)
        ensure_energy_up_to_date(server_asset, today=ref_today)
        sunday_rec = EnergyRecord.query.filter_by(
            asset_id=server_asset.asset_id, date=ref_today
        ).first()
        assert sunday_rec is not None
        assert sunday_rec.power_consumption >= 2.25

        # Retired asset stops at disposal_date (day -4) with ZERO rows on day -3..day 0
        retired_created = ensure_energy_up_to_date(retired_asset, today=ref_today)
        assert retired_created == 7  # days -10 .. -4 inclusive
        retired_dates = [
            r.date
            for r in EnergyRecord.query.filter_by(asset_id=retired_asset.asset_id).all()
        ]
        assert max(retired_dates) == ref_today - timedelta(days=4)
        assert min(retired_dates) == ref_today - timedelta(days=10)


def test_catchup_respects_created_at_and_max_days(app):
    ref_today = date(2026, 12, 8)
    with app.app_context():
        did = Department.query.first().dept_id

        # Purchased 200 days ago, but created_at only 3 days ago -> starts at created_at
        recent_created = Asset(
            asset_name="RECENT-CREATED-PC",
            dept_id=did,
            type="PC",
            purchase_date=ref_today - timedelta(days=200),
            created_at=_utc_on(ref_today - timedelta(days=3)),
            rated_watts=150.0,
            daily_hours=6.0,
            status="Active",
        )
        # Created 60 days ago -> capped by ENERGY_BACKFILL_MAX_DAYS (30)
        old_created = Asset(
            asset_name="OLD-CREATED-PC",
            dept_id=did,
            type="PC",
            purchase_date=ref_today - timedelta(days=200),
            created_at=_utc_on(ref_today - timedelta(days=60)),
            rated_watts=150.0,
            daily_hours=6.0,
            status="Active",
        )
        db.session.add_all([recent_created, old_created])
        db.session.commit()

        assert ensure_energy_up_to_date(recent_created, today=ref_today) == 4
        r_dates = [r.date for r in EnergyRecord.query.filter_by(asset_id=recent_created.asset_id)]
        assert min(r_dates) == ref_today - timedelta(days=3)

        app.config["ENERGY_BACKFILL_MAX_DAYS"] = 30
        assert ensure_energy_up_to_date(old_created, today=ref_today) == 30
        o_dates = [r.date for r in EnergyRecord.query.filter_by(asset_id=old_created.asset_id)]
        assert len(o_dates) == 30
        assert min(o_dates) == ref_today - timedelta(days=29)


def test_cleanup_energy_cli_deletes_only_old_backfilled_rows(app):
    runner = app.test_cli_runner()
    today = date.today()

    with app.app_context():
        asset = Asset.query.filter_by(status="Active").first()
        aid = asset.asset_id
        # Old backfilled row (>90d) -> SHOULD be deleted
        old_bf = EnergyRecord(
            asset_id=aid,
            date=today - timedelta(days=120),
            power_consumption=1.0,
            carbon_emission=0.71,
            source="estimated",
            emission_factor_used=0.71,
            backfilled=True,
        )
        # Old direct/non-backfilled row (>90d) -> MUST NOT be deleted
        old_real = EnergyRecord(
            asset_id=aid,
            date=today - timedelta(days=121),
            power_consumption=1.0,
            carbon_emission=0.71,
            source="estimated",
            emission_factor_used=0.71,
            backfilled=False,
        )
        # Recent backfilled row (<90d) -> MUST NOT be deleted
        recent_bf = EnergyRecord(
            asset_id=aid,
            date=today - timedelta(days=10),
            power_consumption=1.0,
            carbon_emission=0.71,
            source="estimated",
            emission_factor_used=0.71,
            backfilled=True,
        )
        db.session.add_all([old_bf, old_real, recent_bf])
        db.session.commit()
        old_bf_id = old_bf.energy_id
        old_real_id = old_real.energy_id
        recent_bf_id = recent_bf.energy_id

    # Cancelled confirmation keeps everything
    cancel_res = runner.invoke(
        args=["cleanup-energy", "--older-than-days", "90", "--backfilled-only"],
        input="n\n",
    )
    assert cancel_res.exit_code == 0
    assert "Found 1 backfilled energy row(s)" in cancel_res.output
    with app.app_context():
        assert db.session.get(EnergyRecord, old_bf_id) is not None

    # Confirmed deletion removes ONLY old backfilled row
    ok_res = runner.invoke(
        args=["cleanup-energy", "--older-than-days", "90", "--backfilled-only"],
        input="y\n",
    )
    assert ok_res.exit_code == 0
    assert "Deleted 1 backfilled energy row(s)" in ok_res.output
    with app.app_context():
        assert db.session.get(EnergyRecord, old_bf_id) is None
        assert db.session.get(EnergyRecord, old_real_id) is not None
        assert db.session.get(EnergyRecord, recent_bf_id) is not None


def test_dashboard_chart_default_30d_weekly_12m_reporting_incomplete_and_co2_factor(app, client):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")
    today = date.today()

    # 1. Default endpoint returns 30d window
    default_json = client.get("/api/energy-trend").get_json()
    assert default_json["range"] == "30d"
    assert len(default_json["dates"]) == 30
    assert default_json["kwh_axis_label"] == "kWh per day"
    assert default_json["incomplete_today"] is False
    assert all(c >= 10 for c in default_json["assets_reporting"])
    work_idx = default_json["is_working_day"].index(True)
    assert default_json["avg_kwh"][work_idx] == round(
        default_json["kwh"][work_idx] / default_json["assets_reporting"][work_idx], 3
    )

    # 2. 12m range aggregates to weekly totals and labels "kWh per week"
    weekly_json = client.get("/api/energy-trend?range=12m").get_json()
    assert weekly_json["range"] == "12m"
    assert weekly_json["period_unit"] == "week"
    assert weekly_json["kwh_axis_label"] == "kWh per week"
    assert len(weekly_json["dates"]) < 90  # weekly buckets vs 90 daily points

    # 3. Carbon uses each row's emission_factor_used, and missing today's row triggers incomplete_today
    with app.app_context():
        dept = Department.query.first()
        # Add an Active asset with NO row for today -> makes today incomplete
        new_active = Asset(
            asset_name="INCOMPLETE-DAY-PC",
            dept_id=dept.dept_id,
            type="PC",
            rated_watts=100.0,
            daily_hours=5.0,
            status="Active",
            created_at=_utc_on(today),
        )
        db.session.add(new_active)
        db.session.flush()

        # Override one yesterday record's emission_factor_used to a custom factor (0.5)
        yday = today - timedelta(days=1)
        y_rec = EnergyRecord.query.filter_by(date=yday).first()
        old_factor_used = y_rec.emission_factor_used or 0.71
        delta_co2 = round(float(y_rec.power_consumption) * (0.5 - float(old_factor_used)), 2)
        y_rec.emission_factor_used = 0.5
        db.session.commit()

        before_yday_co2 = default_json["co2"][-2]

    after_json = client.get("/api/energy-trend").get_json()
    assert after_json["incomplete_today"] is True
    assert today.isoformat() not in after_json["dates"]
    assert after_json["dates"][-1] == (today - timedelta(days=1)).isoformat()
    # Yesterday's CO2 reflects the modified emission_factor_used
    assert abs(after_json["co2"][-1] - (before_yday_co2 + delta_co2)) <= 0.05
