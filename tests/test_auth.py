import json
import os
import stat

import pytest
from fastapi.testclient import TestClient

from problem2.core.auth import (
    AuthError,
    LoginRateLimiter,
    Role,
    SessionManager,
    UserStore,
    hash_password,
    verify_password,
)
from problem2.web import app as web_app
from problem2.web import auth as web_auth
from problem2.tests.conftest import TEST_PASSWORD

HMS_BATCH = {
    "batch_id": "TEST-AUTH-01",
    "metal_category": "FERROUS_CARBON",
    "grade": "HMS-1",
    "weight_tons": 25.0,
    "volume_m3": 18.0,
    "storage_required": "OPEN_YARD",
    "production_priority": "MEDIUM",
    "arrival_timestamp": "2026-09-05T08:00:00Z",
}


class FakeClock:
    def __init__(self, t: float = 1_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


# ------------------------------------------------------------------------------
# Core: hashing, user store, sessions, rate limiting
# ------------------------------------------------------------------------------

def test_password_hash_roundtrip_and_salting():
    h1 = hash_password("s3cret-password")
    h2 = hash_password("s3cret-password")
    assert h1 != h2  # unique salt per hash
    assert "s3cret-password" not in h1
    assert verify_password("s3cret-password", h1)
    assert not verify_password("wrong-password", h1)
    assert not verify_password("s3cret-password", "garbage")


def test_user_store_create_and_authenticate():
    store = UserStore(path=None)
    store.create_user("Crane.Op", TEST_PASSWORD, Role.OPERATOR)
    assert store.get("crane.op").role == Role.OPERATOR  # usernames normalized to lowercase
    assert store.authenticate("CRANE.OP", TEST_PASSWORD).username == "crane.op"
    assert store.authenticate("crane.op", "wrong-password") is None
    assert store.authenticate("nobody", TEST_PASSWORD) is None


@pytest.mark.parametrize(
    "username,password",
    [("ab", TEST_PASSWORD), ("bad name", TEST_PASSWORD), ("-lead", TEST_PASSWORD), ("valid", "short")],
)
def test_user_store_rejects_invalid_input(username, password):
    with pytest.raises(AuthError):
        UserStore(path=None).create_user(username, password)


def test_user_store_duplicate_and_last_admin_protection():
    store = UserStore(path=None)
    store.create_user("admin", TEST_PASSWORD, Role.ADMIN)
    with pytest.raises(AuthError, match="already exists"):
        store.create_user("ADMIN", TEST_PASSWORD)
    with pytest.raises(AuthError, match="last remaining admin"):
        store.delete_user("admin")
    with pytest.raises(AuthError, match="last remaining admin"):
        store.set_role("admin", Role.VIEWER)
    store.create_user("admin2", TEST_PASSWORD, Role.ADMIN)
    store.set_role("admin", Role.VIEWER)  # allowed now that another admin exists
    assert store.count_admins() == 1


def test_user_store_persists_to_file_without_plaintext(tmp_path):
    path = tmp_path / "users.json"
    UserStore(path=path).create_user("shift.lead", TEST_PASSWORD, Role.ADMIN)

    raw = path.read_text()
    assert TEST_PASSWORD not in raw
    assert json.loads(raw)["users"][0]["username"] == "shift.lead"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600

    reloaded = UserStore(path=path)
    assert reloaded.authenticate("shift.lead", TEST_PASSWORD) is not None


def test_session_expiry_and_revocation():
    clock = FakeClock()
    sessions = SessionManager(ttl_seconds=60, clock=clock)
    token, _ = sessions.create("op")
    assert sessions.get(token).username == "op"
    assert sessions.get("not-a-token") is None

    clock.t += 61
    assert sessions.get(token) is None

    t1, _ = sessions.create("op")
    t2, _ = sessions.create("op")
    t3, _ = sessions.create("other")
    sessions.revoke_user("op", except_token=t2)
    assert sessions.get(t1) is None
    assert sessions.get(t2) is not None
    assert sessions.get(t3) is not None


def test_session_tokens_are_not_stored_in_plaintext():
    sessions = SessionManager()
    token, _ = sessions.create("op")
    assert token not in sessions._sessions


def test_rate_limiter_locks_then_releases():
    clock = FakeClock()
    limiter = LoginRateLimiter(max_failures=3, window_seconds=60, lockout_seconds=30, clock=clock)
    for _ in range(2):
        limiter.record_failure("op")
    assert limiter.retry_after("op") == 0
    limiter.record_failure("OP")  # case-insensitive
    assert limiter.retry_after("op") > 0
    clock.t += 31
    assert limiter.retry_after("op") == 0


# ------------------------------------------------------------------------------
# API: first-run setup
# ------------------------------------------------------------------------------

def test_setup_status_reports_needs_setup(anon_client):
    data = anon_client.get("/api/auth/status").json()
    assert data == {"needs_setup": True, "authenticated": False, "user": None}


def test_setup_creates_admin_from_localhost(auth_service, isolated_engine):
    local = TestClient(web_app.app, client=("127.0.0.1", 50000))
    res = local.post("/api/auth/setup", json={"username": "plant.admin", "password": TEST_PASSWORD})
    assert res.status_code == 200
    assert res.json()["user"]["role"] == "admin"
    assert local.get("/api/auth/me").json()["username"] == "plant.admin"  # signed in immediately

    # Second setup attempt is refused once a user exists.
    again = local.post("/api/auth/setup", json={"username": "intruder", "password": TEST_PASSWORD})
    assert again.status_code == 409


def test_setup_rejected_from_remote_host(auth_service, isolated_engine):
    remote = TestClient(web_app.app, client=("192.168.1.50", 50000))
    res = remote.post("/api/auth/setup", json={"username": "lan.user", "password": TEST_PASSWORD})
    assert res.status_code == 403
    assert not auth_service.users.has_users()


def test_setup_validates_password(auth_service, isolated_engine):
    local = TestClient(web_app.app, client=("127.0.0.1", 50000))
    res = local.post("/api/auth/setup", json={"username": "plant.admin", "password": "short"})
    assert res.status_code == 400
    assert not auth_service.users.has_users()


# ------------------------------------------------------------------------------
# API: login / logout / sessions
# ------------------------------------------------------------------------------

@pytest.mark.parametrize(
    "method,path",
    [
        ("get", "/api/yard-state"),
        ("get", "/api/presets"),
        ("post", "/api/commit"),
        ("post", "/api/clear"),
        ("post", "/api/simulation/start"),
        ("get", "/api/simulation/status"),
        ("get", "/api/users"),
        ("get", "/api/auth/me"),
    ],
)
def test_protected_endpoints_require_auth(anon_client, method, path):
    res = getattr(anon_client, method)(path)
    assert res.status_code == 401


def test_login_sets_httponly_cookie_and_returns_token(anon_client, auth_service):
    auth_service.users.create_user("op1", TEST_PASSWORD, Role.OPERATOR)
    res = anon_client.post("/api/auth/login", json={"username": "op1", "password": TEST_PASSWORD})
    assert res.status_code == 200
    body = res.json()
    assert body["user"] == {**body["user"], "username": "op1", "role": "operator"}
    assert "password_hash" not in body["user"]

    cookie = res.headers["set-cookie"].lower()
    assert "yard_session=" in cookie
    assert "httponly" in cookie
    assert "samesite=strict" in cookie

    assert anon_client.get("/api/yard-state").status_code == 200


def test_bearer_token_authenticates_without_cookie(anon_client, auth_service):
    auth_service.users.create_user("script", TEST_PASSWORD, Role.VIEWER)
    token = anon_client.post(
        "/api/auth/login", json={"username": "script", "password": TEST_PASSWORD}
    ).json()["token"]

    bare = TestClient(web_app.app)
    assert bare.get("/api/yard-state").status_code == 401
    res = bare.get("/api/yard-state", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 200


def test_login_wrong_password_is_generic_401(anon_client, auth_service):
    auth_service.users.create_user("op1", TEST_PASSWORD, Role.OPERATOR)
    wrong_pw = anon_client.post("/api/auth/login", json={"username": "op1", "password": "nope-nope"})
    no_user = anon_client.post("/api/auth/login", json={"username": "ghost", "password": "nope-nope"})
    assert wrong_pw.status_code == no_user.status_code == 401
    assert wrong_pw.json()["detail"] == no_user.json()["detail"]  # no username enumeration


def test_login_lockout_after_repeated_failures(anon_client, auth_service):
    auth_service.users.create_user("op1", TEST_PASSWORD, Role.OPERATOR)
    for _ in range(auth_service.rate_limiter.max_failures):
        assert anon_client.post("/api/auth/login", json={"username": "op1", "password": "bad-guess"}).status_code == 401

    # Locked out even with the correct password.
    res = anon_client.post("/api/auth/login", json={"username": "op1", "password": TEST_PASSWORD})
    assert res.status_code == 429
    assert int(res.headers["retry-after"]) > 0


def test_logout_revokes_session(operator_client):
    assert operator_client.get("/api/auth/me").status_code == 200
    token = operator_client.cookies.get(web_auth.SESSION_COOKIE)

    assert operator_client.post("/api/auth/logout").status_code == 200
    assert operator_client.get("/api/auth/me").status_code == 401

    # The old token is dead server-side, even if a client replays it.
    replay = TestClient(web_app.app)
    assert replay.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_change_password_flow(operator_client, auth_service):
    other_device = TestClient(web_app.app)
    other_device.post("/api/auth/login", json={"username": "operator-user", "password": TEST_PASSWORD})
    assert other_device.get("/api/auth/me").status_code == 200

    bad = operator_client.post(
        "/api/auth/change-password", json={"current_password": "wrong-one", "new_password": "brand-new-pass"}
    )
    assert bad.status_code == 400

    ok = operator_client.post(
        "/api/auth/change-password", json={"current_password": TEST_PASSWORD, "new_password": "brand-new-pass"}
    )
    assert ok.status_code == 200
    assert operator_client.get("/api/auth/me").status_code == 200  # current session kept
    assert other_device.get("/api/auth/me").status_code == 401  # other sessions revoked
    assert auth_service.users.authenticate("operator-user", "brand-new-pass") is not None


# ------------------------------------------------------------------------------
# API: role-based access control
# ------------------------------------------------------------------------------

def test_viewer_is_read_only(viewer_client):
    assert viewer_client.get("/api/yard-state").status_code == 200
    assert viewer_client.get("/api/simulation/status").status_code == 200
    assert viewer_client.post("/api/recommend", json={"batch": HMS_BATCH}).status_code == 200

    res = viewer_client.post("/api/commit", json={"batch": HMS_BATCH, "bay_id": "BAY-A1"})
    assert res.status_code == 403
    assert "operator" in res.json()["detail"]
    assert viewer_client.post("/api/commit-manual", json={"batch": HMS_BATCH, "bay_id": "BAY-A1"}).status_code == 403
    assert viewer_client.post("/api/simulation/start", json={}).status_code == 403
    assert viewer_client.post(
        "/api/update-demand", json={"grade_or_cat": "HMS-1", "furnace_id": "F2", "level": "HIGH"}
    ).status_code == 403


def test_operator_can_place_but_not_administer(operator_client, isolated_engine):
    res = operator_client.post("/api/commit", json={"batch": HMS_BATCH, "bay_id": "BAY-A1"})
    assert res.status_code == 200
    assert operator_client.post("/api/simulation/start", json={}).status_code == 200

    assert operator_client.post("/api/clear").status_code == 403
    assert operator_client.post("/api/reset").status_code == 403
    assert operator_client.get("/api/users").status_code == 403


def test_hard_constraints_still_enforced_for_authenticated_operator(operator_client):
    copper = {**HMS_BATCH, "batch_id": "TEST-CU", "metal_category": "NON_FERROUS_COPPER",
              "grade": "CU_BERRY", "storage_required": "COVERED_SHED", "weight_tons": 8.0, "volume_m3": 4.0}
    res = operator_client.post("/api/commit-manual", json={"batch": copper, "bay_id": "BAY-A1"})
    assert res.status_code == 400  # auth never bypasses Stage 1 safety rules


def test_admin_can_clear_yard(admin_client):
    assert admin_client.post("/api/clear").status_code == 200


# ------------------------------------------------------------------------------
# API: user management
# ------------------------------------------------------------------------------

def test_admin_user_management_lifecycle(admin_client):
    res = admin_client.post(
        "/api/users", json={"username": "crane.op", "password": TEST_PASSWORD, "role": "operator"}
    )
    assert res.status_code == 201
    assert res.json()["role"] == "operator"

    dup = admin_client.post("/api/users", json={"username": "crane.op", "password": TEST_PASSWORD})
    assert dup.status_code == 409

    usernames = [u["username"] for u in admin_client.get("/api/users").json()]
    assert usernames == ["admin-user", "crane.op"]
    assert all("password_hash" not in u for u in admin_client.get("/api/users").json())

    # New user signs in; role change applies to their live session immediately.
    op = TestClient(web_app.app)
    op.post("/api/auth/login", json={"username": "crane.op", "password": TEST_PASSWORD})
    assert op.post("/api/commit", json={"batch": HMS_BATCH, "bay_id": "BAY-A1"}).status_code == 200
    assert admin_client.patch("/api/users/crane.op", json={"role": "viewer"}).status_code == 200
    assert op.post("/api/commit", json={"batch": HMS_BATCH, "bay_id": "BAY-A1"}).status_code == 403

    # Deleting the user kills their session.
    assert admin_client.delete("/api/users/crane.op").status_code == 200
    assert op.get("/api/auth/me").status_code == 401
    assert admin_client.delete("/api/users/crane.op").status_code == 404


def test_admin_password_reset_revokes_user_sessions(admin_client, auth_service):
    auth_service.users.create_user("op1", TEST_PASSWORD, Role.OPERATOR)
    op = TestClient(web_app.app)
    op.post("/api/auth/login", json={"username": "op1", "password": TEST_PASSWORD})

    assert admin_client.patch("/api/users/op1", json={"password": "reset-by-admin"}).status_code == 200
    assert op.get("/api/auth/me").status_code == 401
    assert auth_service.users.authenticate("op1", "reset-by-admin") is not None


def test_admin_cannot_delete_self_or_demote_last_admin(admin_client):
    assert admin_client.delete("/api/users/admin-user").status_code == 400
    res = admin_client.patch("/api/users/admin-user", json={"role": "operator"})
    assert res.status_code == 400
    assert "last remaining admin" in res.json()["detail"]


# ------------------------------------------------------------------------------
# Pages
# ------------------------------------------------------------------------------

def test_dashboard_redirects_to_login_when_signed_out(anon_client):
    res = anon_client.get("/")
    assert res.status_code == 303
    assert res.headers["location"] == "/login"
    assert anon_client.get("/login").status_code == 200


def test_login_page_redirects_to_dashboard_when_signed_in(viewer_client):
    assert viewer_client.get("/").status_code == 200
    res = viewer_client.get("/login")
    assert res.status_code == 303
    assert res.headers["location"] == "/"
