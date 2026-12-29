from datetime import date, datetime, timezone
from flask_login import UserMixin
from flask_sqlalchemy import SQLAlchemy
from werkzeug.security import check_password_hash, generate_password_hash

db = SQLAlchemy()


VALID_ROLES = ("admin", "lab_assistant")


class User(UserMixin, db.Model):
    """Application user with role-based access ('admin' or 'lab_assistant')."""

    user_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), unique=True, nullable=False)
    password_hash = db.Column(db.String(256), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="lab_assistant")
    active = db.Column(db.Boolean, nullable=False, default=True)

    def get_id(self):
        """Return the string identifier expected by Flask-Login."""
        return str(self.user_id)

    @property
    def is_active(self):
        """Return True only when the user account is active."""
        return bool(self.active)

    def set_password(self, password):
        """Hash and store the user's password."""
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        """Verify a plaintext password against the stored hash."""
        return check_password_hash(self.password_hash, password)

    @property
    def is_admin(self):
        """Return True if the user has the admin role."""
        return self.role == "admin"


class Department(db.Model):
    """Lab or organizational department owning IT assets."""

    dept_id = db.Column(db.Integer, primary_key=True)
    dept_name = db.Column(db.String(80), unique=True, nullable=False)
    assets = db.relationship("Asset", backref="department")


class Asset(db.Model):
    """Tracked computing or networking hardware asset."""

    asset_id = db.Column(db.Integer, primary_key=True)
    asset_name = db.Column(db.String(100), nullable=False)
    type = db.Column(db.String(50))  # PC, Monitor, Router...
    specifications = db.Column(db.Text)
    purchase_date = db.Column(db.Date, default=date.today)
    expected_life_years = db.Column(db.Integer, default=5)
    rated_watts = db.Column(db.Float, nullable=True)
    daily_hours = db.Column(db.Float, nullable=True)
    status = db.Column(db.String(20), default="Active")  # Active/Repair/E-waste/Disposed
    host_name = db.Column(db.String(100), nullable=True)
    os = db.Column(db.String(80), nullable=True)
    processor = db.Column(db.String(100), nullable=True)
    ram_gb = db.Column(db.Integer, nullable=True)
    storage = db.Column(db.String(80), nullable=True)
    image_filename = db.Column(db.String(255), nullable=True)
    dept_id = db.Column(db.Integer, db.ForeignKey("department.dept_id"))
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    created_by = db.Column(db.Integer, db.ForeignKey("user.user_id"))
    updated_by = db.Column(db.Integer, db.ForeignKey("user.user_id"))

    creator = db.relationship("User", foreign_keys=[created_by])
    updater = db.relationship("User", foreign_keys=[updated_by])

    maintenance = db.relationship(
        "Maintenance", backref="asset", cascade="all, delete-orphan"
    )
    energy = db.relationship(
        "EnergyRecord", backref="asset", cascade="all, delete-orphan"
    )
    disposal = db.relationship(
        "DisposalRecord", backref="asset", uselist=False, cascade="all, delete-orphan"
    )


class Maintenance(db.Model):
    """Maintenance and repair history for an asset."""

    maint_id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey("asset.asset_id"))
    maint_date = db.Column(db.Date)
    issue = db.Column(db.String(200))
    action_taken = db.Column(db.String(200))
    next_maint_date = db.Column(db.Date)
    status = db.Column(db.String(20), nullable=False, default="Open")  # Open or Completed
    created_by = db.Column(db.Integer, db.ForeignKey("user.user_id"))
    updated_by = db.Column(db.Integer, db.ForeignKey("user.user_id"))

    creator = db.relationship("User", foreign_keys=[created_by])
    updater = db.relationship("User", foreign_keys=[updated_by])


class EnergyRecord(db.Model):
    """Daily energy consumption and estimated carbon emissions for an asset."""

    energy_id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey("asset.asset_id"))
    date = db.Column(db.Date)
    power_consumption = db.Column(db.Float)  # kWh
    carbon_emission = db.Column(db.Float)  # kg CO2
    source = db.Column(db.String(20), nullable=False, default="estimated")
    emission_factor_used = db.Column(db.Float, nullable=True)
    backfilled = db.Column(db.Boolean, nullable=False, default=False)


class AppSetting(db.Model):
    """Admin-managed system settings including grid emission factor."""

    setting_id = db.Column(db.Integer, primary_key=True)
    emission_factor = db.Column(db.Float, nullable=False, default=0.71)
    factor_source = db.Column(
        db.String(150),
        nullable=False,
        default="Placeholder (replace with the official CEA value)",
    )
    factor_year = db.Column(db.Integer, nullable=False, default=2024)
    is_placeholder = db.Column(db.Boolean, nullable=False, default=True)
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )


