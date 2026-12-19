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


@pytest.fixture(autouse=True)
def isolate_scheduler_ledger(tmp_path, monkeypatch):
    import portal
    from scheduler.actions import Actions
    from scheduler.store import Store

    def no_task_mutation():
        pytest.fail("Tests must supply their own scheduler adapter")

    monkeypatch.setattr(portal.app.state, "scheduler_actions",
                        Actions(Store(tmp_path / "test-runtime"), no_task_mutation))


@pytest.fixture(autouse=True)
def isolate_default_audit_log(tmp_path, monkeypatch):
    import portal
    from console.audit import AuditLog

    monkeypatch.setattr(portal.app.state, "audit_log", AuditLog(tmp_path / "test-runtime" / "audit.sqlite3"))


@pytest.fixture(autouse=True)
def isolate_default_catalog_store(tmp_path, monkeypatch):
    import portal
    from catalog import CatalogService, CatalogStore

    monkeypatch.setattr(
        portal.app.state,
        "catalog_service",
        CatalogService(CatalogStore(sqlite_path=tmp_path / "test-runtime" / "catalog.sqlite3")),
    )


@pytest.fixture(autouse=True)
def isolate_default_launch_store(tmp_path, monkeypatch):
    import portal
    from catalog import LaunchWorkflowStore

    monkeypatch.setattr(
        portal.app.state,
        "launch_store",
        LaunchWorkflowStore(sqlite_path=tmp_path / "test-runtime" / "launch_workflow.sqlite3"),
    )


@pytest.fixture(autouse=True)
def isolate_default_inventory_service(tmp_path, monkeypatch):
    import portal
    from inventory import InventoryService, InventoryStore

    monkeypatch.setattr(
        portal.app.state,
        "inventory_service",
        InventoryService(
            InventoryStore(sqlite_path=tmp_path / "test-runtime" / "inventory.sqlite3"),
            catalog_store=portal.app.state.catalog_service.store,
            storage_dirs={"US": str(tmp_path / "no-storage-dir")},
        ),
    )


@pytest.fixture(autouse=True)
def isolate_default_ffc_store(tmp_path, monkeypatch):
    import portal
    from ffc import FfcStore

    store = FfcStore(
        sqlite_path=tmp_path / "test-runtime" / "ffc.sqlite3",
        catalog_store=portal.app.state.catalog_service.store,
    )
    store.init_sqlite_schema()
    monkeypatch.setattr(portal.app.state, "ffc_store", store)


@pytest.fixture(autouse=True)
def isolate_default_ads_tools_service(tmp_path, monkeypatch):
    import portal
    from ads_tools import AdsToolsService

    def no_live_ads(*args, **kwargs):
        raise RuntimeError("测试必须注入假的 AmazonAds 客户端")

    monkeypatch.setattr(
        portal.app.state,
        "ads_tools_service",
        AdsToolsService(
            profiles_cache_path=tmp_path / "test-runtime" / "ads_tools" / "profiles.json",
            creative_assets_dir=tmp_path / "test-runtime" / "ads_tools" / "creative_assets",
            meta_store_path=tmp_path / "test-runtime" / "ads_tools" / "creative_assets_meta.sqlite3",
            ads_factory=no_live_ads,
        ),
    )


@pytest.fixture(autouse=True)
def isolate_default_notify_service(tmp_path, monkeypatch):
    import portal
    from notify import NotifyConfigStore, NotifyService, WecomBotService

    store = NotifyConfigStore(
        config_path=tmp_path / "test-runtime" / "notify_settings.json",
        secrets_path=tmp_path / "test-runtime" / "notify_secrets.json",
    )
    bot_svc = WecomBotService(store)
    monkeypatch.setattr(bot_svc, "boot_check", lambda: None)
    svc = NotifyService(store, wecom_bot_service=bot_svc)
    monkeypatch.setattr(portal.app.state, "notify_store", store)
    monkeypatch.setattr(portal.app.state, "wecom_bot_service", bot_svc)
    monkeypatch.setattr(portal.app.state, "notify_service", svc)
    yield
    svc.shutdown()
    bot_svc.stop()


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
