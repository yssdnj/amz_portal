"""Unit and route tests for the outbound notification module and settings UI."""
from __future__ import annotations

import hashlib
import hmac
import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

import portal
from notify import (
    MAX_FEISHU_WEBHOOKS,
    NotifyConfigStore,
    NotifyService,
    WecomBotService,
)
from notify import adapters

FEISHU_1 = "https://open.feishu.cn/open-apis/bot/v2/hook/group-token-1111aaaa"
FEISHU_2 = "https://open.feishu.cn/open-apis/bot/v2/hook/group-token-2222bbbb"
WECOM_KEY = "12345678-1234-1234-1234-1234567890ab"
WECOM_URL = f"https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key={WECOM_KEY}"
CUSTOM_URL = "https://hooks.example.com/nexus/warehouse-secret-hook"


def _make_store(tmp_path) -> NotifyConfigStore:
    return NotifyConfigStore(
        config_path=tmp_path / "notify_settings.json",
        secrets_path=tmp_path / "notify_secrets.json",
    )


def test_store_multi_feishu_rename_preserves_id_and_masks_secrets(tmp_path):
    store = _make_store(tmp_path)
    saved = store.set_feishu_webhooks([
        {"id": "feishu", "name": "主控群", "url": FEISHU_1, "secret": "sec-alpha-9999"},
        {"id": "", "name": "仓库补货群", "url": FEISHU_2, "secret": "sec-beta-8888"},
    ])
    assert len(saved) == 2
    assert saved[0]["id"] == "feishu"
    assert saved[0]["name"] == "主控群"
    assert saved[0]["configured"] is True
    assert "1111aaaa" not in saved[0]["url_masked"]
    assert "sec-alpha-9999" not in json.dumps(saved, ensure_ascii=False)

    extra_id = saved[1]["id"]
    assert extra_id.startswith("feishu:")

    # Bind scene to extra Feishu ID, then rename without touching url/secret
    store.set_default_channels(["feishu"])
    store.set_scene("restock_finalized", enabled=True, use_default=False, channels=[extra_id, "email"])

    renamed = store.set_feishu_webhooks([
        {"id": "feishu", "name": "主控群", "url": None, "secret": None},
        {"id": extra_id, "name": "美西仓库发货群", "url": None, "secret": None},
    ])
    assert [item["id"] for item in renamed] == ["feishu", extra_id]
    assert renamed[1]["name"] == "美西仓库发货群"
    assert renamed[1]["configured"] is True
    assert renamed[1]["secret_set"] is True

    enabled, channels = store.resolve_scene_channels("restock_finalized")
    assert enabled is True
    assert channels == [extra_id, "email"]

    # Deleting extra Feishu prunes stale IDs from default_channels and scenes
    store.set_default_channels(["feishu", extra_id, "wecom"])
    store.set_feishu_webhooks([{"id": "feishu", "name": "主控群", "url": None, "secret": None}])
    assert store.get_default_channels() == ["feishu", "wecom"]
    _, pruned_scene_channels = store.resolve_scene_channels("restock_finalized")
    assert pruned_scene_channels == ["email"]


def test_store_rejects_invalid_feishu_and_over_limit(tmp_path):
    store = _make_store(tmp_path)
    with pytest.raises(ValueError, match="Webhook 地址非法"):
        store.set_feishu_webhooks([
            {"id": "feishu", "name": "主群", "url": "https://evil.example/hook/123"}
        ])

    with pytest.raises(ValueError, match="非法的飞书通道 ID"):
        store.set_feishu_webhooks([
            {"id": "feishu", "name": "主群", "url": FEISHU_1},
            {"id": "bad:id", "name": "坏ID", "url": FEISHU_2},
        ])

    too_many = [
        {"id": "feishu" if i == 0 else f"feishu:g{i}", "name": f"群{i}", "url": FEISHU_1}
        for i in range(MAX_FEISHU_WEBHOOKS + 1)
    ]
    with pytest.raises(ValueError, match="最多配置"):
        store.set_feishu_webhooks(too_many)