class LabClosure(db.Model):
    """Scheduled lab closure period (exam, vacation, holiday, maintenance)."""

    __tablename__ = "lab_closure"

    id = db.Column(db.Integer, primary_key=True)
    department_id = db.Column(
        db.Integer, db.ForeignKey("department.dept_id"), nullable=True
    )
    start_date = db.Column(db.Date, nullable=False)
    end_date = db.Column(db.Date, nullable=False)
    reason = db.Column(db.String(80), nullable=False)
    usage_level = db.Column(db.String(20), nullable=False, default="off")
    idle_fraction = db.Column(db.Float, nullable=False, default=0.3)
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )

    department = db.relationship("Department", backref="closures")


class Recycler(db.Model):
    """Authorized e-waste recycler register."""

    recycler_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), unique=True, nullable=False)
    auth_number = db.Column(db.String(80), unique=True, nullable=False)
    verified = db.Column(db.Boolean, nullable=False, default=False)
    contact_info = db.Column(db.String(150))
    authorized_hazards = db.Column(db.String(255), nullable=False, default="")

    disposals = db.relationship("DisposalRecord", backref="recycler")

    def get_authorized_hazards(self):
        """Return list of normalized hazard categories this recycler is authorized for."""
        from .services.ewaste_service import normalize_hazard_category

        if not self.authorized_hazards:
            return []
        return [
            normalize_hazard_category(item)
            for item in self.authorized_hazards.split(",")
            if item.strip()
        ]

    def is_authorized_for(self, hazard_category):
        """Return True if this recycler is authorized to handle the given hazard."""
        from .services.ewaste_service import normalize_hazard_category

        return normalize_hazard_category(hazard_category) in self.get_authorized_hazards()


class DisposalRecord(db.Model):
    """E-waste classification, storage, and disposal tracking for an asset."""

    disp_id = db.Column(db.Integer, primary_key=True)
    asset_id = db.Column(db.Integer, db.ForeignKey("asset.asset_id"))
    recycler_id = db.Column(db.Integer, db.ForeignKey("recycler.recycler_id"))
    classification = db.Column(db.String(20))  # Reusable/Repairable/Recyclable
    hazard_category = db.Column(db.String(50), default="Low hazard")
    has_battery = db.Column(db.Boolean, nullable=False, default=False)
    crt_display = db.Column(db.Boolean, nullable=False, default=False)
    has_lamp = db.Column(db.Boolean, nullable=False, default=False)
    damaged_swollen = db.Column(db.Boolean, nullable=False, default=False)
    priority = db.Column(db.String(30), nullable=False, default="Normal")
    inspection_notes = db.Column(db.String(250))
    storage_location = db.Column(db.String(80))
    storage_start = db.Column(db.Date)
    disposal_date = db.Column(db.Date)
    method = db.Column(db.String(50))
    recycler_name = db.Column(db.String(100))
    recycler_verified = db.Column(db.Boolean, default=False)
    status = db.Column(db.String(30), default="Identified")
    created_by = db.Column(db.Integer, db.ForeignKey("user.user_id"))
    updated_by = db.Column(db.Integer, db.ForeignKey("user.user_id"))

    creator = db.relationship("User", foreign_keys=[created_by])
    updater = db.relationship("User", foreign_keys=[updated_by])

    logs = db.relationship(
        "DisposalLog",
        backref="disposal_record",
        cascade="all, delete-orphan",
        order_by="DisposalLog.log_id.asc()",
    )

    @property
    def handling_note(self):
        """Return the short handling note for this record's hazard category."""
        from .services.ewaste_service import get_hazard_guidance

        return get_hazard_guidance(self.hazard_category)

    @property
    def hazard_badge_css(self):
        """Return the CSS class for this record's colored hazard badge."""
        from .services.ewaste_service import get_hazard_badge_class

        return get_hazard_badge_class(self.hazard_category)


class DisposalLog(db.Model):
    """Audit log recording every state transition in the e-waste workflow."""

    log_id = db.Column(db.Integer, primary_key=True)
    disp_id = db.Column(
        db.Integer, db.ForeignKey("disposal_record.disp_id"), nullable=False
    )
    from_state = db.Column(db.String(40))
    to_state = db.Column(db.String(40), nullable=False)
    note = db.Column(db.String(250))
    changed_by = db.Column(db.String(100))
    changed_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )
