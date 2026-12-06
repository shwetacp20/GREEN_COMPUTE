from datetime import date

from app.models import Asset, Department, DisposalRecord, Maintenance, User, db
from tests.conftest import create_user, login_as


def test_public_signup_removed_and_login_has_no_register_link(client):
    assert client.get("/auth/register").status_code == 404
    assert client.post("/auth/register", data={"email": "x@x.com"}).status_code == 404

    login_page = client.get("/auth/login")
    assert login_page.status_code == 200
    assert b"Register here" not in login_page.data


def test_create_admin_cli_creates_hashed_admin_account(app):
    runner = app.test_cli_runner()
    result = runner.invoke(
        args=["create-admin"],
        input="CLI Admin\ncli_admin@greencompute.local\nSecureCliPass9!\nSecureCliPass9!\n",
    )
    assert result.exit_code == 0
    assert "Admin account created" in result.output

    with app.app_context():
        user = User.query.filter_by(email="cli_admin@greencompute.local").first()
        assert user is not None
        assert user.role == "admin"
        assert user.active is True
        assert user.password_hash != "SecureCliPass9!"
        assert user.check_password("SecureCliPass9!")

    # Duplicate email rejected
    dup = runner.invoke(
        args=["create-admin"],
        input="CLI Admin\ncli_admin@greencompute.local\nSecureCliPass9!\nSecureCliPass9!\n",
    )
    assert dup.exit_code != 0


def test_unauthenticated_users_redirected_to_login(client):
    for path in ("/", "/dashboard", "/assets", "/users", "/departments", "/ewaste"):
        resp = client.get(path, follow_redirects=False)
        assert resp.status_code == 302
        assert "/auth/login" in resp.headers["Location"]


def test_lab_assistant_gets_403_on_all_admin_pages_and_actions(app, client):
    with app.app_context():
        asset = Asset.query.first()
        dept = Department.query.first()
        assist = User.query.filter_by(role="lab_assistant").first()
        stored_disp = DisposalRecord.query.filter_by(status="Stored").first()
        disposed_disp = DisposalRecord.query.filter_by(status="Disposed").first()
        aid = asset.asset_id
        did = dept.dept_id
        uid = assist.user_id
        stored_id = stored_disp.disp_id
        disposed_id = disposed_disp.disp_id

    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")

    # Admin GET pages return 403
    for path in (
        "/users",
        "/users/new",
        f"/users/{uid}/edit",
        f"/users/{uid}/reset-password",
        "/departments",
        f"/departments/{did}/edit",
        "/ewaste/recyclers",
        f"/ewaste/{disposed_id}/certificate.pdf",
    ):
        resp = client.get(path)
        assert resp.status_code == 403, f"Expected 403 on GET {path}, got {resp.status_code}"
        assert b"403" in resp.data

    # Admin POST actions return 403
    for path in (
        f"/assets/{aid}/delete",
        f"/users/{uid}/toggle-active",
        f"/departments/{did}/delete",
        f"/ewaste/{stored_id}/dispose",
    ):
        resp = client.post(path)
        assert resp.status_code == 403, f"Expected 403 on POST {path}, got {resp.status_code}"

    # UI hides admin-only nav links and buttons from lab_assistant
    dash = client.get("/dashboard")
    assert b"Manage Assistants" not in dash.data
    assert b"/departments" not in dash.data

    ewaste_page = client.get("/ewaste")
    assert b"Recycler Register" not in ewaste_page.data
    assert b"PDF Cert" not in ewaste_page.data
    assert b"Inspect / Flag Asset" in ewaste_page.data


def test_admin_manage_lab_assistants_lifecycle_and_self_deactivation_guard(app, client):
    login_as(client, "admin@greencompute.local", "TestAdminPass1!")

    # Admin sees admin nav items
    users_page = client.get("/users")
    assert users_page.status_code == 200
    assert b"Manage Lab Assistants" in users_page.data

    # Admin creates a new lab_assistant
    create_resp = client.post(
        "/users/new",
        data={
            "name": "Maya Lab",
            "email": "maya@greencompute.local",
            "role": "lab_assistant",
            "password": "MayaPassword1!",
            "confirm_password": "MayaPassword1!",
        },
        follow_redirects=True,
    )
    assert create_resp.status_code == 200
    assert b"Maya Lab" in create_resp.data

    with app.app_context():
        maya = User.query.filter_by(email="maya@greencompute.local").first()
        assert maya is not None
        assert maya.role == "lab_assistant"
        assert maya.password_hash != "MayaPassword1!"
        maya_id = maya.user_id
        admin_id = User.query.filter_by(role="admin").first().user_id

    # Admin cannot deactivate their own account
    self_deact = client.post(f"/users/{admin_id}/toggle-active", follow_redirects=True)
    assert b"cannot deactivate your own account" in self_deact.data
    with app.app_context():
        assert db.session.get(User, admin_id).is_active is True

    # Admin edits Maya & resets password
    client.post(
        f"/users/{maya_id}/edit",
        data={
            "name": "Maya Updated",
            "email": "maya@greencompute.local",
            "role": "lab_assistant",
        },
        follow_redirects=True,
    )
    client.post(
        f"/users/{maya_id}/reset-password",
        data={"password": "NewMayaPass2!", "confirm_password": "NewMayaPass2!"},
        follow_redirects=True,
    )

    # Admin deactivates Maya
    client.post(f"/users/{maya_id}/toggle-active", follow_redirects=True)
    with app.app_context():
        assert db.session.get(User, maya_id).is_active is False

    # Deactivated user cannot log in
    client.get("/auth/logout")
    deact_login = login_as(client, "maya@greencompute.local", "NewMayaPass2!")
    assert b"deactivated" in deact_login.data
    assert client.get("/assets", follow_redirects=False).status_code == 302

    # Admin reactivates Maya -> Maya can now log in with the new password
    login_as(client, "admin@greencompute.local", "TestAdminPass1!")
    client.post(f"/users/{maya_id}/toggle-active", follow_redirects=True)
    client.get("/auth/logout")

    ok_login = login_as(client, "maya@greencompute.local", "NewMayaPass2!")
    assert ok_login.status_code == 200
    assert client.get("/assets").status_code == 200


def test_admin_department_management_crud(app, client):
    login_as(client, "admin@greencompute.local", "TestAdminPass1!")

    resp = client.post(
        "/departments",
        data={"dept_name": "Robotics & AI Lab"},
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Robotics &amp; AI Lab" in resp.data

    with app.app_context():
        dept = Department.query.filter_by(dept_name="Robotics & AI Lab").first()
        assert dept is not None
        did = dept.dept_id

    client.post(
        f"/departments/{did}/edit",
        data={"dept_name": "AI Systems Lab"},
        follow_redirects=True,
    )
    with app.app_context():
        assert db.session.get(Department, did).dept_name == "AI Systems Lab"

    client.post(f"/departments/{did}/delete", follow_redirects=True)
    with app.app_context():
        assert db.session.get(Department, did) is None


def test_audit_trail_created_by_and_updated_by_recorded_and_shown(app, client):
    with app.app_context():
        dept = Department.query.first()
        did = dept.dept_id
        assistant = User.query.filter_by(role="lab_assistant").first()
        admin = User.query.filter_by(role="admin").first()
        assist_id = assistant.user_id
        admin_id = admin.user_id

    # Lab assistant creates an asset, logs maintenance, and submits e-waste inspection
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")
    client.post(
        "/assets/new",
        data={
            "asset_name": "AUDIT-PC-01",
            "dept_id": str(did),
            "type": "PC",
            "status": "Active",
            "purchase_date": date.today().isoformat(),
            "expected_life_years": "5",
            "rated_watts": "120",
            "daily_hours": "6",
        },
    )

    with app.app_context():
        asset = Asset.query.filter_by(asset_name="AUDIT-PC-01").first()
        aid = asset.asset_id
        assert asset.created_by == assist_id
        assert asset.updated_by == assist_id

    # Admin edits asset -> updated_by switches to admin
    client.get("/auth/logout")
    login_as(client, "admin@greencompute.local", "TestAdminPass1!")
    client.post(
        f"/assets/{aid}/edit",
        data={
            "asset_name": "AUDIT-PC-01",
            "dept_id": str(did),
            "type": "PC",
            "status": "Active",
            "purchase_date": date.today().isoformat(),
            "expected_life_years": "6",
            "rated_watts": "120",
            "daily_hours": "6",
        },
    )

    asset_detail = client.get(f"/assets/{aid}")
    assert b"Created By" in asset_detail.data
    assert b"Test Assistant" in asset_detail.data
    assert b"Test Admin" in asset_detail.data

    # Admin logs maintenance -> created_by=admin; lab_assistant completes it -> updated_by=assistant
    client.post(
        "/maintenance/new",
        data={
            "asset_id": str(aid),
            "maint_date": date.today().isoformat(),
            "status": "Open",
            "issue": "Fan noise",
        },
    )
    with app.app_context():
        maint = Maintenance.query.filter_by(asset_id=aid).first()
        mid = maint.maint_id
        assert maint.created_by == admin_id

    client.get("/auth/logout")
    login_as(client, "assistant@greencompute.local", "TestAssistPass1!")
    client.post(f"/maintenance/{mid}/complete", data={"action_taken": "Cleaned fan"})

    # Lab assistant submits asset for e-waste inspection -> created_by=assistant
    client.post(
        "/ewaste/inspect",
        data={
            "asset_id": str(aid),
            "hazard_category": "Circuit Board",
            "initial_stage": "Inspected",
        },
    )

    with app.app_context():
        asset = db.session.get(Asset, aid)
        maint = db.session.get(Maintenance, mid)
        disp = asset.disposal
        assert maint.created_by == admin_id
        assert maint.updated_by == assist_id
        assert disp.created_by == assist_id
        assert disp.updated_by == assist_id
        disp_id = disp.disp_id

    maint_detail = client.get(f"/maintenance/{mid}")
    assert maint_detail.status_code == 200
    assert b"Test Admin" in maint_detail.data
    assert b"Test Assistant" in maint_detail.data

    ewaste_detail = client.get(f"/ewaste/{disp_id}")
    assert ewaste_detail.status_code == 200
    assert b"Created By" in ewaste_detail.data
    assert b"Test Assistant" in ewaste_detail.data


def test_login_page_shows_role_selector_and_admin_managed_note(client):
    resp = client.get("/auth/login")
    assert resp.status_code == 200
    assert b"Login as" in resp.data
    assert b"Admin" in resp.data
    assert b"Lab Assistant" in resp.data
    assert b"Accounts are managed by an administrator" in resp.data
    assert b"Register" not in resp.data


def test_login_right_role_redirects_admin_to_dashboard_and_assistant_to_assets(client):
    # Admin -> /dashboard
    admin_resp = login_as(
        client,
        "admin@greencompute.local",
        "TestAdminPass1!",
        role="admin",
        follow_redirects=False,
    )
    assert admin_resp.status_code == 302
    assert admin_resp.headers["Location"].endswith("/dashboard")

    client.get("/auth/logout")

    # Lab Assistant -> /assets (even if next=/ was passed from root redirect)
    assist_resp = client.post(
        "/auth/login?next=%2F",
        data={
            "email": "assistant@greencompute.local",
            "password": "TestAssistPass1!",
            "role": "lab_assistant",
        },
        follow_redirects=False,
    )
    assert assist_resp.status_code == 302
    assert assist_resp.headers["Location"].endswith("/assets")


def test_login_wrong_role_rejected_with_specific_message(client):
    # Admin selecting Lab Assistant
    resp1 = login_as(
        client,
        "admin@greencompute.local",
        "TestAdminPass1!",
        role="lab_assistant",
        follow_redirects=True,
    )
    assert resp1.status_code == 200
    assert b"This account is not registered as Lab Assistant" in resp1.data
    assert client.get("/assets", follow_redirects=False).status_code == 302

    # Lab Assistant selecting Admin
    resp2 = login_as(
        client,
        "assistant@greencompute.local",
        "TestAssistPass1!",
        role="admin",
        follow_redirects=True,
    )
    assert resp2.status_code == 200
    assert b"This account is not registered as Admin" in resp2.data
    assert client.get("/assets", follow_redirects=False).status_code == 302


def test_login_wrong_password_rejected(client):
    resp = login_as(
        client,
        "admin@greencompute.local",
        "WrongPassword99!",
        role="admin",
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"Invalid email or password." in resp.data
    assert client.get("/dashboard", follow_redirects=False).status_code == 302


def test_login_deactivated_user_rejected(app, client):
    with app.app_context():
        create_user(
            "Inactive Assistant",
            "inactive@greencompute.local",
            "InactivePass1!",
            role="lab_assistant",
            active=False,
        )

    resp = login_as(
        client,
        "inactive@greencompute.local",
        "InactivePass1!",
        role="lab_assistant",
        follow_redirects=True,
    )
    assert resp.status_code == 200
    assert b"deactivated" in resp.data
    assert client.get("/assets", follow_redirects=False).status_code == 302


def test_login_page_has_no_prefilled_values_and_disables_autocomplete(client):
    import re

    resp = client.get("/auth/login")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    form_match = re.search(r"<form\b[^>]*>", html)
    assert form_match is not None
    assert 'autocomplete="off"' in form_match.group(0)

    email_match = re.search(r'<input\b[^>]*id="email"[^>]*>', html)
    assert email_match is not None
    assert 'autocomplete="off"' in email_match.group(0)
    assert "value=" not in email_match.group(0)

    password_match = re.search(r'<input\b[^>]*id="password"[^>]*>', html)
    assert password_match is not None
    assert 'autocomplete="new-password"' in password_match.group(0)
    assert "value=" not in password_match.group(0)


def test_failed_login_keeps_email_but_clears_password(client):
    import re

    resp = login_as(
        client,
        "typed.user@example.com",
        "SecretAttempt99!",
        role="lab_assistant",
        follow_redirects=True,
    )
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    email_match = re.search(r'<input\b[^>]*id="email"[^>]*>', html)
    assert email_match is not None
    assert 'value="typed.user@example.com"' in email_match.group(0)

    password_match = re.search(r'<input\b[^>]*id="password"[^>]*>', html)
    assert password_match is not None
    assert "value=" not in password_match.group(0)
    assert "SecretAttempt99!" not in html
