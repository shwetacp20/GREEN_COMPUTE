from pathlib import Path
import re
import sys

from flask import Blueprint, flash, redirect, render_template, url_for
from flask_login import login_required

from ..services.predictor import get_model_bundle, reload_model
from .auth import role_required

bp = Blueprint("models", __name__, url_prefix="/models")
RESULTS_PATH = Path(__file__).resolve().parents[2] / "docs" / "model_results.md"


def _parse_md_table(lines):
    """Parse a GitHub-flavored Markdown table into (headers, rows)."""
    cleaned = [line.strip() for line in lines if line.strip().startswith("|")]
    if len(cleaned) < 2:
        return [], []
    headers = [c.strip() for c in cleaned[0].strip("|").split("|")]
    rows = []
    for line in cleaned[2:]:
        cells = [c.strip().replace("**", "") for c in line.strip("|").split("|")]
        if cells:
            rows.append(cells)
    return headers, rows


def _load_model_results_tables():
    """Extract the model comparison table and confusion matrices from docs/model_results.md."""
    if not RESULTS_PATH.is_file():
        return {"comparison": ([], []), "matrices": []}

    text = RESULTS_PATH.read_text(encoding="utf-8")
    sections = re.split(r"(?m)^(?=## )", text)

    comp_headers, comp_rows = [], []
    matrices = []

    for sec in sections:
        if sec.startswith("## Model Comparison"):
            table_lines = [ln for ln in sec.splitlines() if ln.strip().startswith("|")]
            comp_headers, comp_rows = _parse_md_table(table_lines)
        elif sec.startswith("## Per-Model Confusion Matrices"):
            sub_sections = re.split(r"(?m)^(?=### )", sec)
            for sub in sub_sections:
                if not sub.startswith("### "):
                    continue
                sub_lines = sub.splitlines()
                model_name = sub_lines[0].replace("### ", "").strip()
                table_lines = [ln for ln in sub_lines if ln.strip().startswith("|")]
                m_headers, m_rows = _parse_md_table(table_lines)
                if m_headers and m_rows:
                    matrices.append(
                        {"name": model_name, "headers": m_headers, "rows": m_rows}
                    )

    return {"comparison": (comp_headers, comp_rows), "matrices": matrices}


@bp.route("", strict_slashes=False)
@login_required
@role_required("admin")
def index():
    """Admin-only AI Models status, metrics, confusion matrices, and retrain action."""
    bundle = get_model_bundle()
    parsed = _load_model_results_tables()
    comp_headers, comp_rows = parsed["comparison"]
    return render_template(
        "models/index.html",
        bundle=bundle,
        comp_headers=comp_headers,
        comp_rows=comp_rows,
        matrices=parsed["matrices"],
    )


@bp.route("/retrain", methods=["POST"])
@login_required
@role_required("admin")
def retrain():
    """Retrain models via train-models workflow and reload the active model bundle."""
    root_dir = str(Path(__file__).resolve().parents[2])
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)
    from ml.train import train_and_evaluate

    bundle = train_and_evaluate()
    reload_model()
    flash(
        f"Retrained {bundle['name']} on {bundle['rows']} synthetic rows and reloaded predictor.",
        "success",
    )
    return redirect(url_for("models.index"))