def test_store_wecom_custom_email_and_bot_masking(tmp_path):
    store = _make_store(tmp_path)

    normalized = store.set_wecom_webhook_url(WECOM_KEY)
    assert normalized == WECOM_URL
    with pytest.raises(ValueError, match="企业微信"):
        store.set_wecom_webhook_url("short")

    custom = store.set_custom_webhook(url=CUSTOM_URL, secret="custom-hmac-secret-1234")
    assert custom["configured"] is True
    assert custom["secret_set"] is True
    assert "custom-hmac-secret-1234" not in json.dumps(custom)
    # Updating URL with secret=None preserves secret
    custom2 = store.set_custom_webhook(url=CUSTOM_URL + "2", secret=None)
    assert custom2["secret_set"] is True
    assert store.get_custom_webhook(include_secrets=True)["secret"] == "custom-hmac-secret-1234"

    with pytest.raises(ValueError, match="HTTP"):
        store.set_custom_webhook(url="file:///tmp/hook")

    email = store.set_email_smtp(
        host="smtp.example.com",
        port=587,
        security="starttls",
        username="ops@example.com",
        password="smtp-secret-password",
        from_address="ops@example.com",
        to_addresses=["wh@example.com", "wh@example.com"],
    )
    assert email["configured"] is True
    assert email["password_set"] is True
    assert email["to_addresses"] == ["wh@example.com"]
    assert "smtp-secret-password" not in json.dumps(email)
    # Preserves password when password=None
    email2 = store.set_email_smtp(
        host="smtp.example.com",
        port=465,
        security="ssl",
        username="ops@example.com",
        password=None,
        from_address="ops@example.com",
        to_addresses=["wh@example.com"],
    )
    assert email2["password_set"] is True
    assert store.get_email_smtp(include_secrets=True)["password"] == "smtp-secret-password"

    with pytest.raises(ValueError, match="收件人"):
        store.set_email_smtp(
            host="smtp.example.com",
            from_address="ops@example.com",
            to_addresses=["bad-email"],
        )

    bot = store.set_wecom_bot(bot_id="aib-bot-123456", secret="bot-secret-xyz", enabled=True)
    assert bot["configured"] is True
    assert bot["enabled"] is True
    assert "bot-secret-xyz" not in json.dumps(bot)
    assert "aib-bot-123456" not in json.dumps(bot)

    snap = store.public_snapshot()
    dumped = json.dumps(snap, ensure_ascii=False)
    for raw_secret in (
        "group-token-1111aaaa",
        WECOM_KEY,
        "custom-hmac-secret-1234",
        "smtp-secret-password",
        "bot-secret-xyz",
        "aib-bot-123456",
    ):
        assert raw_secret not in dumped


