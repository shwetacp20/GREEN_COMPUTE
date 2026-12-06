from datetime import date, timedelta

from app import create_app
from app.models import (
    Asset,
    Department,
    DisposalLog,
    DisposalRecord,
    EnergyRecord,
    Maintenance,
    Recycler,
    User,
    db,
)
from app.services.energy_calc import seed_energy_history

DEPARTMENTS = [
    "Computer Science Lab",
    "Networking & IoT Lab",
    "Electronics & Hardware Lab",
]


def _sample_assets(today):
    """Return 15 sample asset definitions across 3 departments."""
    return [
        # Computer Science Lab (5 assets)
        {
            "asset_name": "CS-WS-01",
            "type": "Workstation",
            "specifications": "Intel Core i7-12700, 32GB RAM, 1TB NVMe",
            "purchase_date": today - timedelta(days=900),
            "expected_life_years": 5,
            "rated_watts": 320.0,
            "daily_hours": 8.0,
            "status": "Active",
            "dept": "Computer Science Lab",
        },
        {
            "asset_name": "CS-WS-02",
            "type": "Workstation",
            "specifications": "Intel Core i7-12700, 32GB RAM, 1TB NVMe",
            "purchase_date": today - timedelta(days=880),
            "expected_life_years": 5,
            "rated_watts": 320.0,
            "daily_hours": 7.5,
            "status": "Repair",
            "dept": "Computer Science Lab",
        },
        {
            "asset_name": "CS-PC-03",
            "type": "PC",
            "specifications": "Intel Core i5-10400, 16GB RAM, 512GB SSD",
            "purchase_date": today - timedelta(days=1400),
            "expected_life_years": 5,
            "rated_watts": 180.0,
            "daily_hours": 6.0,
            "status": "Active",
            "dept": "Computer Science Lab",
        },
        {
            "asset_name": "CS-MON-04",
            "type": "Monitor",
            "specifications": "27-inch IPS 1440p LED Display",
            "purchase_date": today - timedelta(days=700),
            "expected_life_years": 6,
            "rated_watts": 38.0,
            "daily_hours": 8.0,
            "status": "Active",
            "dept": "Computer Science Lab",
        },
        {
            "asset_name": "CS-SRV-05",
            "type": "Server",
            "specifications": "Dual Xeon Rack Server, 128GB ECC RAM, 4TB RAID",
            "purchase_date": today - timedelta(days=1100),
            "expected_life_years": 6,
            "rated_watts": 550.0,
            "daily_hours": 24.0,
            "status": "Active",
            "dept": "Computer Science Lab",
        },
        # Networking & IoT Lab (5 assets)
        {
            "asset_name": "NET-RTR-01",
            "type": "Router",
            "specifications": "Enterprise Gigabit Edge Router, Dual WAN",
            "purchase_date": today - timedelta(days=1050),
            "expected_life_years": 6,
            "rated_watts": 45.0,
            "daily_hours": 24.0,
            "status": "Active",
            "dept": "Networking & IoT Lab",
        },
        {
            "asset_name": "NET-SW-02",
            "type": "Switch",
            "specifications": "48-Port Managed PoE+ L3 Switch",
            "purchase_date": today - timedelta(days=1200),
            "expected_life_years": 6,
            "rated_watts": 110.0,
            "daily_hours": 24.0,
            "status": "Active",
            "dept": "Networking & IoT Lab",
        },
        {
            "asset_name": "NET-PC-03",
            "type": "PC",
            "specifications": "Intel Core i5-9500, 16GB RAM, Dual NIC",
            "purchase_date": today - timedelta(days=1900),
            "expected_life_years": 5,
            "rated_watts": 195.0,
            "daily_hours": 6.0,
            "status": "E-waste",
            "dept": "Networking & IoT Lab",
        },
        {
            "asset_name": "NET-UPS-04",
            "type": "UPS",
            "specifications": "3kVA Online Rackmount UPS",
            "purchase_date": today - timedelta(days=950),
            "expected_life_years": 5,
            "rated_watts": 90.0,
            "daily_hours": 24.0,
            "status": "Repair",
            "dept": "Networking & IoT Lab",
        },
        {
            "asset_name": "NET-MON-05",
            "type": "Monitor",
            "specifications": "24-inch FHD Diagnostic Monitor",
            "purchase_date": today - timedelta(days=600),
            "expected_life_years": 6,
            "rated_watts": 30.0,
            "daily_hours": 6.0,
            "status": "Active",
            "dept": "Networking & IoT Lab",
        },
        # Electronics & Hardware Lab (5 assets)
        {
            "asset_name": "ELX-PC-01",
            "type": "PC",
            "specifications": "AMD Ryzen 7 5700G, 16GB RAM, CAD & Sim Station",
            "purchase_date": today - timedelta(days=500),
            "expected_life_years": 5,
            "rated_watts": 210.0,
            "daily_hours": 7.0,
            "status": "Active",
            "dept": "Electronics & Hardware Lab",
        },
        {
            "asset_name": "ELX-PRT-02",
            "type": "Printer",
            "specifications": "Network Duplex Laser Printer",
            "purchase_date": today - timedelta(days=1300),
            "expected_life_years": 5,
            "rated_watts": 420.0,
            "daily_hours": 2.0,
            "status": "Active",
            "dept": "Electronics & Hardware Lab",
        },
        {
            "asset_name": "ELX-MON-03",
            "type": "Monitor",
            "specifications": "22-inch Legacy LCD Display",
            "purchase_date": today - timedelta(days=2300),
            "expected_life_years": 5,
            "rated_watts": 48.0,
            "daily_hours": 5.0,
            "status": "Disposed",
            "dept": "Electronics & Hardware Lab",
        },
        {
            "asset_name": "ELX-WS-04",
            "type": "Workstation",
            "specifications": "Intel Xeon W-2235, 64GB RAM, FPGA Synthesis Rig",
            "purchase_date": today - timedelta(days=420),
            "expected_life_years": 5,
            "rated_watts": 380.0,
            "daily_hours": 9.0,
            "status": "Active",
            "dept": "Electronics & Hardware Lab",
        },
        {
            "asset_name": "ELX-UPS-05",
            "type": "UPS",
            "specifications": "1.5kVA Bench Backup UPS",
            "purchase_date": today - timedelta(days=1550),
            "expected_life_years": 4,
            "rated_watts": 65.0,
            "daily_hours": 10.0,
            "status": "E-waste",
            "dept": "Electronics & Hardware Lab",
        },
    ]


def seed_data():
    """Populate 3 departments, 15 sample assets, maintenance, energy, and e-waste logs.

    User accounts are never created with hard-coded passwords; run `flask create-admin`
    to create the initial admin account and manage lab assistants via /users.
    """
    today = date.today()

    # 1. Departments (3)
    dept_map = {}
    for dept_name in DEPARTMENTS:
        dept = Department.query.filter_by(dept_name=dept_name).first()
        if not dept:
            dept = Department(dept_name=dept_name)
            db.session.add(dept)
            db.session.flush()
        dept_map[dept_name] = dept

    # 3. Sample Assets (15)
    asset_map = {}
    for item in _sample_assets(today):
        asset = Asset.query.filter_by(asset_name=item["asset_name"]).first()
        if not asset:
            asset = Asset(
                asset_name=item["asset_name"],
                type=item["type"],
                specifications=item["specifications"],
                purchase_date=item["purchase_date"],
                expected_life_years=item["expected_life_years"],
                rated_watts=item["rated_watts"],
                daily_hours=item["daily_hours"],
                status=item["status"],
                dept_id=dept_map[item["dept"]].dept_id,
            )
            db.session.add(asset)
            db.session.flush()
        asset_map[item["asset_name"]] = asset

    # 4. Sample Maintenance logs (open, overdue, and upcoming)
    if Maintenance.query.count() == 0:
        sample_logs = [
            Maintenance(
                asset_id=asset_map["CS-WS-02"].asset_id,
                maint_date=today - timedelta(days=3),
                issue="GPU thermal throttling under load",
                action_taken="Ordered replacement cooling fan",
                next_maint_date=today + timedelta(days=5),
                status="Open",
            ),
            Maintenance(
                asset_id=asset_map["NET-UPS-04"].asset_id,
                maint_date=today - timedelta(days=2),
                issue="Battery health warning on self-test",
                action_taken="Diagnostic discharge test in progress",
                next_maint_date=today + timedelta(days=3),
                status="Open",
            ),
            Maintenance(
                asset_id=asset_map["CS-SRV-05"].asset_id,
                maint_date=today - timedelta(days=100),
                issue="Quarterly dust cleaning and RAID scrub",
                action_taken="Cleaned chassis filters and verified parity",
                next_maint_date=today - timedelta(days=10),
                status="Completed",
            ),
            Maintenance(
                asset_id=asset_map["NET-SW-02"].asset_id,
                maint_date=today - timedelta(days=80),
                issue="Firmware security patch and port inspection",
                action_taken="Upgraded firmware to latest stable release",
                next_maint_date=today + timedelta(days=12),
                status="Completed",
            ),
            Maintenance(
                asset_id=asset_map["ELX-PRT-02"].asset_id,
                maint_date=today - timedelta(days=95),
                issue="Paper roller cleaning and toner check",
                action_taken="Cleaned pickup rollers",
                next_maint_date=today - timedelta(days=4),
                status="Completed",
            ),
        ]
        db.session.add_all(sample_logs)

    db.session.commit()

    # 5. 90 days of estimated EnergyRecord history
    seed_energy_history(days=90, end_date=today)

    # 6. Recyclers (2 verified, 1 unverified)
    sample_recyclers = [
        (
            "EcoCycle India Pvt Ltd",
            "CPCB-EW-2026-101",
            True,
            "compliance@ecocycle.example",
            "Battery, CRT/leaded glass, Mercury lamp, Circuit boards, Toner/ink, Low hazard",
        ),
        (
            "GreenEarth E-Waste Solutions",
            "SPCB-KA-2026-204",
            True,
            "pickup@greenearth.example",
            "Circuit boards, Toner/ink, Low hazard",
        ),
        (
            "Local Scrap Traders",
            "PENDING-009",
            False,
            "unverified@scrap.example",
            "Low hazard",
        ),
    ]
    recycler_map = {}
    for name, auth_num, verified, contact, hazards in sample_recyclers:
        rec = Recycler.query.filter_by(name=name).first()
        if not rec:
            rec = Recycler(
                name=name,
                auth_number=auth_num,
                verified=verified,
                contact_info=contact,
                authorized_hazards=hazards,
            )
            db.session.add(rec)
            db.session.flush()
        recycler_map[name] = rec

    # 7. Sample E-waste DisposalRecords + state logs
    if DisposalRecord.query.count() == 0:
        eco_rec = recycler_map["EcoCycle India Pvt Ltd"]

        # Stored > 90 days (triggers storage alert)
        disp_stored = DisposalRecord(
            asset_id=asset_map["NET-PC-03"].asset_id,
            classification="Recyclable",
            hazard_category="Circuit Board",
            inspection_notes="Obsolete 9th-gen desktop; motherboard failure",
            storage_location="E-waste Bay A-12",
            storage_start=today - timedelta(days=105),
            status="Stored",
        )
        db.session.add(disp_stored)
        db.session.flush()
        for f_state, t_state, note in [
            ("Active", "Identified", "Flagged as outdated hardware"),
            ("Identified", "Inspected", "Tagged Circuit Board hazard"),
            ("Inspected", "Classified", "Classified as Recyclable"),
            ("Classified", "Stored", "Placed in E-waste Bay A-12"),
        ]:
            db.session.add(
                DisposalLog(
                    disp_id=disp_stored.disp_id,
                    from_state=f_state,
                    to_state=t_state,
                    note=note,
                    changed_by="Lab Admin",
                )
            )

        # Inspected with Battery hazard warning
        disp_inspected = DisposalRecord(
            asset_id=asset_map["ELX-UPS-05"].asset_id,
            hazard_category="Battery",
            inspection_notes="Swollen lead-acid battery bank; awaiting classification",
            status="Inspected",
        )
        db.session.add(disp_inspected)
        db.session.flush()
        for f_state, t_state, note in [
            ("Active", "Identified", "Decommissioned bench UPS"),
            ("Identified", "Inspected", "Tagged Battery hazard for fireproof storage"),
        ]:
            db.session.add(
                DisposalLog(
                    disp_id=disp_inspected.disp_id,
                    from_state=f_state,
                    to_state=t_state,
                    note=note,
                    changed_by="Lab Admin",
                )
            )

        # Fully Disposed item with verified recycler for PDF certificate demo
        disp_done = DisposalRecord(
            asset_id=asset_map["ELX-MON-03"].asset_id,
            recycler_id=eco_rec.recycler_id,
            classification="Recyclable",
            hazard_category="Mercury-containing",
            inspection_notes="Legacy CCFL-backlit LCD monitor",
            storage_location="Hazardous Containment Bin 2",
            storage_start=today - timedelta(days=45),
            disposal_date=today - timedelta(days=12),
            method="Certified CCFL & Panel Recovery",
            recycler_name=eco_rec.name,
            recycler_verified=True,
            status="Disposed",
        )
        db.session.add(disp_done)
        db.session.flush()
        for f_state, t_state, note in [
            ("Active", "Identified", "End-of-life legacy monitor"),
            ("Identified", "Inspected", "Tagged Mercury-containing CCFL backlight"),
            ("Inspected", "Classified", "Classified as Recyclable"),
            ("Classified", "Stored", "Stored in Hazardous Containment Bin 2"),
            ("Stored", "Handed to recycler", f"Handed over to {eco_rec.name}"),
            ("Handed to recycler", "Disposed", "Final disposal approved"),
        ]:
            db.session.add(
                DisposalLog(
                    disp_id=disp_done.disp_id,
                    from_state=f_state,
                    to_state=t_state,
                    note=note,
                    changed_by="Lab Admin",
                )
            )

    db.session.commit()


if __name__ == "__main__":
    app = create_app()
    with app.app_context():
        seed_data()
        print(
            f"Seeded {Department.query.count()} departments, "
            f"{Asset.query.count()} assets, "
            f"{Maintenance.query.count()} maintenance records, "
            f"{EnergyRecord.query.count()} energy records, "
            f"{Recycler.query.count()} recyclers, "
            f"{DisposalRecord.query.count()} disposal records."
        )
        if User.query.count() == 0:
            print("No users exist yet. Run `flask create-admin` to create the first admin.")
