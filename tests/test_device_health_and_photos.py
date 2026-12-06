import io
import os

from PIL import Image

from app.models import Asset, Department, db
from tests.conftest import login_as


def _make_image_bytes(fmt="PNG", color=(31, 122, 77)):
    buf = io.BytesIO()
    img = Image.new("RGB", (24, 24), color=color)
    img.save(buf, format=fmt)
    buf.seek(0)
    return buf


def test_device_health_nav_and_legacy_redirect(client):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")

    resp = client.get("/device-health")
    assert resp.status_code == 200
    assert b"Device Health" in resp.data

    redir = client.get("/devices", follow_redirects=False)
    assert redir.status_code == 302
    assert "/device-health" in redir.headers["Location"]


def test_device_health_department_computer_counts_exclude_peripherals(app, client):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")

    with app.app_context():
        dept = Department(dept_name="AI & Robotics Lab")
        db.session.add(dept)
        db.session.flush()
        did = dept.dept_id

        db.session.add_all(
            [
                Asset(asset_name="AI-DESK-01", type="Desktop", dept_id=did, status="Active"),
                Asset(asset_name="AI-LAP-01", type="Laptop", dept_id=did, status="Active"),
                Asset(asset_name="AI-MON-01", type="Monitor", dept_id=did, status="Active"),
                Asset(asset_name="AI-RTR-01", type="Router", dept_id=did, status="Active"),
                Asset(asset_name="AI-PRT-01", type="Printer", dept_id=did, status="Active"),
            ]
        )
        db.session.commit()

    resp = client.get(f"/device-health?dept={did}")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # 1 Desktop + 1 Laptop = 2 computers (Monitor, Router, Printer excluded)
    assert "AI &amp; Robotics Lab" in html
    assert '<div class="stat-value">2</div>' in html
    assert '<div class="stat-value">1</div>' in html

    # Row and Asset ID link to /assets/<id>
    with app.app_context():
        desk = Asset.query.filter_by(asset_name="AI-DESK-01").first()
        assert f"/assets/{desk.asset_id}" in html


def test_device_health_empty_lab_message(app, client):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")

    with app.app_context():
        empty_dept = Department(dept_name="Empty Research Lab")
        db.session.add(empty_dept)
        db.session.commit()
        did = empty_dept.dept_id

    resp = client.get(f"/device-health?dept={did}")
    assert resp.status_code == 200
    assert b"No computers in this lab yet" in resp.data


def test_asset_photo_upload_replace_delete_and_validation(app, client, tmp_path, monkeypatch):
    # Isolate uploaded files inside pytest's temporary directory
    upload_root = tmp_path / "static_root"
    (upload_root / "static" / "uploads" / "assets").mkdir(parents=True)
    monkeypatch.setattr(app, "static_folder", str(upload_root / "static"))

    login_as(client, "admin@greencompute.local", "TestAdminPass1!")

    with app.app_context():
        did = Department.query.first().dept_id

    # 1. Invalid extension rejected
    bad_ext = client.post(
        "/assets/new",
        data={
            "asset_name": "BAD-EXT-PC",
            "dept_id": str(did),
            "type": "Desktop",
            "status": "Active",
            "photo": (io.BytesIO(b"hello"), "notes.txt"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"Photo must be a .jpg, .jpeg, .png, or .webp image." in bad_ext.data
    with app.app_context():
        assert Asset.query.filter_by(asset_name="BAD-EXT-PC").first() is None

    # 2. Fake PNG content rejected
    fake_png = client.post(
        "/assets/new",
        data={
            "asset_name": "FAKE-PNG-PC",
            "dept_id": str(did),
            "type": "Laptop",
            "status": "Active",
            "photo": (io.BytesIO(b"not-really-a-png"), "fake.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert b"Uploaded file is not a valid image." in fake_png.data
    with app.app_context():
        assert Asset.query.filter_by(asset_name="FAKE-PNG-PC").first() is None

    # 3. Valid PNG upload + spec fields saved
    resp = client.post(
        "/assets/new",
        data={
            "asset_name": "PHOTO-PC-01",
            "dept_id": str(did),
            "type": "Laptop",
            "status": "Active",
            "host_name": "photo-lap-01",
            "os": "Ubuntu 24.04",
            "processor": "Ryzen 7",
            "ram_gb": "32",
            "storage": "1 TB NVMe",
            "photo": (_make_image_bytes("PNG"), "my laptop.png"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"photo-lap-01" in resp.data
    assert b"Ubuntu 24.04" in resp.data
    assert b"32 GB" in resp.data

    with app.app_context():
        asset = Asset.query.filter_by(asset_name="PHOTO-PC-01").first()
        assert asset is not None
        aid = asset.asset_id
        first_filename = asset.image_filename
        assert first_filename == f"{aid}_my_laptop.png"
        assert os.path.isfile(upload_root / "static" / "uploads" / "assets" / first_filename)

    # 4. Detail page with photo shows <img>, without placeholder text
    detail_with_photo = client.get(f"/assets/{aid}")
    assert detail_with_photo.status_code == 200
    assert f"uploads/assets/{first_filename}".encode() in detail_with_photo.data
    assert b"No photo uploaded" not in detail_with_photo.data

    # 5. Replace photo on edit -> old file removed, new file saved
    client.post(
        f"/assets/{aid}/edit",
        data={
            "asset_name": "PHOTO-PC-01",
            "dept_id": str(did),
            "type": "Laptop",
            "status": "Active",
            "host_name": "photo-lap-01",
            "photo": (_make_image_bytes("JPEG"), "updated.jpg"),
        },
        content_type="multipart/form-data",
        follow_redirects=True,
    )
    with app.app_context():
        asset = db.session.get(Asset, aid)
        second_filename = asset.image_filename
        assert second_filename == f"{aid}_updated.jpg"
        assert not os.path.exists(upload_root / "static" / "uploads" / "assets" / first_filename)
        assert os.path.isfile(upload_root / "static" / "uploads" / "assets" / second_filename)

    # 6. Delete asset -> photo removed from disk
    client.post(f"/assets/{aid}/delete", follow_redirects=True)
    assert not os.path.exists(upload_root / "static" / "uploads" / "assets" / second_filename)


def test_asset_detail_without_photo_renders_placeholder_and_3_column_sections(app, client):
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")

    with app.app_context():
        asset = Asset.query.filter_by(asset_name="CS-WS-01").first()
        assert asset.image_filename is None
        aid = asset.asset_id

    resp = client.get(f"/assets/{aid}")
    assert resp.status_code == 200
    for expected in (
        b"No photo uploaded",
        b"Edit Asset Details",
        b"Sustainability Grade",
        b"Initiate E-Waste",
        b"Predictive Maintenance",
        b"Add Maintenance Log",
        b"estimated",
        b"Action Log",
    ):
        assert expected in resp.data