def test_adapters_send_feishu_wecom_custom_email(monkeypatch):
    posted: list[dict] = []

    def fake_post(url, json=None, content=None, headers=None, timeout=None):
        posted.append({
            "url": url,
            "json": json,
            "content": content,
            "headers": headers,
        })
        if "feishu.cn" in url:
            return SimpleNamespace(status_code=200, json=lambda: {"code": 0}, text="{}")
        if "weixin.qq.com" in url:
            return SimpleNamespace(status_code=200, json=lambda: {"errcode": 0, "errmsg": "ok"}, text="{}")
        return SimpleNamespace(status_code=202, json=lambda: {}, text="ok")

    monkeypatch.setattr("httpx.post", fake_post)

    assert adapters.send_feishu(FEISHU_1, "标题", "正文", secret="feishu-sec", max_attempts=1) is True
    assert posted[0]["json"]["msg_type"] == "text"
    assert "timestamp" in posted[0]["json"]
    assert "sign" in posted[0]["json"]

    assert adapters.send_wecom_markdown(WECOM_URL, "补货通知", "中文" * 1500, max_attempts=1) is True
    wecom_md = posted[1]["json"]["markdown"]["content"]
    assert len(wecom_md.encode("utf-8")) <= 4000

    assert adapters.send_custom(
        CUSTOM_URL,
        "补货定稿",
        "SKU-1: 100",
        event_type="restock_finalized",
        data={"msku": "SKU-1", "qty": 100},
        secret="hmac-key",
        max_attempts=1,
    ) is True
    custom_req = posted[2]
    ts = custom_req["headers"]["X-NexusOps-Timestamp"]
    sig = custom_req["headers"]["X-NexusOps-Signature"]
    expected_sig = "sha256=" + hmac.new(b"hmac-key", custom_req["content"], hashlib.sha256).hexdigest()
    assert ts.isdigit()
    assert sig == expected_sig

    sent_mails = []

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            self.host = host
            self.port = port

        def ehlo(self):
            pass

        def starttls(self):
            pass

        def login(self, user, pwd):
            sent_mails.append(("login", user, pwd))

        def send_message(self, msg):
            sent_mails.append(("send", msg["Subject"], msg["To"]))

        def quit(self):
            pass

    monkeypatch.setattr("smtplib.SMTP_SSL", FakeSMTP)
    ok_mail = adapters.send_email(
        {
            "host": "smtp.example.com",
            "port": 465,
            "security": "ssl",
            "username": "ops@example.com",
            "from_address": "ops@example.com",
            "to_addresses": ["wh@example.com"],
        },
        "mail-pwd",
        "主题",
        "内容",
        max_attempts=1,
    )
    assert ok_mail is True
    assert ("login", "ops@example.com", "mail-pwd") in sent_mails
    assert ("send", "主题", "wh@example.com") in sent_mails


def test_notify_service_dispatch_and_restock_helper(tmp_path, monkeypatch):
    store = _make_store(tmp_path)
    store.set_feishu_webhooks([
        {"id": "feishu", "name": "运营群", "url": FEISHU_1, "secret": ""},
        {"id": "feishu:wh", "name": "仓库群", "url": FEISHU_2, "secret": "s2"},
    ])
    store.set_wecom_webhook_url(WECOM_KEY)
    store.set_default_channels(["feishu", "wecom"])
    store.set_scene("restock_finalized", enabled=True, use_default=False, channels=["feishu:wh"])

    calls = []
    monkeypatch.setattr(
        adapters,
        "send_feishu_card",
        lambda url, title, subtitle, md, secret="": calls.append(("feishu_card", url, title, secret, md)) or True,
    )
    monkeypatch.setattr(
        adapters,
        "send_wecom_markdown",
        lambda url, title, md: calls.append(("wecom_md", url, title)) or True,
    )

    svc = NotifyService(store)
    try:
        res = svc.notify_restock_finalized(
            marketplace="US",
            plan_code="2026-12",
            items=[{"msku": "SKU-A", "prev_qty": 120, "final_ship_qty": 200}],
            operator="alice",
            note="加急备货",
        )
        assert res["ok"] is True
        assert res["results"] == {"feishu:wh": {"status": "sent"}}
        assert len(calls) == 1
        assert calls[0][0] == "feishu_card"
        assert calls[0][1] == FEISHU_2
        assert calls[0][3] == "s2"
        assert "SKU-A" in calls[0][4]
        assert "120 → 200" in calls[0][4]
    finally:
        svc.shutdown()


def test_wecom_bot_test_connection_uses_ws_handshake(tmp_path, monkeypatch):
    store = _make_store(tmp_path)
    store.set_wecom_bot(bot_id="bot-123456", secret="bot-secret-1234", enabled=False)

    sent_frames = []

    class FakeWS:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def send(self, raw):
            sent_frames.append(json.loads(raw))

        async def recv(self):
            return json.dumps({"errcode": 0, "errmsg": "ok"})

    monkeypatch.setattr("websockets.connect", lambda *args, **kwargs: FakeWS())

    bot_svc = WecomBotService(store)
    ok, detail = bot_svc.test_connection()
    assert ok is True
    assert "鉴权成功" in detail
    assert sent_frames[0]["cmd"] == "aibot_subscribe"
    assert sent_frames[0]["body"] == {"bot_id": "bot-123456", "secret": "bot-secret-1234"}


