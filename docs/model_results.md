# Predictive Maintenance Model Comparison

## Dataset Summary

- **Data source:** `synthetic` dataset in `ml/data/maintenance.csv` (rules + noise; not real failure history).
- **Rows:** 3000 (80% stratified train: 2400, 20% stratified test: 600)
- **Features:** `age_years, usage_hours, days_since_service, past_issues`
- **Trained on:** 2026-12-15 (`scikit-learn 1.9.1`)
- **Class counts:** Healthy=355, Service Soon=1331, Replace=1314

## Model Comparison (Test Set)

| Model         |   Accuracy |   Precision (Weighted) |   Recall (Weighted) |   F1-Score (Weighted) |
|---------------|------------|------------------------|---------------------|-----------------------|
| Random Forest |     0.895  |                 0.8945 |              0.895  |                0.8933 |
| Decision Tree |     0.8717 |                 0.8704 |              0.8717 |                0.8708 |
| SVM (RBF)     |     0.875  |                 0.8723 |              0.875  |                0.8717 |

**Best model saved to `ml/model.joblib`:** `Random Forest` (F1=0.8933, Accuracy=0.8950)

## Per-Model Confusion Matrices & Classification Reports

### Random Forest

| Actual \ Predicted   |   Healthy |   Service Soon |   Replace |
|----------------------|-----------|----------------|-----------|
| **Healthy**          |        49 |             12 |        10 |
| **Service Soon**     |         3 |            247 |        16 |
| **Replace**          |         4 |             18 |       241 |

```text
precision    recall  f1-score   support

     Healthy       0.88      0.69      0.77        71
Service Soon       0.89      0.93      0.91       266
     Replace       0.90      0.92      0.91       263

    accuracy                           0.90       600
   macro avg       0.89      0.85      0.86       600
weighted avg       0.89      0.90      0.89       600
```

### Decision Tree

| Actual \ Predicted   |   Healthy |   Service Soon |   Replace |
|----------------------|-----------|----------------|-----------|
| **Healthy**          |        48 |             13 |        10 |
| **Service Soon**     |         7 |            242 |        17 |
| **Replace**          |        11 |             19 |       233 |

```text
precision    recall  f1-score   support

     Healthy       0.73      0.68      0.70        71
Service Soon       0.88      0.91      0.90       266
     Replace       0.90      0.89      0.89       263

    accuracy                           0.87       600
   macro avg       0.84      0.82      0.83       600
weighted avg       0.87      0.87      0.87       600
```

### SVM (RBF)

| Actual \ Predicted   |   Healthy |   Service Soon |   Replace |
|----------------------|-----------|----------------|-----------|
| **Healthy**          |        42 |             19 |        10 |
| **Service Soon**     |         5 |            240 |        21 |
| **Replace**          |         6 |             14 |       243 |

```text
precision    recall  f1-score   support

     Healthy       0.79      0.59      0.68        71
Service Soon       0.88      0.90      0.89       266
     Replace       0.89      0.92      0.91       263

    accuracy                           0.88       600
   macro avg       0.85      0.81      0.82       600
weighted avg       0.87      0.88      0.87       600
```
