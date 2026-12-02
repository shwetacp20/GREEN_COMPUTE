# Green-Compute: Step-by-Step Build Guide

Lab Asset & E-waste Lifecycle Tracker (Flask + MySQL + scikit-learn + Chart.js)

This guide turns your synopsis into a working project. Follow the steps in order. Each step ends with a check so you know it works before moving on.

## Step 1: Set up your tools

1. Install Python 3.10+, MySQL 8 (or XAMPP), Git and VS Code.
2. Create the project folder and a virtual environment:

```bash
mkdir green-compute && cd green-compute
python -m venv venv
venv\Scripts\activate        # Windows
# source venv/bin/activate   # Linux/Mac
```

3. Install packages:

```bash
pip install flask flask-sqlalchemy flask-migrate flask-login pymysql cryptography pandas scikit-learn joblib reportlab python-dotenv pytest
pip freeze > requirements.txt
```

4. Create a Git repository and push it to GitHub (`git init`, commit, add remote).

Check: `python -c "import flask, sklearn; print('ok')"` prints `ok`.

## Step 2: Choose your base

Option A (faster): fork EnzoProjects/AssetTracking on GitHub, clone it, and rename it. It already has Flask, SQLAlchemy, migrations and tests.

Option B (cleaner for learning): start from scratch using the structure below. Use opsdeck, it-asset-manager and predictive\_api only as references for ideas. Check each license and credit anything you reuse.

Recommended structure:

```text
green-compute/
  app/
    __init__.py
    models.py
    routes/ (auth.py, assets.py, maintenance.py, energy.py, ewaste.py, dashboard.py)
    services/ (greengrade.py, predictor.py, energy_calc.py)
    templates/
    static/ (css, js)
  ml/ (train.py, data/, model.joblib)
  tests/
  config.py
  run.py
  .env
```

## Step 3: Create the MySQL database

```sql
CREATE DATABASE green_compute CHARACTER SET utf8mb4;
```

Put the connection string in `.env`:

```text
DATABASE_URL=mysql+pymysql://root:yourpassword@localhost/green_compute
SECRET_KEY=change-me
```

Check: you can connect with `mysql -u root -p` and see the database.

## Step 4: Define the models from your ER diagram

Your synopsis has five tables: Department, Asset, Maintenance, Energy\_Record and Disposal\_Record. Add a few extra fields so the features in your objectives actually work.

```python
# app/models.py
from flask_sqlalchemy import SQLAlchemy
from datetime import date

db = SQLAlchemy()

class Department(db.Model):
    dept_id = db.Column(db.Integer, primary_key=True)
    dept_name = db.Column(db.String(80), unique=True, nullable=False)
    assets = db.relationship('Asset', backref='department')

class Asset(db.Model):
    asset_id = db.Column(db.Integer, primary_key=True)
    asset_name = db.Column(db.String(100), nullable=False)
    type = db.Column(db.String(50))            # PC, Monitor, Router...
    specifications = db.Column(db.Text)
    purchase_date = db.Column(db.Date, default=date.today)
    expected_life_years = db.Column(db.Integer, default=5)
    rated_watts = db.Column(db.Float, default=100)
    daily_hours = db.Column(db.Float, default=6)
    status = db.Column(db.String(20), default='Active')  # Active/Repair/E-waste/Disposed
    dept_id = db.Column(db.Integer, db.ForeignKey('department.dept_id'))
    maintenance = db.relationship('Maintenance', backref='asset')
    energy = db.relationship('EnergyRecord', backref='asset')
    disposal = db.relationship('DisposalRecord', backref='asset', uselist=False)

class Maintenance(db.Model):
    maint_id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey('asset.asset_id'))
    maint_date = db.Column(db.Date)
    issue = db.Column(db.String(200))
    action_taken = db.Column(db.String(200))
    next_maint_date = db.Column(db.Date)

class EnergyRecord(db.Model):
    energy_id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey('asset.asset_id'))
    date = db.Column(db.Date)
    power_consumption = db.Column(db.Float)    # kWh
    carbon_emission = db.Column(db.Float)      # kg CO2

class DisposalRecord(db.Model):
    disp_id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey('asset.asset_id'))
    classification = db.Column(db.String(20))  # Reusable/Repairable/Recyclable
    hazard_category = db.Column(db.String(50)) # Battery, CRT, PCB, None
    storage_location = db.Column(db.String(80))
    storage_start = db.Column(db.Date)
    disposal_date = db.Column(db.Date)
    method = db.Column(db.String(50))
    recycler_name = db.Column(db.String(100))
    recycler_verified = db.Column(db.Boolean, default=False)
    status = db.Column(db.String(30), default='Stored')
```

Initialise the app and run migrations:

```bash
flask db init
flask db migrate -m "initial tables"
flask db upgrade
```

Check: the five tables appear in MySQL.

## Step 5: Build the Flask app skeleton

