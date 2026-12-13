import os

import pytest
from fastapi.testclient import TestClient


os.environ["PORTAL_LOGIN_USERNAME"] = "test-user"
os.environ["PORTAL_LOGIN_PASSWORD"] = "test-password"
os.environ["PORTAL_EXTRA_USERS"] = "{}"
os.environ["PORTAL_SESSION_SECRET"] = "test-session-secret-at-least-32-characters"
os.environ["PORTAL_COOKIE_SECURE"] = "true"
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
os.environ.pop("PORTAL_HOWGO05_PASSWORD", None)


@pytest.fixture(autouse=True)
def isolate_default_backfill_store(tmp_path, monkeypatch):
    import portal
    from backfill.routes import BackfillService
    from backfill.store import DEFAULT_STORE_PATH

    def no_business_runtime(_):
        pytest.fail("A backfill test must inject its own business runtime")

    service = portal.app.state.backfill_service
    if isinstance(service, BackfillService) and service._path == DEFAULT_STORE_PATH:
        monkeypatch.setattr(portal.app.state, "backfill_service", BackfillService(
            store_path=tmp_path / "test-runtime" / "jobs.sqlite3", runtime_factory=no_business_runtime))


@pytest.fixture
def client():
    import portal

    with TestClient(
        portal.app,
        base_url="https://testserver",
        client=("127.0.0.1", 12345),
    ) as test_client:
        yield test_client


@pytest.fixture
def authenticated_client(client):
    response = client.post(
        "/api/auth/login",
        json={"username": "test-user", "password": "test-password", "next": "/"},
    )
    assert response.status_code == 200
    return client
