from datetime import date, timedelta

from app.models import Asset, Department, EnergyRecord, Maintenance, db
from app.services import predictor
from app.services.predictor import (
    DEFAULT_MODEL_PATH,
    build_asset_features,
    get_dashboard_attention_data,
    get_model_bundle,
    predict,
    reload_model,
)
from tests.conftest import login_as


def test_model_bundle_loads_and_predict_returns_label_confidence_reasons_without_db_write(app):
    bundle = get_model_bundle()
    assert isinstance(bundle, dict)
    for key in ("model", "features", "classes", "trained_on", "rows", "sklearn", "name", "data"):
        assert key in bundle
    assert bundle["data"] == "synthetic"
    assert bundle["rows"] >= 3000

    with app.app_context():
        asset = Asset.query.filter_by(status="Active").first()
        orig_status = asset.status
        maint_count_before = Maintenance.query.count()
        energy_count_before = EnergyRecord.query.count()

        res = predict(asset)
        assert res["label"] in {"Healthy", "Service Soon", "Replace"}
        assert res["source"] == "model"
        assert 0.0 <= res["confidence"] <= 1.0
        assert 2 <= len(res["reasons"]) <= 3
        assert set(res["features"].keys()) == set(bundle["features"])

        # predict() never writes to DB or mutates asset status
        assert not db.session.new
        assert not db.session.dirty
        assert not db.session.deleted
        assert asset.status == orig_status
        assert Maintenance.query.count() == maint_count_before
        assert EnergyRecord.query.count() == energy_count_before


def test_predictor_falls_back_to_rule_when_model_file_missing_or_errors(app, monkeypatch, caplog):
    with app.app_context():
        asset = Asset.query.filter_by(status="Active").first()

        # Missing model file -> rule fallback
        monkeypatch.setattr(predictor, "_bundle_state", {"loaded": True, "bundle": None})
        res_missing = predict(asset)
        assert res_missing["source"] == "rule"
        assert res_missing["confidence"] is None
        assert res_missing["label"] in {"Healthy", "Service Soon", "Replace"}

        # Runtime error in model.predict -> logged + rule fallback
        class BrokenModel:
            def predict(self, _row):
                raise RuntimeError("boom")

        monkeypatch.setattr(
            predictor,
            "_bundle_state",
            {"loaded": True, "bundle": {"model": BrokenModel(), "features": ["age_years", "usage_hours", "days_since_service", "past_issues"]}},
        )
        res_err = predict(asset)
        assert res_err["source"] == "rule"
        assert "falling back to rule" in caplog.text

        # Restore cleanly
        reload_model(DEFAULT_MODEL_PATH)


def test_feature_building_service_dates_telemetry_and_clipping(app):
    today = date(2026, 12, 15)

    with app.app_context():
        dept = Department.query.first()
        # Asset with extreme old age & extreme usage, no Completed maintenance
        extreme = Asset(
            asset_name="EXTREME-FEAT-PC",
            dept_id=dept.dept_id,
            type="PC",
            purchase_date=today - timedelta(days=365 * 20),  # 20 yrs -> clipped to 9.0
            rated_watts=100.0,
            daily_hours=24.0,  # 8760 hrs/yr -> clipped to 3500
            status="Active",
        )
        db.session.add(extreme)
        db.session.flush()
        # Add an Open maintenance entry (must NOT count as completed service, only past_issues)
        db.session.add(
            Maintenance(
                asset_id=extreme.asset_id,
                maint_date=today - timedelta(days=5),
                issue="Fan noise",
                status="Open",
            )
        )
        db.session.commit()

        feats_no_completed, meta_no = build_asset_features(extreme, today=today)
        assert feats_no_completed["age_years"] == 9.0
        assert feats_no_completed["usage_hours"] == 3500.0
        assert feats_no_completed["days_since_service"] == 500
        assert feats_no_completed["past_issues"] == 1
        assert meta_no["last_completed"] is None

        # Add a Completed maintenance entry 20 days ago -> days_since_service becomes 20
        db.session.add(
            Maintenance(
                asset_id=extreme.asset_id,
                maint_date=today - timedelta(days=20),
                issue="Dust clean",
                status="Completed",
            )
        )
        # Add metered telemetry -> 0.5 kWh / 100W = 5 hrs/day -> 1825 hrs/yr
        db.session.add(
            EnergyRecord(
                asset_id=extreme.asset_id,
                date=today - timedelta(days=1),
                power_consumption=0.5,
                carbon_emission=0.355,
                source="metered",
            )
        )
        db.session.commit()

        feats_with_completed, meta_yes = build_asset_features(extreme, today=today)
        assert feats_with_completed["days_since_service"] == 20
        assert feats_with_completed["past_issues"] == 2
        assert feats_with_completed["usage_hours"] == 1825.0
        assert meta_yes["used_telemetry"] is True

        # Lower-bound clipping on brand-new idle asset
        brand_new = Asset(
            asset_name="BRAND-NEW-PC",
            dept_id=dept.dept_id,
            type="PC",
            purchase_date=today - timedelta(days=10),
            rated_watts=50.0,
            daily_hours=0.5,  # 182.5 hrs/yr -> clipped to 800
            status="Active",
        )
        feats_low, _ = build_asset_features(brand_new, today=today)
        assert feats_low["age_years"] == 0.2
        assert feats_low["usage_hours"] == 800.0
        assert feats_low["past_issues"] == 0


