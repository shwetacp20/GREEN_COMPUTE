"""E-waste workflow helpers, hazard storage guidance, and PDF disposal certificates."""

import io
from datetime import date

from flask import current_app, has_app_context
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from ..models import DisposalLog, db

STORAGE_ALERT_DAYS = 90
HAZARDOUS_STORAGE_ALERT_DAYS = 30
LOW_HAZARD_STORAGE_ALERT_DAYS = 90

WORKFLOW_STATES = [
    "Identified",
    "Inspected",
    "Classified",
    "Stored",
    "Handed to recycler",
    "Disposed",
]

CLASSIFICATIONS = ["Reusable", "Repairable", "Recyclable"]

HAZARD_CATEGORIES = [
    "Battery",
    "CRT/leaded glass",
    "Mercury lamp",
    "Circuit boards",
    "Toner/ink",
    "Low hazard",
]

LEGACY_HAZARD_ALIASES = {
    "None": "Low hazard",
    "CRT": "CRT/leaded glass",
    "Circuit Board": "Circuit boards",
    "Mercury-containing": "Mercury lamp",
}

HAZARD_GUIDANCE = {
    "Battery": (
        "Store in a cool, dry place away from other items; "
        "insulate terminals to prevent short circuits."
    ),
    "CRT/leaded glass": (
        "Lead-glass & implosion risk: store upright on padded shelving; "
        "never stack or fracture vacuum tubes."
    ),
    "Mercury lamp": (
        "Toxic mercury vapor risk: keep intact in rigid, leak-proof, labeled "
        "containers inside a ventilated storage zone."
    ),
    "Circuit boards": (
        "Heavy-metal & flame-retardant hazard: pack in sealed anti-static bins "
        "away from moisture and work areas."
    ),
    "Toner/ink": (
        "Fine particulate & spill risk: seal cartridges in leak-proof bags or boxes "
        "away from heat sources."
    ),
    "Low hazard": "Store in a dry, sheltered e-waste bay for standard sorting and recycling.",
}

HAZARD_BADGE_CLASSES = {
    "Battery": "badge-hazard-battery",
    "CRT/leaded glass": "badge-hazard-crt",
    "Mercury lamp": "badge-hazard-mercury",
    "Circuit boards": "badge-hazard-pcb",
    "Toner/ink": "badge-hazard-toner",
    "Low hazard": "badge-hazard-low",
}

# Ordered hazard classification rules: component flags take precedence over asset-type defaults.
HAZARD_RULES = [
    {
        "name": "CRT display flag",
        "flags": ("crt_display",),
        "asset_types": (),
        "hazard_category": "CRT/leaded glass",
        "handling_note": HAZARD_GUIDANCE["CRT/leaded glass"],
    },
    {
        "name": "Mercury lamp flag",
        "flags": ("has_lamp",),
        "asset_types": (),
        "hazard_category": "Mercury lamp",
        "handling_note": HAZARD_GUIDANCE["Mercury lamp"],
    },
    {
        "name": "Battery flag",
        "flags": ("has_battery",),
        "asset_types": (),
        "hazard_category": "Battery",
        "handling_note": HAZARD_GUIDANCE["Battery"],
    },
    {
        "name": "Battery-powered devices",
        "flags": (),
        "asset_types": ("ups", "laptop", "notebook", "tablet", "phone", "mobile", "battery"),
        "hazard_category": "Battery",
        "handling_note": HAZARD_GUIDANCE["Battery"],
    },
    {
        "name": "CRT monitors and terminals",
        "flags": (),
        "asset_types": ("crt",),
        "hazard_category": "CRT/leaded glass",
        "handling_note": HAZARD_GUIDANCE["CRT/leaded glass"],
    },
    {
        "name": "Lamp-based projectors",
        "flags": (),
        "asset_types": ("projector", "lamp"),
        "hazard_category": "Mercury lamp",
        "handling_note": HAZARD_GUIDANCE["Mercury lamp"],
    },
    {
        "name": "Printers and imaging devices",
        "flags": (),
        "asset_types": ("printer", "copier", "toner", "ink"),
        "hazard_category": "Toner/ink",
        "handling_note": HAZARD_GUIDANCE["Toner/ink"],
    },
    {
        "name": "Compute, networking, and flat displays",
        "flags": (),
        "asset_types": (
            "desktop",
            "pc",
            "workstation",
            "server",
            "switch",
            "router",
            "network",
            "monitor",
            "display",
            "scanner",
        ),
        "hazard_category": "Circuit boards",
        "handling_note": HAZARD_GUIDANCE["Circuit boards"],
    },
    {
        "name": "Default low-hazard peripherals",
        "flags": (),
        "asset_types": (),
        "hazard_category": "Low hazard",
        "handling_note": HAZARD_GUIDANCE["Low hazard"],
    },
]


def normalize_hazard_category(hazard_category):
    """Map legacy or blank hazard labels onto the 6 canonical categories."""
    if not hazard_category:
        return "Low hazard"
    cleaned = str(hazard_category).strip()
    if cleaned in HAZARD_CATEGORIES:
        return cleaned
    return LEGACY_HAZARD_ALIASES.get(cleaned, "Low hazard")


def is_valid_hazard_input(hazard_category):
    """Return True for canonical hazard categories and accepted legacy aliases."""
    if not hazard_category:
        return False
    cleaned = str(hazard_category).strip()
    return cleaned in HAZARD_CATEGORIES or cleaned in LEGACY_HAZARD_ALIASES


def compute_priority(hazard_category, has_battery=False, damaged_swollen=False):
    """Return 'Handle immediately' for damaged or swollen batteries, else 'Normal'."""
    normalized = normalize_hazard_category(hazard_category)
    if damaged_swollen and (has_battery or normalized == "Battery"):
        return "Handle immediately"
    return "Normal"


def suggest_hazard(
    asset_type,
    has_battery=False,
    crt_display=False,
    has_lamp=False,
    damaged_swollen=False,
):
    """Suggest a hazard category, handling note, and priority from asset type & flags."""
    flags_map = {
        "has_battery": bool(has_battery),
        "crt_display": bool(crt_display),
        "has_lamp": bool(has_lamp),
    }
    type_lower = (asset_type or "").strip().lower()

    chosen_rule = HAZARD_RULES[-1]
    for rule in HAZARD_RULES:
        if rule["flags"] and any(flags_map.get(f, False) for f in rule["flags"]):
            chosen_rule = rule
            break
        if rule["asset_types"] and any(kw in type_lower for kw in rule["asset_types"]):
            chosen_rule = rule
            break

    category = chosen_rule["hazard_category"]
    priority = compute_priority(category, has_battery=has_battery, damaged_swollen=damaged_swollen)
    return {
        "hazard_category": category,
        "handling_note": chosen_rule["handling_note"],
        "priority": priority,
    }


def is_hazardous(hazard_category):
    """Return True when the asset carries a hazard higher than Low hazard."""
    return normalize_hazard_category(hazard_category) != "Low hazard"


def get_hazard_guidance(hazard_category):
    """Return storage guidance text for the given hazard category."""
    normalized = normalize_hazard_category(hazard_category)
    return HAZARD_GUIDANCE.get(normalized, HAZARD_GUIDANCE["Low hazard"])


def get_hazard_badge_class(hazard_category):
    """Return CSS class name for the colored hazard badge."""
    normalized = normalize_hazard_category(hazard_category)
    return HAZARD_BADGE_CLASSES.get(normalized, "badge-hazard-low")


def get_storage_limit_days(hazard_category, app_config=None):
    """Return configurable storage-alert day limit (shorter for hazardous items)."""
    cfg = app_config
    if cfg is None and has_app_context():
        cfg = current_app.config
    cfg = cfg or {}
    if is_hazardous(hazard_category):
        return int(cfg.get("EWASTE_HAZARDOUS_STORAGE_LIMIT_DAYS", HAZARDOUS_STORAGE_ALERT_DAYS))
    return int(cfg.get("EWASTE_LOW_HAZARD_STORAGE_LIMIT_DAYS", LOW_HAZARD_STORAGE_ALERT_DAYS))


def days_in_storage(record, today=None):
    """Return number of days the e-waste item has been in storage, or None."""
    if not record.storage_start:
        return None
    ref_date = today or date.today()
    if record.disposal_date:
        end_date = record.disposal_date
    else:
        end_date = ref_date
    return max(0, (end_date - record.storage_start).days)


