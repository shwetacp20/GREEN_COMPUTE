"""E-waste workflow helpers, hazard storage guidance, and PDF disposal certificates."""

import io
from datetime import date

from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

from ..models import DisposalLog, db

STORAGE_ALERT_DAYS = 90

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
    "None",
    "Battery",
    "CRT",
    "Circuit Board",
    "Mercury-containing",
]

HAZARD_GUIDANCE = {
    "Battery": (
        "Fire & chemical leak risk: store in a cool, dry, fire-resistant cabinet; "
        "insulate or tape terminals to prevent short circuits."
    ),
    "CRT": (
        "Lead-glass & implosion risk: store upright on padded shelving; "
        "never stack or fracture vacuum tubes."
    ),
    "Circuit Board": (
        "Heavy-metal & flame-retardant hazard: pack in sealed anti-static bins "
        "away from moisture and food/work areas."
    ),
    "Mercury-containing": (
        "Toxic mercury vapor risk: keep intact in rigid, leak-proof, labeled "
        "containers inside a ventilated storage zone."
    ),
    "None": "No special hazardous materials tagged; store in a dry, sheltered e-waste bay.",
}


def is_hazardous(hazard_category):
    """Return True when the asset carries a non-None hazard tag."""
    return bool(hazard_category and hazard_category != "None")


def get_hazard_guidance(hazard_category):
    """Return storage guidance text for the given hazard category."""
    return HAZARD_GUIDANCE.get(hazard_category or "None", HAZARD_GUIDANCE["None"])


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


def is_storage_overdue(record, today=None, limit=STORAGE_ALERT_DAYS):
    """Return True if a stored item has exceeded the allowed storage duration."""
    if record.status != "Stored":
        return False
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