def test_ewaste_and_disposed_assets_skip_prediction(app, client):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")

    with app.app_context():
        ewaste = Asset.query.filter_by(status="E-waste").first()
        disposed = Asset.query.filter_by(status="Disposed").first()

        res_ew = predict(ewaste)
        res_disp = predict(disposed)
        assert res_ew["label"] == "E-waste"
        assert res_ew["predicted"] is False
        assert res_ew["confidence"] is None
        assert res_ew["source"] == "status"

        assert res_disp["label"] == "Disposed"
        assert res_disp["predicted"] is False
        assert res_disp["confidence"] is None
        disposed_id = disposed.asset_id

    resp = client.get(f"/assets/{disposed_id}")
    assert resp.status_code == 200
    assert b"Health: Disposed" in resp.data
    assert b"maintenance estimate disabled" in resp.data


def test_dashboard_needs_attention_ordering_replace_first_then_confidence(app, client, monkeypatch):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")

    with app.app_context():
        dept = Department.query.first()
        a1 = Asset(asset_name="ATT-SS-LOW", dept_id=dept.dept_id, type="PC", rated_watts=100, daily_hours=5, status="Active")
        a2 = Asset(asset_name="ATT-REP-LOW", dept_id=dept.dept_id, type="PC", rated_watts=100, daily_hours=5, status="Active")
        a3 = Asset(asset_name="ATT-REP-HIGH", dept_id=dept.dept_id, type="PC", rated_watts=100, daily_hours=5, status="Active")
        a4 = Asset(asset_name="ATT-HLTH", dept_id=dept.dept_id, type="PC", rated_watts=100, daily_hours=5, status="Active")
        a5 = Asset(asset_name="ATT-EWASTE", dept_id=dept.dept_id, type="PC", rated_watts=100, daily_hours=5, status="E-waste")
        assets = [a1, a2, a3, a4, a5]
        for idx, a in enumerate(assets, start=1000):
            a.asset_id = idx

        fake_map = {
            1000: {"label": "Service Soon", "css_class": "badge-repair", "confidence": 0.91, "confidence_pct": 91, "source": "model", "reasons": ["Last service 210 days ago"], "predicted": True},
            1001: {"label": "Replace", "css_class": "badge-ewaste", "confidence": 0.65, "confidence_pct": 65, "source": "model", "reasons": ["Age 6.2 of 5 expected years"], "predicted": True},
            1002: {"label": "Replace", "css_class": "badge-ewaste", "confidence": 0.95, "confidence_pct": 95, "source": "model", "reasons": ["5 past issues"], "predicted": True},
            1003: {"label": "Healthy", "css_class": "badge-active", "confidence": 0.99, "confidence_pct": 99, "source": "model", "reasons": ["0 past issues"], "predicted": True},
            1004: {"label": "E-waste", "css_class": "badge-ewaste", "confidence": None, "confidence_pct": None, "source": "status", "reasons": [], "predicted": False},
        }
        with monkeypatch.context() as m:
            m.setattr(predictor, "predict", lambda asset, **kw: fake_map[asset.asset_id])

            counts, attention = get_dashboard_attention_data(assets)
            assert counts == {"Healthy": 1, "Service Soon": 1, "Replace": 2}
            assert [item["asset"].asset_name for item in attention] == [
                "ATT-REP-HIGH",
                "ATT-REP-LOW",
                "ATT-SS-LOW",
            ]

    # Live dashboard renders Needs attention card & prediction badge on /assets
    dash = client.get("/dashboard")
    assert dash.status_code == 200
    assert b"Needs attention" in dash.data

    assets_list = client.get("/assets")
    assert assets_list.status_code == 200
    assert b"Prediction" in assets_list.data