def test_notify_routes_auth_crud_test_and_console_ui(client, monkeypatch):
    # Unauthenticated -> 401
    assert client.get("/api/notify/settings").status_code == 401

    # Limited user -> 403
    monkeypatch.setattr(portal, "LIMITED_PASSWORD", "test-limited")
    assert client.post("/api/auth/login", json={"username": "howgo05", "password": "test-limited"}).status_code == 200
    assert client.get("/api/notify/settings").status_code == 403

    # Full access user -> 200, mutations require X-Portal-Control
    assert client.post("/api/auth/login", json={"username": "test-user", "password": "test-password"}).status_code == 200
    res_init = client.get("/api/notify/settings")
    assert res_init.status_code == 200
    body_init = res_init.json()
    assert len(body_init["feishu_webhooks"]) == 1
    assert body_init["feishu_webhooks"][0]["id"] == "feishu"
    assert any(s["id"] == "restock_finalized" for s in body_init["scenes"])

    # Missing X-Portal-Control -> 403
    assert client.put("/api/notify/default-channels", json={"channels": ["feishu"]}).status_code == 403

    headers = {"X-Portal-Control": "1"}

    # Save 2 Feishu webhooks
    res_fs = client.put(
        "/api/notify/feishu-webhooks",
        headers=headers,
        json={
            "items": [
                {"id": "feishu", "name": "主群", "url": FEISHU_1, "secret": "fs-secret-1"},
                {"id": "", "name": "仓库群", "url": FEISHU_2, "secret": "fs-secret-2"},
            ]
        },
    )
    assert res_fs.status_code == 200
    feishu_list = res_fs.json()["feishu_webhooks"]
    assert len(feishu_list) == 2
    wh_id = feishu_list[1]["id"]
    assert "group-token-1111aaaa" not in res_fs.text
    assert "fs-secret-1" not in res_fs.text

    # Save WeCom, Custom, Email, WeCom Bot
    assert client.put("/api/notify/wecom-webhook", headers=headers, json={"url": WECOM_KEY}).status_code == 200
    assert client.put("/api/notify/custom-webhook", headers=headers, json={"url": CUSTOM_URL, "secret": "csec"}).status_code == 200
    assert client.put(
        "/api/notify/email-smtp",
        headers=headers,
        json={
            "host": "smtp.example.com",
            "port": 465,
            "security": "ssl",
            "username": "ops@example.com",
            "password": "epwd",
            "from_address": "ops@example.com",
            "to_addresses": ["wh@example.com"],
        },
    ).status_code == 200

    monkeypatch.setattr(portal.app.state.wecom_bot_service, "apply_credential_change", MagicMock())
    assert client.put(
        "/api/notify/wecom-bot",
        headers=headers,
        json={"bot_id": "bot-9999", "secret": "bsec-9999", "enabled": True},
    ).status_code == 200

    # Default channels & per-scene independent multi-select
    assert client.put(
        "/api/notify/default-channels",
        headers=headers,
        json={"channels": ["feishu", "wecom"]},
    ).status_code == 200

    res_scene = client.put(
        "/api/notify/scenes/restock_finalized",
        headers=headers,
        json={"enabled": True, "use_default": False, "channels": [wh_id, "email"]},
    )
    assert res_scene.status_code == 200
    assert res_scene.json()["scene"]["channels"] == [wh_id, "email"]

    # Test send endpoint across channels (mocked network)
    monkeypatch.setattr(adapters, "send_feishu", lambda *a, **k: True)
    monkeypatch.setattr(adapters, "send_wecom", lambda *a, **k: True)
    monkeypatch.setattr(adapters, "send_custom", lambda *a, **k: True)
    monkeypatch.setattr(adapters, "send_email", lambda *a, **k: True)
    monkeypatch.setattr(portal.app.state.wecom_bot_service, "test_connection", lambda: (True, "鉴权成功"))

    for ch in ("feishu", wh_id, "wecom", "custom", "email", "wecom_bot"):
        tr = client.post("/api/notify/test", headers=headers, json={"channel": ch})
        assert tr.status_code == 200
        assert tr.json()["ok"] is True

    # GET settings masks all sensitive values
    snap_res = client.get("/api/notify/settings")
    assert snap_res.status_code == 200
    for secret_str in ("group-token-1111aaaa", "fs-secret-1", WECOM_KEY, "csec", "epwd", "bsec-9999"):
        assert secret_str not in snap_res.text

    # Console page includes settings nav button & static assets
    console_html = client.get("/console/").text
    assert 'id="sidebar-settings-btn"' in console_html
    assert 'data-view="settings"' in console_html
    assert "static/settings.js" in console_html
    assert "static/settings.css" in console_html
    assert client.get("/console/static/settings.js").status_code == 200
    assert client.get("/console/static/settings.css").status_code == 200


