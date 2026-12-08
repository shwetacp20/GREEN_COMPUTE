# Scheduling Daily Energy Recording

Green-Compute provides `flask record-energy` to record one `EnergyRecord` per operational (`Active` / `Repair`) asset for the current date. It is idempotent and safe to run multiple times on the same day.

## Windows Task Scheduler

1. Open **Task Scheduler** -> **Create Basic Task** (`Green-Compute Daily Energy`).
2. Set the trigger to **Daily** (for example, `23:50`).
3. Set the action to **Start a program**:
   - **Program/script:** `C:\GREEN_COMPUTE\venv\Scripts\flask.exe`
   - **Add arguments:** `record-energy`
   - **Start in:** `C:\GREEN_COMPUTE`

## Linux / macOS (`cron`)

Add a daily cron entry running at 23:50:

```cron
50 23 * * * cd /path/to/GREEN_COMPUTE && /path/to/venv/bin/flask record-energy >> /var/log/greencompute-energy.log 2>&1
```

## Auditing & Backfilling Existing Assets

- List assets missing `EnergyRecord` rows or missing `rated_watts`/`daily_hours`:
  ```powershell
  flask energy-audit
  ```
- Optional backfill for assets with no records (marks rows `backfilled=True` and never overwrites existing records):
  ```powershell
  flask backfill-energy --days 30 --missing-only
  ```
