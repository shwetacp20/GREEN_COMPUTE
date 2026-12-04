# 🌱 Green-Compute

> 🚧 **Status: Work in Progress (Active Development)**  
> This project is currently in the building phase. Features, database schemas, and ML models are actively being developed and refined.

**Green-Compute** is a campus computer lab asset management, predictive maintenance, energy monitoring, and e-waste lifecycle tracking system designed to help educational institutions reduce their carbon footprint and optimize hardware longevity.

---

## ✨ Key Features (Planned & In Progress)

- **🖥️ Campus Asset Tracking:** Centralized inventory management for lab computers, peripherals, and networking hardware with lifecycle status tracking.
- **🔧 Predictive Maintenance:** Machine learning models (`ml/`) to forecast hardware degradation and schedule proactive maintenance before failure.
- **⚡ Energy Monitoring:** Track power consumption across campus labs and estimate carbon emission reductions.
- **♻️ E-Waste Management:** End-of-life tracking and sustainable disposal workflows for retired IT equipment.
- **🔐 Role-Based Access Control (RBAC):** Secure authentication and role-specific dashboards for administrators, lab technicians, and staff.

---

## 🛠️ Tech Stack

- **Backend:** Python, Flask, SQLAlchemy, Flask-Migrate (Alembic)
- **Database:** MySQL / Relational SQL
- **Machine Learning:** scikit-learn, Pandas, NumPy
- **Frontend:** HTML5, CSS3, Jinja2 Templates
- **Testing:** Pytest

---

## 📂 Project Structure

```text
GREEN_COMPUTE/
├── app/                # Core Flask application (routes, models, templates)
├── migrations/         # Alembic database migration scripts
├── ml/                 # Predictive maintenance & carbon estimation ML models
├── static/img/         # Static assets and images
├── tests/              # Pytest unit and integration test suite
├── config.py           # Application and environment configuration
├── pytest.ini          # Pytest configuration
├── requirements.txt    # Python dependencies
├── run.py              # Application entry point
└── seed.py             # Database seeding script for initial/dummy data
