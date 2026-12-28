"""Maintenance health predictor with lazy ML bundle loading and rule-based fallback."""

from datetime import date
import logging
from pathlib import Path

import joblib
import pandas as pd
from sqlalchemy import func

from ..models import EnergyRecord, Maintenance, db

logger = logging.getLogger(__name__)

DEFAULT_MODEL_PATH = Path(__file__).resolve().parents[2] / "ml" / "model.joblib"
_VALID_LABELS = {"Healthy", "Service Soon", "Replace"}
_REQUIRED_BUNDLE_KEYS = {"model", "features", "classes", "trained_on", "rows", "sklearn", "name", "data"}
_UNSET = object()

CSS_CLASS_MAP = {
    "Healthy": "badge-active",
    "Service Soon": "badge-repair",
    "Replace": "badge-ewaste",
    "E-waste": "badge-ewaste",
    "Disposed": "badge-disposed",
}

_bundle_state = {"loaded": False, "bundle": None}


def _load_model(model_path=DEFAULT_MODEL_PATH):
    """Load the saved joblib model bundle dict if present and valid; return None otherwise."""
    path = Path(model_path)
    if not path.is_file():
        return None
    try:
        loaded = joblib.load(path)
    except Exception as exc:
        logger.warning("Failed to load ML model bundle from %s: %s", path, exc)
        return None

    if not isinstance(loaded, dict) or not _REQUIRED_BUNDLE_KEYS.issubset(loaded.keys()):
        logger.warning("ML model file %s does not match expected dict schema.", path)
        return None
    if loaded.get("model") is None:
        return None
    return loaded


def get_model_bundle():
    """Lazily load and cache the ML model bundle from ml/model.joblib."""
    if not _bundle_state["loaded"]:
        _bundle_state["bundle"] = _load_model(DEFAULT_MODEL_PATH)
        _bundle_state["loaded"] = True
    return _bundle_state["bundle"]


def reload_model(model_path=DEFAULT_MODEL_PATH):
    """Clear the cached model bundle and reload from disk."""
    _bundle_state["bundle"] = _load_model(model_path)
    _bundle_state["loaded"] = True
    return _bundle_state["bundle"]


def rule_based_predict(asset, last_service, past_issues=0, today=None):
    """Return 'Healthy', 'Service Soon', or 'Replace' using deterministic rules."""
    ref_date = today or date.today()

    if asset.status in ("E-waste", "Disposed") or past_issues >= 5:
        return "Replace"

    if asset.status == "Repair":
        return "Service Soon"

    if last_service is not None:
        if (ref_date - last_service).days > 180:
            return "Service Soon"
    elif asset.purchase_date is not None:
        if (ref_date - asset.purchase_date).days > 180:
            return "Service Soon"

    return "Healthy"