def is_storage_overdue(record, today=None, limit=None):
    """Return True if a stored item has exceeded the allowed storage duration."""
    if record.status != "Stored":
        return False
    if limit is None:
        limit = get_storage_limit_days(record.hazard_category)
    days = days_in_storage(record, today=today)
    return days is not None and days > limit


def log_state_change(record, to_state, note="", changed_by="System"):
    """Append a DisposalLog entry and update DisposalRecord.status."""
    from_state = record.status
    record.status = to_state
    db.session.add(
        DisposalLog(
            disposal_record=record,
            from_state=from_state,
            to_state=to_state,
            note=note[:250] if note else "",
            changed_by=changed_by,
        )
    )


def generate_disposal_certificate_pdf(record):
    """Generate a printable PDF disposal certificate via reportlab as BytesIO."""
    asset = record.asset
    buffer = io.BytesIO()
    pdf = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4

    # Header border
    pdf.setLineWidth(1.5)
    pdf.rect(40, 40, width - 80, height - 80)

    y = height - 85
    pdf.setFont("Helvetica-Bold", 18)
    pdf.drawCentredString(width / 2, y, "GREEN-COMPUTE E-WASTE DISPOSAL CERTIFICATE")

    y -= 24
    pdf.setFont("Helvetica", 10)
    pdf.drawCentredString(
        width / 2,
        y,
        f"Certificate ID: GC-DISP-{record.disp_id:04d}   |   Status: {record.status}",
    )

    y -= 18
    pdf.setLineWidth(0.75)
    pdf.line(60, y, width - 60, y)

    def draw_section(title, rows):
        nonlocal y
        y -= 28
        pdf.setFont("Helvetica-Bold", 12)
        pdf.drawString(65, y, title)
        y -= 16
        pdf.setFont("Helvetica", 10)
        for label, value in rows:
            pdf.setFont("Helvetica-Bold", 10)
            pdf.drawString(75, y, f"{label}:")
            pdf.setFont("Helvetica", 10)
            pdf.drawString(215, y, str(value or "—")[:75])
            y -= 16

    dept_name = asset.department.dept_name if asset and asset.department else "—"
    draw_section(
        "1. Asset Information",
        [
            ("Asset ID", f"#{asset.asset_id}" if asset else "—"),
            ("Asset Name", asset.asset_name if asset else "—"),
            ("Type", asset.type if asset else "—"),
            ("Department", dept_name),
            (
                "Purchase Date",
                asset.purchase_date.isoformat() if asset and asset.purchase_date else "—",
            ),
            ("Specifications", asset.specifications if asset else "—"),
        ],
    )

    draw_section(
        "2. Inspection & Hazard Assessment",
        [
            ("Classification", record.classification),
            ("Hazard Category", record.hazard_category or "None"),
            ("Storage Location", record.storage_location),
            (
                "Storage Start Date",
                record.storage_start.isoformat() if record.storage_start else "—",
            ),
            ("Inspection Notes", record.inspection_notes),
        ],
    )

    auth_num = record.recycler.auth_number if record.recycler else "—"
    verified_label = "Yes (Authorized)" if record.recycler_verified else "No"
    draw_section(
        "3. Authorized Recycler & Disposal Details",
        [
            ("Recycler Name", record.recycler_name),
            ("Authorisation Number", auth_num),
            ("Verified Recycler", verified_label),
            (
                "Disposal Date",
                record.disposal_date.isoformat() if record.disposal_date else "—",
            ),
            ("Disposal Method", record.method),
        ],
    )

    y -= 28
    pdf.setFont("Helvetica-Oblique", 9)
    pdf.drawString(
        65,
        y,
        "This certificate confirms the asset above completed e-waste inspection, "
        "storage tracking, verified recycler handover, and disposal.",
    )

    y -= 40
    pdf.setFont("Helvetica", 10)
    pdf.drawString(65, y, "Authorized Lab Admin Signature: __________________________")
    pdf.drawString(360, y, f"Issued: {date.today().isoformat()}")

    pdf.showPage()
    pdf.save()
    buffer.seek(0)
    return buffer
