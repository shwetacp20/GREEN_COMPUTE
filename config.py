import os
from dotenv import load_dotenv

load_dotenv()


class Config:
    """Base application configuration."""

    SECRET_KEY = os.getenv("SECRET_KEY", "change-me")
    SQLALCHEMY_DATABASE_URI = os.getenv(
        "DATABASE_URL",
        "mysql+pymysql://root:yourpassword@localhost/green_compute",
    )
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    MAX_CONTENT_LENGTH = 2 * 1024 * 1024  # 2 MB upload limit
    EWASTE_HAZARDOUS_STORAGE_LIMIT_DAYS = int(
        os.getenv("EWASTE_HAZARDOUS_STORAGE_LIMIT_DAYS", "30")
    )
    EWASTE_LOW_HAZARD_STORAGE_LIMIT_DAYS = int(
        os.getenv("EWASTE_LOW_HAZARD_STORAGE_LIMIT_DAYS", "90")
    )
    # Assumed typical values by asset type; users should check the device power label.
    TYPICAL_POWER_BY_TYPE = {
        "PC": {"rated_watts": 150.0, "daily_hours": 8.0},
        "Desktop": {"rated_watts": 150.0, "daily_hours": 8.0},
        "Laptop": {"rated_watts": 65.0, "daily_hours": 8.0},
        "Workstation": {"rated_watts": 250.0, "daily_hours": 8.0},
        "Monitor": {"rated_watts": 35.0, "daily_hours": 8.0},
        "Server": {"rated_watts": 350.0, "daily_hours": 24.0},
        "Router": {"rated_watts": 15.0, "daily_hours": 24.0},
        "Switch": {"rated_watts": 25.0, "daily_hours": 24.0},
        "Printer": {"rated_watts": 45.0, "daily_hours": 4.0},
        "UPS": {"rated_watts": 50.0, "daily_hours": 24.0},
    }
    ENERGY_HOLIDAYS = [
        d.strip() for d in os.getenv("ENERGY_HOLIDAYS", "").split(",") if d.strip()
    ]
    ENERGY_BACKFILL_MAX_DAYS = int(os.getenv("ENERGY_BACKFILL_MAX_DAYS", "30"))
    ENERGY_WEEKEND_MIN_FRACTION = float(os.getenv("ENERGY_WEEKEND_MIN_FRACTION", "0.20"))
    ENERGY_WEEKEND_MAX_FRACTION = float(os.getenv("ENERGY_WEEKEND_MAX_FRACTION", "0.40"))
    MAIL_SERVER = os.getenv("MAIL_SERVER")
    MAIL_PORT = int(os.getenv("MAIL_PORT", "587"))
    MAIL_USE_TLS = os.getenv("MAIL_USE_TLS", "true").lower() in ("1", "true", "yes")
    MAIL_USE_SSL = os.getenv("MAIL_USE_SSL", "false").lower() in ("1", "true", "yes")
    MAIL_USERNAME = os.getenv("MAIL_USERNAME")
    MAIL_PASSWORD = os.getenv("MAIL_PASSWORD")
    MAIL_DEFAULT_SENDER = os.getenv("MAIL_DEFAULT_SENDER") or os.getenv("MAIL_USERNAME")
