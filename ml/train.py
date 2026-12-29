"""Train and compare maintenance-risk models. Run from the project root:
    python ml/generate_data.py
    python ml/train.py
Outputs: ml/model.joblib, docs/model_results.md
"""

import datetime
from pathlib import Path
import sys
import warnings

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    precision_recall_fscore_support,
)
from sklearn.model_selection import StratifiedKFold, cross_val_score, train_test_split
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC
from sklearn.tree import DecisionTreeClassifier

warnings.filterwarnings("ignore", category=FutureWarning)

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from ml.generate_data import generate_maintenance_csv

DATA_PATH = ROOT_DIR / "ml" / "data" / "maintenance.csv"
MODEL_PATH = ROOT_DIR / "ml" / "model.joblib"
RESULTS_PATH = ROOT_DIR / "docs" / "model_results.md"

FEATURES = ["age_years", "usage_hours", "days_since_service", "past_issues"]
CLASSES = ["Healthy", "Service Soon", "Replace"]


def _metrics(true, pred):
    """Compute accuracy and macro-averaged precision, recall, and F1."""
    precision, recall, f1, _ = precision_recall_fscore_support(
        true, pred, average="macro", zero_division=0
    )
    return (
        float(accuracy_score(true, pred)),
        float(precision),
        float(recall),
        float(f1),
    )


def _format_confusion_matrix_md(cm):
    """Format a confusion matrix DataFrame as a GitHub-flavored Markdown table."""
    return pd.DataFrame(
        cm,
        index=[f"**{label}**" for label in CLASSES],
        columns=CLASSES,
    ).rename_axis("Actual \\ Predicted").to_markdown()


def train_and_evaluate(
    data_path=DATA_PATH,
    model_path=MODEL_PATH,
    results_path=RESULTS_PATH,
    test_size=0.2,
    random_state=42,
    n_splits=5,
):
    """Train and compare maintenance models, save the best bundle, and write report.

    Uses `data_path` if it exists; otherwise generates synthetic data there first.
    Selects the best trained classifier by macro F1, saves the model bundle dict to
    `model_path`, and writes the Markdown report to `results_path`.
    """
    csv_path = Path(data_path)
    if csv_path.is_file():
        df = pd.read_csv(csv_path)
    else:
        df = generate_maintenance_csv(output_path=csv_path)

    X = df[FEATURES]
    y = df["label"]
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=test_size, stratify=y, random_state=random_state
    )

    models = {
        "Random Forest": RandomForestClassifier(
            n_estimators=200, max_depth=8, random_state=random_state
        ),
        "Decision Tree": DecisionTreeClassifier(
            max_depth=5, random_state=random_state
        ),
        "SVM (RBF)": make_pipeline(
            StandardScaler(), SVC(probability=True, random_state=random_state)
        ),
        "Logistic Regression": make_pipeline(
            StandardScaler(), LogisticRegression(max_iter=1000)
        ),
    }

    # Rule baseline: what the app does without a model (no service in 180+ days -> Service Soon)
    rule_pred = np.where(X_test["days_since_service"] > 180, "Service Soon", "Healthy")

    rows = []
    fitted = {}
    reports = {}
    matrices = {}

    min_class_count = int(y_train.value_counts().min())
    effective_splits = max(2, min(n_splits, min_class_count))
    cv = StratifiedKFold(effective_splits, shuffle=True, random_state=random_state)

    for name, estimator in models.items():
        cv_scores = cross_val_score(estimator, X_train, y_train, cv=cv, scoring="f1_macro")
        estimator.fit(X_train, y_train)
        pred = estimator.predict(X_test)
        fitted[name] = (estimator, pred)
        reports[name] = classification_report(y_test, pred, labels=CLASSES, zero_division=0)
        matrices[name] = confusion_matrix(y_test, pred, labels=CLASSES)
        acc, prec, rec, f1 = _metrics(y_test, pred)
        rows.append((name, acc, prec, rec, f1, float(cv_scores.mean()), float(cv_scores.std())))

    acc, prec, rec, f1 = _metrics(y_test, rule_pred)
    rows.append(("Rule baseline (180 days)", acc, prec, rec, f1, float("nan"), float("nan")))

    res = pd.DataFrame(
        rows,
        columns=[
            "Model",
            "Accuracy",
            "Precision",
            "Recall",
            "F1",
            "CV F1 mean",
            "CV F1 std",
        ],
    )
    best_row = res[res["Model"].isin(models)].sort_values(
        ["F1", "Accuracy"], ascending=False
    ).iloc[0]
    best_name = str(best_row["Model"])
    best_f1 = float(best_row["F1"])
    best_acc = float(best_row["Accuracy"])
    best_model, _best_pred = fitted[best_name]

    trained_on = str(datetime.date.today())
    bundle = {
        "model": best_model,
        "features": list(FEATURES),
        "classes": [str(c) for c in best_model.classes_],
        "trained_on": trained_on,
        "rows": int(len(df)),
        "sklearn": sklearn.__version__,
        "name": best_name,
        "data": "synthetic",
    }

    out_model = Path(model_path)
    out_model.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(bundle, out_model)

    dist = df["label"].value_counts().to_dict()
    class_summary = ", ".join(f"{cls}={dist.get(cls, 0)}" for cls in CLASSES)
    md = [
        "# Predictive Maintenance Model Comparison",
        "",
        "## Dataset Summary",
        "",
        f"- **Data source:** `synthetic` dataset in `{csv_path.as_posix()}` (rules + noise; not real failure history).",
        f"- **Rows:** {len(df)} (stratified split: {len(X_train)} train / {len(X_test)} test; {effective_splits}-fold CV on train set)",
        f"- **Features:** `{', '.join(FEATURES)}`",
        f"- **Trained on:** {trained_on} (`scikit-learn {sklearn.__version__}`)",
        f"- **Metrics:** macro-averaged precision, recall, and F1",
        f"- **Class counts:** {class_summary}",
        "",
        "## Model Comparison (Test Set)",
        "",
        res.round(4).to_markdown(index=False),
        "",
        f"**Best model saved to `{out_model.as_posix()}`:** `{best_name}` (Macro F1={best_f1:.4f}, Accuracy={best_acc:.4f})",
        "",
        "## Per-Model Confusion Matrices & Classification Reports",
        "",
    ]

    for name in models:
        md.extend(
            [
                f"### {name}",
                "",
                _format_confusion_matrix_md(matrices[name]),
                "",
                "```text",
                reports[name].strip(),
                "```",
                "",
            ]
        )

    if hasattr(best_model, "feature_importances_"):
        imp = pd.Series(best_model.feature_importances_, index=FEATURES).sort_values(
            ascending=False
        )
        md.extend(
            [
                "## Feature Importance",
                "",
                imp.round(4).to_frame("importance").to_markdown(),
                "",
            ]
        )

    md.extend(
        [
            "## Limitation",
            "",
            "Labels were generated from rules plus noise (synthetic data), not real hardware failures, "
            "so these scores verify the pipeline works rather than predicting real-world failure accuracy.",
            "",
        ]
    )

    out_results = Path(results_path)
    out_results.parent.mkdir(parents=True, exist_ok=True)
    out_results.write_text("\n".join(md), encoding="utf-8")

    print(res.round(3).to_string(index=False))
    print("\nBest:", best_name)
    print(pd.DataFrame(matrices[best_name], index=CLASSES, columns=CLASSES))
    return bundle


if __name__ == "__main__":
    train_and_evaluate()