```python
# app/__init__.py
from flask import Flask
from flask_migrate import Migrate
from .models import db
import os
from dotenv import load_dotenv

migrate = Migrate()

def create_app():
    load_dotenv()
    app = Flask(__name__)
    app.config['SQLALCHEMY_DATABASE_URI'] = os.getenv('DATABASE_URL')
    app.config['SECRET_KEY'] = os.getenv('SECRET_KEY')
    db.init_app(app)
    migrate.init_app(app, db)
    from .routes import assets, maintenance, energy, ewaste, dashboard
    for bp in (assets.bp, maintenance.bp, energy.bp, ewaste.bp, dashboard.bp):
        app.register_blueprint(bp)
    return app
```

```python
# run.py
from app import create_app
app = create_app()
if __name__ == '__main__':
    app.run(debug=True)
```

Check: `python run.py` starts the server at http://127.0.0.1:5000.

## Step 6: Login and roles

1. Add a `User` model (name, email, password hash, role = Admin or LabStaff).
2. Use Flask-Login and `werkzeug.security` to hash passwords.
3. Protect routes with `@login_required`. Allow only Admin to delete assets or approve disposal.

Check: an unauthenticated visit to `/assets` redirects to the login page.

## Step 7: Asset registration and lifecycle (CRUD)

1. Create pages to add, list, view, edit and delete assets, with a department dropdown.
2. Show a lifecycle timeline on the asset detail page: Registered, Active, Maintenance, E-waste, Disposed. Drive it from the `status` field and related records.
3. Add search and filters by department, type and status.

Check: you can register 10 sample assets across 3 departments.

## Step 8: Maintenance log

1. Add a form to log maintenance on an asset (date, issue, action, next due date).
2. Show upcoming and overdue maintenance on the dashboard.
3. Update `asset.status` to `Repair` while work is open.

## Step 9: Energy monitoring and carbon estimate

Keep it simple and honest. You are estimating from rated power and usage hours, not measuring with hardware (state that in your report).

```python
# app/services/energy_calc.py
EMISSION_FACTOR = 0.71   # kg CO2 per kWh. Verify the current India grid factor
                         # from the Central Electricity Authority and cite it.

def daily_energy(asset):
    kwh = asset.rated_watts * asset.daily_hours / 1000
    return round(kwh, 3), round(kwh * EMISSION_FACTOR, 3)
```

1. Add a button or scheduled job that writes one `EnergyRecord` per asset per day.
2. Allow manual entry for real meter readings if the lab has a smart plug or meter.
3. Seed 60 to 90 days of data so charts look meaningful.

## Step 10: Green-Grade metric

Define a transparent 0 to 100 score and map it to grades. Example weights (tune and justify them):

```python
# app/services/greengrade.py
from datetime import date

def green_score(asset, avg_daily_kwh, dept_avg_kwh, maint_count):
    # 1) Energy efficiency (40): lower than department average is better
    ratio = avg_daily_kwh / dept_avg_kwh if dept_avg_kwh else 1
    energy = max(0, min(40, 40 * (2 - ratio) / 1.0 if ratio > 1 else 40))
    # 2) Lifespan use (30): using the asset closer to expected life is better
    age = (date.today() - asset.purchase_date).days / 365
    life = min(30, 30 * age / asset.expected_life_years)
    # 3) Maintenance burden (20): fewer repairs per year is better
    per_year = maint_count / max(age, 0.5)
    maint = max(0, 20 - 5 * per_year)
    # 4) Circularity (10): reused or repaired rather than discarded
    circ = 10 if asset.status in ('Active', 'Repair') else 5
    return round(energy + life + maint + circ, 1)

def grade(score):
    return 'A' if score >= 80 else 'B' if score >= 65 else 'C' if score >= 50 else 'D' if score >= 35 else 'E'
```

Check: write 3 unit tests with hand-computed expected values.

## Step 11: Predictive maintenance model

### 11.1 Prepare data

You need labelled history: features per asset and a label of Healthy, Service Soon or Replace. A real lab will probably have little data, so do this:

1. Export whatever real maintenance records exist.
2. Generate a larger synthetic dataset with rules plus noise (age, usage hours, days since last service, number of past issues, average temperature if available).
3. Optionally compare against a public dataset (for example UCI AI4I 2020 Predictive Maintenance).
4. State clearly in the report which data is real and which is synthetic.

### 11.2 Train

```python
# ml/train.py
import pandas as pd, joblib
from sklearn.model_selection import train_test_split
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import classification_report

df = pd.read_csv('ml/data/maintenance.csv')
X = df[['age_years', 'usage_hours', 'days_since_service', 'past_issues']]
y = df['label']   # Healthy / Service Soon / Replace

Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.2, stratify=y, random_state=42)
model = RandomForestClassifier(n_estimators=200, random_state=42).fit(Xtr, ytr)
print(classification_report(yte, model.predict(Xte)))
joblib.dump(model, 'ml/model.joblib')
```

