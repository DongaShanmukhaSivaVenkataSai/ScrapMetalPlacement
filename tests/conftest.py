import pytest
from fastapi.testclient import TestClient

from problem2.core.auth import AuthService, Role, UserStore
from problem2.core.engine import ScrapPlacementEngine
from problem2.simulation.des_engine import DESEngine
from problem2.vision.audit import AuditStore
from problem2.simulation.gps import GpsTracker
from problem2.vision.cctv import CameraHub
from problem2.web import app as web_app
from problem2.web import auth as web_auth

TEST_PASSWORD = "correct-horse-42"


@pytest.fixture
def auth_service(monkeypatch):
    """In-memory auth service: never touches problem2/data/users.json."""
    svc = AuthService(user_store=UserStore(path=None))
    monkeypatch.setattr(web_auth, "service", svc)
    return svc


@pytest.fixture
def isolated_engine(monkeypatch):
    """Swaps the app's engines, audit log, camera list and GPS settings for in-memory ones (protects data/ files)."""
    engine = ScrapPlacementEngine(state_file=None)
    audits = AuditStore(path=None)  # protects data/audit_log.jsonl
    monkeypatch.setattr(web_app, "engine", engine)
    monkeypatch.setattr(web_app, "audit_store", audits)
    monkeypatch.setattr(web_app, "des_engine", DESEngine(placement_engine=engine, audit_store=audits))
    monkeypatch.setattr(web_app, "cctv_hub", CameraHub(path=None))  # protects data/cameras.json
    monkeypatch.setattr(web_app, "gps_tracker", GpsTracker(path=None))  # protects data/gps.json
    return engine


@pytest.fixture
def anon_client(auth_service, isolated_engine):
    return TestClient(web_app.app, follow_redirects=False)


@pytest.fixture
def make_client(auth_service, isolated_engine):
    """Factory: creates a user with the given role and returns a signed-in client."""

    def _make(role: Role = Role.OPERATOR, username: str = None) -> TestClient:
        username = username or f"{role.value}-user"
        auth_service.users.create_user(username, TEST_PASSWORD, role)
        client = TestClient(web_app.app, follow_redirects=False)
        res = client.post("/api/auth/login", json={"username": username, "password": TEST_PASSWORD})
        assert res.status_code == 200, res.text
        return client

    return _make


@pytest.fixture
def admin_client(make_client):
    return make_client(Role.ADMIN)


@pytest.fixture
def operator_client(make_client):
    return make_client(Role.OPERATOR)


@pytest.fixture
def viewer_client(make_client):
    return make_client(Role.VIEWER)
