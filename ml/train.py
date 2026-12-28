"""Train and compare maintenance-risk models. Run from the project root:
    python ml/generate_data.py
    python ml/train.py
Outputs: ml/model.joblib, docs/model_results.md
"""
import json, os, datetime
import joblib, numpy as np, pandas as pd
from sklearn.model_selection import train_test_split, cross_val_score, StratifiedKFold
from sklearn.ensemble import RandomForestClassifier
from sklearn.tree import DecisionTreeClassifier
from sklearn.svm import SVC
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.metrics import (accuracy_score, precision_recall_fscore_support,
                             confusion_matrix, classification_report)
import sklearn, warnings
warnings.filterwarnings("ignore", category=FutureWarning)

FEATURES = ["age_years", "usage_hours", "days_since_service", "past_issues"]
CLASSES = ["Healthy", "Service Soon", "Replace"]

df = pd.read_csv("ml/data/maintenance.csv")
X, y = df[FEATURES], df["label"]
Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.2, stratify=y, random_state=42)

models = {
    "Random Forest": RandomForestClassifier(n_estimators=200, max_depth=8, random_state=42),
    "Decision Tree": DecisionTreeClassifier(max_depth=5, random_state=42),
    "SVM (RBF)": make_pipeline(StandardScaler(), SVC(probability=True, random_state=42)),
    "Logistic Regression": make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000)),
}

# Rule baseline: what the app does without a model (no service in 180+ days -> Service Soon)
rule_pred = np.where(Xte["days_since_service"] > 180, "Service Soon", "Healthy")

def metrics(true, pred):
    p, r, f, _ = precision_recall_fscore_support(true, pred, average="macro", zero_division=0)
    return accuracy_score(true, pred), p, r, f

rows, fitted = [], {}
cv = StratifiedKFold(5, shuffle=True, random_state=42)
for name, m in models.items():
    cvs = cross_val_score(m, Xtr, ytr, cv=cv, scoring="f1_macro")
    m.fit(Xtr, ytr); pred = m.predict(Xte); fitted[name] = (m, pred)
    a, p, r, f = metrics(yte, pred)
    rows.append((name, a, p, r, f, cvs.mean(), cvs.std()))
a, p, r, f = metrics(yte, rule_pred)
rows.append(("Rule baseline (180 days)", a, p, r, f, float("nan"), float("nan")))

res = pd.DataFrame(rows, columns=["Model", "Accuracy", "Precision", "Recall", "F1", "CV F1 mean", "CV F1 std"])
best_name = res[res.Model.isin(models)].sort_values("F1", ascending=False).iloc[0].Model
best, best_pred = fitted[best_name]

os.makedirs("docs", exist_ok=True)
joblib.dump({"model": best, "features": FEATURES, "classes": list(best.classes_),
             "trained_on": str(datetime.date.today()), "rows": int(len(df)),
             "sklearn": sklearn.__version__, "name": best_name, "data": "synthetic"},
            "ml/model.joblib")

cm = confusion_matrix(yte, best_pred, labels=CLASSES)
md = ["# Model results (SYNTHETIC training data)\n",
      f"Trained {datetime.date.today()} on {len(df)} rows; 80/20 stratified split; "
      "macro-averaged precision, recall and F1; 5-fold CV on the training part.\n",
      res.round(3).to_markdown(index=False), f"\n**Best model:** {best_name}\n",
      "## Confusion matrix (rows = true, columns = predicted)\n",
      pd.DataFrame(cm, index=CLASSES, columns=CLASSES).to_markdown(),
      "\n## Per-class report\n", "```\n" + classification_report(yte, best_pred, zero_division=0) + "```\n"]
if hasattr(best, "feature_importances_"):
    imp = pd.Series(best.feature_importances_, index=FEATURES).sort_values(ascending=False)
    md += ["## Feature importance\n", imp.round(3).to_frame("importance").to_markdown(), "\n"]
md.append("**Limitation:** labels were generated from rules plus noise, not real failures, so these "
          "scores show the pipeline works, not accuracy on real hardware failures.\n")
open("docs/model_results.md", "w", encoding="utf8").write("\n".join(md))
print(res.round(3).to_string(index=False)); print("\nBest:", best_name)
print(pd.DataFrame(cm, index=CLASSES, columns=CLASSES))