def test_restock_save_triggers_notify_only_when_final_qty_changes(client, monkeypatch):
    assert client.post("/api/auth/login", json={"username": "test-user", "password": "test-password"}).status_code == 200
    headers = {"X-Portal-Control": "1"}

    assert client.put(
        "/api/notify/feishu-webhooks",
        headers=headers,
        json={"items": [{"id": "feishu", "name": "仓库群", "url": FEISHU_1, "secret": ""}]},
    ).status_code == 200
    assert client.put(
        "/api/notify/default-channels",
        headers=headers,
        json={"channels": ["feishu"]},
    ).status_code == 200

    dispatched: list[dict] = []

    def fake_notify_restock_finalized(**kwargs):
        dispatched.append(kwargs)
        return {"ok": True}

    monkeypatch.setattr(portal.app.state.notify_service, "notify_restock_finalized", fake_notify_restock_finalized)

    res1 = client.put(
        "/api/inventory/restock/item",
        headers=headers,
        json={
            "marketplace": "US",
            "plan_code": "2026-12",
            "msku": "SKU-TEST-1",
            "carryover_pending": 0,
            "final_ship_qty": 180,
            "shipped_this_week": 0,
            "note": "首次定稿",
        },
    )
    assert res1.status_code == 200
    assert res1.json()["notified"] is True
    assert len(dispatched) == 1
    assert dispatched[0]["items"][0]["prev_qty"] is None
    assert dispatched[0]["items"][0]["final_ship_qty"] == 180

    # Saving again with unchanged final_ship_qty should not notify
    res2 = client.put(
        "/api/inventory/restock/item",
        headers=headers,
        json={
            "marketplace": "US",
            "plan_code": "2026-12",
            "msku": "SKU-TEST-1",
            "carryover_pending": 0,
            "final_ship_qty": 180,
            "shipped_this_week": 0,
            "note": "仅改备注",
        },
    )
    assert res2.status_code == 200
    assert res2.json()["notified"] is False
    assert len(dispatched) == 1

    # Batch save changing final_ship_qty from 180 to 220 should notify
    res3 = client.put(
        "/api/inventory/restock/items",
        headers=headers,
        json={
            "marketplace": "US",
            "plan_code": "2026-12",
            "items": [
                {
                    "msku": "SKU-TEST-1",
                    "carryover_pending": 0,
                    "final_ship_qty": 220,
                    "shipped_this_week": 0,
                    "note": "二次调增",
                }
            ],
        },
    )
    assert res3.status_code == 200
    assert res3.json()["notified"] is True
    assert len(dispatched) == 2
    assert dispatched[1]["items"][0]["prev_qty"] == 180
    assert dispatched[1]["items"][0]["final_ship_qty"] == 220
