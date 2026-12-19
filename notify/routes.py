"""FastAPI routes for notification channel settings and diagnostic tests."""
from __future__ import annotations

from typing import Callable, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

from .service import NotifyService
from .store import BUILTIN_SCENE_MAP, NotifyConfigStore, is_valid_test_channel


def _check_same_origin(request: Request) -> None:
    origin = request.headers.get("origin")
    if request.headers.get("x-portal-control") != "1" or (
        origin and urlsplit(origin).hostname != request.url.hostname
    ):
        raise HTTPException(403, "不允许跨站操作")


class FeishuWebhookItemIn(BaseModel):
    id: str = ""
    name: str = ""
    url: str | None = None
    secret: str | None = None


class FeishuWebhooksIn(BaseModel):
    items: list[FeishuWebhookItemIn]


class WecomWebhookIn(BaseModel):
    url: str | None = None


class CustomWebhookIn(BaseModel):
    url: str | None = None
    secret: str | None = None


class EmailSmtpIn(BaseModel):
    host: str = ""
    port: int = Field(default=465, ge=1, le=65535)
    security: Literal["ssl", "starttls", "none"] = "ssl"
    username: str = ""
    password: str | None = None
    from_address: str = ""
    to_addresses: list[str] = Field(default_factory=list)


class WecomBotIn(BaseModel):
    bot_id: str | None = None
    secret: str | None = None
    enabled: bool = True


class WecomBotToggleIn(BaseModel):
    enabled: bool


class DefaultChannelsIn(BaseModel):
    channels: list[str] = Field(default_factory=list)


class SceneRuleIn(BaseModel):
    enabled: bool | None = None
    use_default: bool | None = None
    channels: list[str] | None = None


class WebhookTestIn(BaseModel):
    channel: str

    @field_validator("channel")
    @classmethod
    def _validate_channel(cls, value: str) -> str:
        if not is_valid_test_channel(value):
            raise ValueError(f"unsupported channel: {value}")
        return value