def build_asset_features(asset, today=None, last_service=_UNSET, past_issues=None):
    """Build clipped ML feature dict + metadata from database records (read-only)."""
    ref_date = today or date.today()

    if asset.purchase_date is not None:
        raw_age = max(0.0, (ref_date - asset.purchase_date).days / 365.0)
    else:
        raw_age = 1.0

    # Prefer average telemetry hours if metered EnergyRecord rows exist
    raw_usage = float(asset.daily_hours or 0.0) * 365.0
    used_telemetry = False
    if asset.asset_id and asset.rated_watts and asset.rated_watts > 0:
        try:
            avg_metered_kwh = (
                db.session.query(func.avg(EnergyRecord.power_consumption))
                .filter(
                    EnergyRecord.asset_id == asset.asset_id,
                    EnergyRecord.source == "metered",
                    EnergyRecord.power_consumption.isnot(None),
                )
                .scalar()
            )
            if avg_metered_kwh is not None:
                avg_daily_hours = (float(avg_metered_kwh) * 1000.0) / float(asset.rated_watts)
                raw_usage = avg_daily_hours * 365.0
                used_telemetry = True
        except Exception:
            pass

    if last_service is _UNSET and past_issues is None:
        logs = []
        if asset.asset_id:
            try:
                logs = Maintenance.query.filter_by(asset_id=asset.asset_id).all()
            except Exception:
                logs = list(getattr(asset, "maintenance", []) or [])
        else:
            logs = list(getattr(asset, "maintenance", []) or [])

        raw_issues = len(logs)
        completed_dates = [
            m.maint_date
            for m in logs
            if m.status == "Completed" and m.maint_date is not None
        ]
        last_completed = max(completed_dates) if completed_dates else None
    else:
        last_completed = None if last_service is _UNSET else last_service
        raw_issues = int(past_issues or 0)

    if last_completed is not None:
        raw_days = max(0, (ref_date - last_completed).days)
    elif asset.purchase_date is not None:
        raw_days = max(0, (ref_date - asset.purchase_date).days)
    else:
        raw_days = 500
    capped_days = min(500, raw_days)

    features = {
        "age_years": round(min(9.0, max(0.2, float(raw_age))), 2),
        "usage_hours": round(min(3500.0, max(800.0, float(raw_usage))), 1),
        "days_since_service": int(min(500, max(0, capped_days))),
        "past_issues": int(min(10, max(0, raw_issues))),
    }
    meta = {
        "raw_age": raw_age,
        "raw_usage": raw_usage,
        "raw_days": capped_days,
        "raw_issues": raw_issues,
        "last_completed": last_completed,
        "used_telemetry": used_telemetry,
    }
    return features, meta


def _build_reasons(asset, meta):
    """Build 2 or 3 short plain-language reasons explaining the asset condition."""
    reasons = []
    if meta["last_completed"] is not None:
        reasons.append(f"Last service {meta['raw_days']} days ago")
    elif asset.purchase_date is not None:
        reasons.append(f"No completed service ({meta['raw_days']} days since purchase)")
    else:
        reasons.append("No completed service logged")

    age_val = round(meta["raw_age"], 1)
    if asset.expected_life_years:
        reasons.append(f"Age {age_val} of {asset.expected_life_years} expected years")
    else:
        reasons.append(f"Age {age_val} years")

    issues_cnt = meta["raw_issues"]
    if issues_cnt == 1:
        reasons.append("1 past maintenance issue")
    elif issues_cnt > 1:
        reasons.append(f"{issues_cnt} past issues")
    else:
        reasons.append("0 past issues")

    return reasons[:3]


def _predict_structured(asset, today=None, model=None, last_service=_UNSET, past_issues=None):
    """Internal predictor returning the structured prediction dictionary."""
    ref_date = today or date.today()

    if asset.status in ("E-waste", "Disposed"):
        return {
            "label": asset.status,
            "css_class": CSS_CLASS_MAP[asset.status],
            "confidence": None,
            "confidence_pct": None,
            "features": None,
            "source": "status",
            "reasons": [f"Asset status is {asset.status}; predictive estimate disabled."],
            "last_service": None,
            "predicted": False,
        }

    features, meta = build_asset_features(
        asset, today=ref_date, last_service=last_service, past_issues=past_issues
    )
    reasons = _build_reasons(asset, meta)

    active_bundle = None
    active_estimator = None
    feature_cols = ["age_years", "usage_hours", "days_since_service", "past_issues"]

    if model is not None:
        if isinstance(model, dict) and "model" in model:
            active_bundle = model
            active_estimator = model["model"]
            feature_cols = list(model.get("features") or feature_cols)
        else:
            active_estimator = model
    else:
        active_bundle = get_model_bundle()
        if active_bundle is not None:
            active_estimator = active_bundle["model"]
            feature_cols = list(active_bundle.get("features") or feature_cols)

    if active_estimator is not None:
        try:
            row = pd.DataFrame([{col: features[col] for col in feature_cols}])
            label = str(active_estimator.predict(row)[0])
            if label not in _VALID_LABELS:
                raise ValueError(f"Unexpected prediction label: {label}")

            confidence = None
            if hasattr(active_estimator, "predict_proba"):
                probs = active_estimator.predict_proba(row)[0]
                confidence = round(float(max(probs)), 4)

            return {
                "label": label,
                "css_class": CSS_CLASS_MAP[label],
                "confidence": confidence,
                "confidence_pct": int(round(confidence * 100)) if confidence is not None else None,
                "features": features,
                "source": "model",
                "reasons": reasons,
                "last_service": meta["last_completed"],
                "predicted": True,
            }
        except Exception as exc:
            logger.exception("Predictor failed for asset #%s; falling back to rule: %s", asset.asset_id, exc)

    fallback_label = rule_based_predict(
        asset,
        meta["last_completed"],
        past_issues=meta["raw_issues"],
        today=ref_date,
    )
    return {
        "label": fallback_label,
        "css_class": CSS_CLASS_MAP[fallback_label],
        "confidence": None,
        "confidence_pct": None,
        "features": features,
        "source": "rule",
        "reasons": reasons,
        "last_service": meta["last_completed"],
        "predicted": True,
    }


