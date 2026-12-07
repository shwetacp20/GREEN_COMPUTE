"""Maintenance health predictor with safe ML model loading and rule-based fallback."""

from datetime import date
from pathlib import Path

import joblib
import pandas as pd
from sqlalchemy import func

from ..models import Maintenance, db

DEFAULT_MODEL_PATH = Path(__file__).resolve().parents[2] / "ml" / "model.joblib"
_VALID_LABELS = {"Healthy", "Service Soon", "Replace"}


def _load_model(model_path=DEFAULT_MODEL_PATH):
    """Load a trained joblib model if present and valid; return None otherwise."""
    path = Path(model_path)
    if not path.is_file():
        return None
    try:
        return joblib.load(path)
    except Exception:
        return None


_model = _load_model()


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


def predict(asset, last_service, past_issues=0, today=None, model=None):
    """Predict maintenance health, falling back to rules if ml/model.joblib is absent."""
    ref_date = today or date.today()
    if asset.status in ("E-waste", "Disposed"):
        return "Replace"
    if asset.status == "Repair":
        return "Service Soon"

    active_model = model if model is not None else _model

    if active_model is not None:
        try:
            age_years = (
                max(0.0, (ref_date - asset.purchase_date).days / 365.0)
                if asset.purchase_date
                else 0.0
            )
            days_since_service = (
                max(0, (ref_date - last_service).days) if last_service else 999
            )
            row = pd.DataFrame(
                [
                    {
                        "age_years": age_years,
                        "usage_hours": (asset.daily_hours or 0.0) * 365.0,
                        "days_since_service": days_since_service,
                        "past_issues": past_issues,
                    }
                ]
            )
            label = str(active_model.predict(row)[0])
            if label in _VALID_LABELS:
                if (
                    label == "Healthy"
                    and last_service is not None
                    and (ref_date - last_service).days > 180
                ):
                    return "Service Soon"
                return label
        except Exception:
            pass

    return rule_based_predict(asset, last_service, past_issues=past_issues, today=ref_date)


def get_asset_health_badge(asset, maintenance_logs, today=None):
    """Compute prediction label and CSS badge class for the asset detail page."""
    dated_logs = [m.maint_date for m in maintenance_logs if m.maint_date is not None]
    last_service = max(dated_logs) if dated_logs else None
    label = predict(asset, last_service, past_issues=len(maintenance_logs), today=today)
    css_map = {
        "Healthy": "badge-active",
        "Service Soon": "badge-repair",
        "Replace": "badge-ewaste",
    }
    return {
        "label": label,
        "css_class": css_map[label],
        "last_service": last_service,
        "source": "ML model" if _model is not None else "Rule-based",
    }


def get_maintenance_health_counts(assets, today=None):
    """Return {'Healthy': int, 'Service Soon': int, 'Replace': int} across assets."""
    counts = {"Healthy": 0, "Service Soon": 0, "Replace": 0}
    if not assets:
        return counts

    maint_stats = (
        db.session.query(
            Maintenance.asset_id,
            func.max(Maintenance.maint_date),
            func.count(Maintenance.maint_id),
        )
        .group_by(Maintenance.asset_id)
        .all()
    )
    stats_map = {aid: (last_dt, int(cnt)) for aid, last_dt, cnt in maint_stats}

    for asset in assets:
        last_dt, cnt = stats_map.get(asset.asset_id, (None, 0))
        label = predict(asset, last_dt, past_issues=cnt, today=today)
        counts[label] = counts.get(label, 0) + 1

    return counts