def install_notify_routes(
    app: FastAPI,
    *,
    require_full_access: Callable[[Request], str],
    record_audit: Callable[[str, str, str, str, str], None],
) -> None:
    """Register notification settings and test endpoints under /api/notify."""
    router = APIRouter(prefix="/api/notify", tags=["notify"])

    def _svc(request: Request) -> NotifyService:
        return request.app.state.notify_service

    def _store(request: Request) -> NotifyConfigStore:
        return _svc(request).store

    def _bot_status(request: Request) -> dict | None:
        bot = getattr(request.app.state, "wecom_bot_service", None)
        return bot.status() if bot is not None else None

    @router.get("/settings")
    def get_notify_settings(request: Request):
        require_full_access(request)
        payload = _store(request).public_snapshot(wecom_bot_status=_bot_status(request))
        return JSONResponse(payload, headers={"Cache-Control": "no-store"})

    @router.put("/default-channels")
    def update_default_channels(payload: DefaultChannelsIn, request: Request):
        username = require_full_access(request)
        _check_same_origin(request)
        saved = _store(request).set_default_channels(payload.channels)
        record_audit(username, "notify", "default_channels", "ok", f"channels={','.join(saved) or 'none'}")
        return JSONResponse({"ok": True, "default_channels": saved}, headers={"Cache-Control": "no-store"})

    @router.put("/scenes/{scene_id}")
    def update_scene_rule(scene_id: str, payload: SceneRuleIn, request: Request):
        username = require_full_access(request)
        _check_same_origin(request)
        if scene_id not in BUILTIN_SCENE_MAP:
            raise HTTPException(404, f"未知业务场景: {scene_id}")
        try:
            saved = _store(request).set_scene(
                scene_id,
                enabled=payload.enabled,
                use_default=payload.use_default,
                channels=payload.channels,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
        record_audit(
            username,
            f"notify:{scene_id}",
            "scene_rule",
            "ok",
            f"enabled={saved['enabled']} use_default={saved['use_default']}",
        )
        return JSONResponse(
            {"ok": True, "scene": saved, "scenes": _store(request).get_scenes()},
            headers={"Cache-Control": "no-store"},
        )

    @router.put("/feishu-webhooks")
    def update_feishu_webhooks(payload: FeishuWebhooksIn, request: Request):
        username = require_full_access(request)
        _check_same_origin(request)
        store = _store(request)
        try:
            saved = store.set_feishu_webhooks([item.model_dump() for item in payload.items])
        except ValueError as exc:
            record_audit(username, "notify:feishu", "update", "rejected", str(exc))
            raise HTTPException(400, str(exc)) from None
        record_audit(username, "notify:feishu", "update", "ok", f"count={len(saved)}")
        return JSONResponse(
            {
                "ok": True,
                "feishu_webhooks": saved,
                "default_channels": store.get_default_channels(),
                "scenes": store.get_scenes(),
            },
            headers={"Cache-Control": "no-store"},
        )

    @router.put("/wecom-webhook")
    def update_wecom_webhook(payload: WecomWebhookIn, request: Request):
        username = require_full_access(request)
        _check_same_origin(request)
        store = _store(request)
        try:
            store.set_wecom_webhook_url(payload.url)
        except ValueError as exc:
            record_audit(username, "notify:wecom", "update", "rejected", str(exc))
            raise HTTPException(400, str(exc)) from None
        snap = store.public_snapshot(wecom_bot_status=_bot_status(request))["wecom"]
        record_audit(username, "notify:wecom", "update", "ok", f"configured={snap['configured']}")
        return JSONResponse({"ok": True, "wecom": snap}, headers={"Cache-Control": "no-store"})

    @router.put("/custom-webhook")
    def update_custom_webhook(payload: CustomWebhookIn, request: Request):
        username = require_full_access(request)
        _check_same_origin(request)
        store = _store(request)
        try:
            snap = store.set_custom_webhook(url=payload.url, secret=payload.secret)
        except ValueError as exc:
            record_audit(username, "notify:custom", "update", "rejected", str(exc))
            raise HTTPException(400, str(exc)) from None
        record_audit(username, "notify:custom", "update", "ok", f"configured={snap['configured']}")
        return JSONResponse({"ok": True, "custom": snap}, headers={"Cache-Control": "no-store"})

    @router.put("/email-smtp")
    def update_email_smtp(payload: EmailSmtpIn, request: Request):
        username = require_full_access(request)
        _check_same_origin(request)
        store = _store(request)
        try:
            snap = store.set_email_smtp(
                host=payload.host,
                port=payload.port,
                security=payload.security,
                username=payload.username,
                password=payload.password,
                from_address=payload.from_address,
                to_addresses=payload.to_addresses,
            )
        except ValueError as exc:
            record_audit(username, "notify:email", "update", "rejected", str(exc))
            raise HTTPException(400, str(exc)) from None
        record_audit(username, "notify:email", "update", "ok", f"configured={snap['configured']}")
        return JSONResponse({"ok": True, "email": snap}, headers={"Cache-Control": "no-store"})

    @router.put("/wecom-bot")
    def update_wecom_bot(payload: WecomBotIn, request: Request):
        username = require_full_access(request)
        _check_same_origin(request)
        store = _store(request)
        snap = store.set_wecom_bot(
            bot_id=payload.bot_id,
            secret=payload.secret,
            enabled=payload.enabled,
        )
        bot = getattr(request.app.state, "wecom_bot_service", None)
        status = {}
        if bot is not None:
            bot.apply_credential_change()
            status = bot.status()
        record_audit(username, "notify:wecom_bot", "update", "ok", f"configured={snap['configured']} enabled={snap['enabled']}")
        return JSONResponse(
            {"ok": True, "wecom_bot": {**snap, "status": status}},
            headers={"Cache-Control": "no-store"},
        )

    @router.put("/wecom-bot/toggle")
    def toggle_wecom_bot(payload: WecomBotToggleIn, request: Request):
        username = require_full_access(request)
        _check_same_origin(request)
        store = _store(request)
        snap = store.set_wecom_bot(enabled=payload.enabled)
        bot = getattr(request.app.state, "wecom_bot_service", None)
        status = {}
        if bot is not None:
            bot.apply_credential_change()
            status = bot.status()
        record_audit(username, "notify:wecom_bot", "toggle", "ok", f"enabled={snap['enabled']}")
        return JSONResponse(
            {"ok": True, "wecom_bot": {**snap, "status": status}},
            headers={"Cache-Control": "no-store"},
        )

    @router.post("/test")
    def test_notify_channel(payload: WebhookTestIn, request: Request):
        username = require_full_access(request)
        _check_same_origin(request)
        result = _svc(request).test_channel(payload.channel)
        record_audit(
            username,
            f"notify:{payload.channel}",
            "test",
            "ok" if result.get("ok") else "failed",
            str(result.get("detail") or "")[:120],
        )
        return JSONResponse(result, headers={"Cache-Control": "no-store"})

    app.include_router(router)