def test_ai_models_admin_only_403_for_lab_assistant_and_renders_for_admin(client):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")
    assert client.get("/models").status_code == 403
    assert client.post("/models/retrain").status_code == 403

    client.get("/auth/logout")
    login_as(client, "admin@greencompute.local", "TestAdminPass1!")
    resp = client.get("/models")
    assert resp.status_code == 200
    assert b"Active Model Summary" in resp.data
    assert b"synthetic" in resp.data
    assert b"Confusion Matrices" in resp.data
    assert b"Retrain Models" in resp.data

    # AI Models link must be hidden from the sidebar navigation HTML
    dash = client.get("/dashboard")
    assert dash.status_code == 200
    sidebar_html = dash.data.decode("utf-8").split("</aside>")[0]
    assert "AI Models" not in sidebar_html
    assert 'href="/models"' not in sidebar_html


def test_train_and_evaluate_contract_and_results_parsing(tmp_path, monkeypatch):
    import joblib
    from app.routes import ai_models
    from ml import generate_data, train

    assert callable(getattr(train, "train_and_evaluate", None))

    # Existing docs/model_results.md must parse cleanly for the AI Models page
    existing_parsed = ai_models._load_model_results_tables()
    comp_headers, comp_rows = existing_parsed["comparison"]
    assert comp_headers and comp_rows
    assert existing_parsed["matrices"]

    # Exercise train_and_evaluate into tmp_path without touching production model/report
    csv_path = tmp_path / "maintenance.csv"
    model_path = tmp_path / "model.joblib"
    results_path = tmp_path / "model_results.md"

    orig_gen = generate_data.generate_maintenance_csv
    monkeypatch.setattr(
        train,
        "generate_maintenance_csv",
        lambda output_path=csv_path: orig_gen(output_path=output_path, n=180, seed=7),
    )

    bundle = train.train_and_evaluate(
        data_path=csv_path,
        model_path=model_path,
        results_path=results_path,
        n_splits=2,
    )

    expected_keys = {
        "model",
        "features",
        "classes",
        "trained_on",
        "rows",
        "sklearn",
        "name",
        "data",
    }
    assert expected_keys.issubset(bundle.keys())
    assert bundle["data"] == "synthetic"
    assert bundle["rows"] == 180
    assert csv_path.is_file()
    assert model_path.is_file()
    assert results_path.is_file()

    saved_bundle = joblib.load(model_path)
    assert expected_keys.issubset(saved_bundle.keys())
    assert saved_bundle["name"] == bundle["name"]

    report_text = results_path.read_text(encoding="utf-8")
    assert "## Model Comparison" in report_text
    assert "## Per-Model Confusion Matrices" in report_text
    assert "Rule baseline (180 days)" in report_text
    assert "synthetic data" in report_text.lower()

    monkeypatch.setattr(ai_models, "RESULTS_PATH", results_path)
    parsed = ai_models._load_model_results_tables()
    new_headers, new_rows = parsed["comparison"]
    assert "F1" in new_headers
    assert "CV F1 mean" in new_headers
    assert len(new_rows) == 5  # 4 classifiers + Rule baseline
    assert len(parsed["matrices"]) == 4
