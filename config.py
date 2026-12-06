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