def predict(asset, last_service=_UNSET, past_issues=None, today=None, model=None):
    """Predict maintenance health for an asset.

    - Called as predict(asset) (or predict(asset, today=...)): returns a dict with
      label, confidence, features, source ('model'/'rule'/'status'), and reasons.
    - Legacy 2+ arg form predict(asset, last_service, past_issues=..., today=...):
      returns the label string ('Healthy', 'Service Soon', or 'Replace') for
      backward compatibility.
    """
    ref_date = today or date.today()
    if last_service is _UNSET and past_issues is None:
        return _predict_structured(asset, today=ref_date, model=model)

    # Legacy string mode (used by existing Step 12/13 unit tests)
    if asset.status in ("E-waste", "Disposed"):
        return "Replace"
    if asset.status == "Repair":
        return "Service Soon"

    res = _predict_structured(
        asset,
        today=ref_date,
        model=model,
        last_service=last_service,
        past_issues=int(past_issues or 0),
    )
    label = res["label"]
    if label == "Healthy" and last_service is not None and (ref_date - last_service).days > 180:
        return "Service Soon"
    return label


def get_asset_health_badge(asset, maintenance_logs=None, today=None):
    """Compute full prediction summary dict for Asset Detail and list tables."""
    res = predict(asset, today=today)
    if maintenance_logs:
        dated = [m.maint_date for m in maintenance_logs if m.maint_date is not None]
        if res["last_service"] is None and dated:
            res["last_service"] = max(dated)
    return res


def get_maintenance_health_counts(assets, today=None):
    """Return {'Healthy': int, 'Service Soon': int, 'Replace': int} across all assets."""
    counts = {"Healthy": 0, "Service Soon": 0, "Replace": 0}
    if not assets:
        return counts

    for asset in assets:
        res = predict(asset, today=today)
        label = res["label"]
        if label not in counts:
            # Retired (E-waste/Disposed) assets map to Replace in fleet chart totals
            label = "Replace"
        counts[label] += 1
    return counts


def get_dashboard_attention_data(assets, today=None):
    """Return summary counts and sorted 'Needs attention' suggestions for Dashboard."""
    counts = {"Healthy": 0, "Service Soon": 0, "Replace": 0}
    attention = []

    for asset in assets:
        res = predict(asset, today=today)
        if not res["predicted"]:
            continue
        label = res["label"]
        counts[label] = counts.get(label, 0) + 1
        if label in ("Service Soon", "Replace"):
            attention.append(
                {
                    "asset": asset,
                    "label": label,
                    "css_class": res["css_class"],
                    "confidence": res["confidence"],
                    "confidence_pct": res["confidence_pct"],
                    "source": res["source"],
                    "reasons": res["reasons"],
                    "primary_reason": res["reasons"][0] if res["reasons"] else "",
                }
            )

    attention.sort(
        key=lambda item: (
            0 if item["label"] == "Replace" else 1,
            -(item["confidence"] if item["confidence"] is not None else -1.0),
            item["asset"].asset_id,
        )
    )
    return counts, attention
