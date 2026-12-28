"""Generate a SYNTHETIC maintenance dataset for Green-Compute.

The labels come from rules plus noise, NOT from real failures. Say so in the report.
Run from the project root:  python ml/generate_data.py
"""
from pathlib import Path

import numpy as np
import pandas as pd


DEFAULT_DATA_PATH = Path(__file__).resolve().parent / "data" / "maintenance.csv"


def generate_maintenance_csv(output_path=DEFAULT_DATA_PATH, n=3000, seed=42):
    """Generate a synthetic maintenance CSV with injected overlap and label noise."""
    rng = np.random.default_rng(seed)

    age = rng.uniform(0.2, 9, n)                         # years since purchase
    usage = rng.uniform(800, 3500, n)                    # usage hours per year
    days_since = rng.integers(0, 500, n)                 # days since last service
    issues = rng.poisson(0.5 + age * 0.35)               # past issues logged

    # Risk score from simple rules + noise so classes overlap (as in real life)
    risk = (age / 6) * 2.0 + (usage / 3000) * 1.0 + (days_since / 365) * 1.5 + issues * 0.45
    risk += rng.normal(0, 0.9, n)

    label = np.where(risk > 5.0, "Replace", np.where(risk > 3.2, "Service Soon", "Healthy"))

    # 5 percent label noise: technicians do not always judge consistently
    flip = rng.random(n) < 0.05
    choices = np.array(["Healthy", "Service Soon", "Replace"])
    label = np.where(flip, rng.choice(choices, n), label)

    df = pd.DataFrame({
        "age_years": age.round(2),
        "usage_hours": usage.round(0),
        "days_since_service": days_since,
        "past_issues": issues,
        "label": label,
    })

    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    print(df["label"].value_counts())
    print(f"Saved {out}  (SYNTHETIC data)")
    return df


if __name__ == "__main__":
    generate_maintenance_csv()