Also try Decision Tree and SVM and compare accuracy and F1, since your literature review mentions them. Keep a results table for the report.

### 11.3 Serve predictions

```python
# app/services/predictor.py
import joblib, pandas as pd
from datetime import date

_model = joblib.load('ml/model.joblib')

def predict(asset, last_service, past_issues):
    row = pd.DataFrame([{
        'age_years': (date.today() - asset.purchase_date).days / 365,
        'usage_hours': asset.daily_hours * 365,
        'days_since_service': (date.today() - last_service).days if last_service else 999,
        'past_issues': past_issues}])
    return _model.predict(row)[0]
```

Check: the asset detail page shows a coloured badge (green, amber, red) from the prediction.

## Step 12: E-waste management module

Workflow states: Identified, Inspected, Classified (Reusable, Repairable, Recyclable), Stored, Handed to recycler, Disposed.

1. **Inspection form:** the admin marks an asset as non-functional or outdated. The system sets `status = E-waste` and creates a `DisposalRecord`.
2. **Classification:** choose Reusable (reallocate to another lab), Repairable (send back to maintenance) or Recyclable.
3. **Hazard tagging:** a dropdown of categories (battery, CRT, circuit board, mercury-containing, none). Hazardous items show a warning and special storage guidance.
4. **Storage alerts:** flag any item stored longer than a set number of days (for example 90). Check the limit against the e-waste rules that apply to your institution.
5. **Recycler register:** a table of recyclers with authorisation number and verified flag. Only verified recyclers can be selected for handover.
6. **Disposal certificate:** generate a PDF with reportlab (asset details, recycler, date, method).
7. **Reuse path:** when an item is reallocated, return it to Active and change its department.

Check: take one asset from Active to Disposed and see every state change in the log.

## Step 13: Dashboards with Chart.js

Add a `/dashboard` page and JSON endpoints, for example `/api/energy-trend`.

```html
<canvas id="energyChart"></canvas>
<script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
<script>
fetch('/api/energy-trend').then(r => r.json()).then(d => {
  new Chart(document.getElementById('energyChart'), {
    type: 'line',
    data: { labels: d.dates, datasets: [{ label: 'kWh per day', data: d.kwh }] }
  });
});
</script>
```

Suggested charts:

1. Energy and carbon trend over time.
2. Green-Grade distribution per department (bar or doughnut).
3. Maintenance status: Healthy, Service Soon and Replace counts.
4. E-waste pipeline: counts per state.
5. Summary cards: total assets, overdue maintenance, kg CO2 this month, items in storage.

## Step 14: Reports and export

Add CSV export for assets, energy and disposal logs, and a printable monthly sustainability report.

## Step 15: Testing

1. **Unit tests (pytest):** energy calculation, Green-Grade, status transitions.
2. **Model evaluation:** accuracy, precision, recall, F1 and a confusion matrix on the held-out set.
3. **Functional tests:** add, edit and delete asset; log maintenance; full e-waste flow.
4. **Role tests:** LabStaff cannot delete or approve disposal.
5. Record results in a test-case table (ID, input, expected, actual, pass or fail) for the report.

## Step 16: Deployment

1. Move secrets to environment variables and set `debug=False`.
2. Run with Gunicorn (Linux) or Waitress (Windows): `waitress-serve --port=8000 run:app`.
3. For a demo, deploy to a college server or a free host such as Render, using a hosted MySQL service.
4. Back up the database and keep the trained `model.joblib` in version control (or document how to regenerate it).

## Step 17: Suggested timeline

| Week | Work |
| --- | --- |
| 1 | Setup, models, migrations, login |
| 2 | Asset CRUD, departments, maintenance log |
| 3 | Energy records, carbon estimate, Green-Grade |
| 4 | Dataset, model training and comparison |
| 5 | Integrate prediction, alerts |
| 6 | E-waste module, recycler register, certificates |
| 7 | Dashboards, exports |
| 8 | Testing, bug fixes, deployment, report |

## Step 18: What to put in the report

1. Problem and gap from your literature review: no tool combines active-lifecycle monitoring, energy and e-waste tracking.
2. Your design diagrams (already in the synopsis) plus final screenshots.
3. The Green-Grade formula with a justification of the weights.
4. Model comparison table and confusion matrix, with an honest note on synthetic data.
5. Assumptions and limitations: energy is estimated, not metered; carbon factor source; small dataset.
6. Credits for any reference repos or datasets, with licenses.

## Quick checklist

- [ ] Environment and Git repo
- [ ] MySQL schema and migrations
- [ ] Login and roles
- [ ] Asset CRUD and lifecycle view
- [ ] Maintenance log
- [ ] Energy and carbon records
- [ ] Green-Grade score
- [ ] ML model trained, evaluated, integrated
- [ ] E-waste workflow, recycler register, certificate
- [ ] Dashboards
- [ ] Tests and report
