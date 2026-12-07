"""Generate synthetic maintenance data, train/compare 3 models, and save the best model."""

from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
    precision_score,
    recall_score,
)
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVC
from sklearn.tree import DecisionTreeClassifier

ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT_DIR / "ml" / "data" / "maintenance.csv"
MODEL_PATH = ROOT_DIR / "ml" / "model.joblib"
RESULTS_PATH = ROOT_DIR / "docs" / "model_results.md"
LABELS = ["Healthy", "Service Soon", "Replace"]
FEATURES = ["age_years", "usage_hours", "days_since_service", "past_issues"]


def generate_synthetic_dataset(n_rows=3000, seed=42):
    """Generate a noisy synthetic maintenance dataset of ~3000 rows."""
    rng = np.random.default_rng(seed)

    age_years = np.round(rng.uniform(0.1, 8.5, size=n_rows), 2)
    usage_hours = np.round(rng.uniform(0.0, 3650.0, size=n_rows), 1)
    days_since_service = rng.integers(1, 501, size=n_rows)
    past_issues = rng.choice(
        [0, 1, 2, 3, 4, 5, 6, 7],
        size=n_rows,
        p=[0.26, 0.24, 0.18, 0.12, 0.08, 0.06, 0.04, 0.02],
    )

    labels = []
    for age, usage, days, issues in zip(age_years, usage_hours, days_since_service, past_issues):
        # Mild jitter around decision thresholds + label noise below
        eff_age = age + rng.normal(0.0, 0.20)
        eff_days = days + rng.normal(0.0, 6.0)

        if eff_age >= 5.5 or issues >= 5 or (eff_age >= 4.5 and issues >= 3 and usage >= 2400):
            base = "Replace"
        elif eff_days > 180 or issues >= 2 or (eff_age >= 3.2 and usage >= 2200):
            base = "Service Soon"
        else:
            base = "Healthy"

        # Inject ~7% label noise so classes are not perfectly separable
        if rng.random() < 0.07:
            other = [lbl for lbl in LABELS if lbl != base]
            base = str(rng.choice(other))
        labels.append(base)

    df = pd.DataFrame(
        {
            "age_years": age_years,
            "usage_hours": usage_hours,
            "days_since_service": days_since_service,
            "past_issues": past_issues,
            "label": labels,
        }
    )
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(DATA_PATH, index=False)
    return df


def format_confusion_matrix_md(cm):
    """Format a 3x3 confusion matrix as a Markdown table."""
    header = "| Actual \\ Predicted | " + " | ".join(LABELS) + " |"
    sep = "| --- | " + " | ".join("---:" for _ in LABELS) + " |"
    rows = [header, sep]
    for i, actual_lbl in enumerate(LABELS):
        vals = " | ".join(str(int(cm[i, j])) for j in range(len(LABELS)))
        rows.append(f"| **{actual_lbl}** | {vals} |")
    return "\n".join(rows)


def train_and_evaluate():
    """Train Random Forest, Decision Tree, and SVM, save results & best model."""
    df = generate_synthetic_dataset(n_rows=3000, seed=42)
    X = df[FEATURES]
    y = df["label"]

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, stratify=y, random_state=42
    )

    candidates = {
        "Random Forest": RandomForestClassifier(n_estimators=200, random_state=42),
        "Decision Tree": DecisionTreeClassifier(max_depth=8, random_state=42),
        "SVM (RBF)": Pipeline(
            [
                ("scaler", StandardScaler()),
                ("svm", SVC(kernel="rbf", C=1.5, random_state=42)),
            ]
        ),
    }

    results = []
    best_name = None
    best_model = None
    best_score = (-1.0, -1.0)

    for name, estimator in candidates.items():
        estimator.fit(X_train, y_train)
        preds = estimator.predict(X_test)
        acc = accuracy_score(y_test, preds)
        prec = precision_score(y_test, preds, average="weighted", zero_division=0)
        rec = recall_score(y_test, preds, average="weighted", zero_division=0)
        f1 = f1_score(y_test, preds, average="weighted", zero_division=0)
        cm = confusion_matrix(y_test, preds, labels=LABELS)
        report = classification_report(y_test, preds, labels=LABELS, zero_division=0)

        results.append(
            {
                "name": name,
                "accuracy": acc,
                "precision": prec,
                "recall": rec,
                "f1": f1,
                "cm": cm,
                "report": report,
            }
        )
        if (f1, acc) > best_score:
            best_score = (f1, acc)
            best_name = name
            best_model = estimator

    MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(best_model, MODEL_PATH)

    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    dist = df["label"].value_counts().to_dict()
    lines = [
        "# Predictive Maintenance Model Comparison",
        "",
        "## Dataset Summary",
        "",
        "- **Data source:** 100% synthetic dataset generated in `ml/data/maintenance.csv` with threshold jitter and ~7% label noise (no real lab logs were mixed into the training CSV).",
        f"- **Rows:** {len(df)} (80% stratified train: {len(X_train)}, 20% stratified test: {len(X_test)})",
        f"- **Features:** `{', '.join(FEATURES)}`",
        f"- **Class counts:** Healthy={dist.get('Healthy', 0)}, Service Soon={dist.get('Service Soon', 0)}, Replace={dist.get('Replace', 0)}",
        "",
        "## Model Comparison (Test Set)",
        "",
        "| Model | Accuracy | Precision (Weighted) | Recall (Weighted) | F1-Score (Weighted) |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for r in results:
        lines.append(
            f"| {r['name']} | {r['accuracy']:.4f} | {r['precision']:.4f} | {r['recall']:.4f} | {r['f1']:.4f} |"
        )

    lines.extend(
        [
            "",
            f"**Best model saved to `ml/model.joblib`:** `{best_name}` (F1={best_score[0]:.4f}, Accuracy={best_score[1]:.4f})",
            "",
            "## Per-Model Confusion Matrices & Classification Reports",
            "",
        ]
    )

    for r in results:
        lines.extend(
            [
                f"### {r['name']}",
                "",
                format_confusion_matrix_md(r["cm"]),
                "",
                "```text",
                r["report"].strip(),
                "```",
                "",
            ]
        )

    RESULTS_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"Saved {len(df)} rows to {DATA_PATH}")
    print(f"Best model: {best_name} (F1={best_score[0]:.4f}, Acc={best_score[1]:.4f}) -> {MODEL_PATH}")
    print(f"Results written to {RESULTS_PATH}")


if __name__ == "__main__":
    train_and_evaluate()
