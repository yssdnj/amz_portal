"""FastAPI routes and zero-intrusion ASGI mount for ads_dashboard/ads_funnel."""
from __future__ import annotations

import importlib
import json
import logging
import os
from pathlib import Path
import re
import sys
import threading
from typing import Any, Callable
from urllib.parse import parse_qs, quote

import anyio
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.routing import get_route_path
from starlette.types import Message, Receive, Scope, Send

logger = logging.getLogger(__name__)

AMAZON_ADS_SOURCE = "amazon_ads_api"
_CAPABILITIES_RE = re.compile(rb"(const REPORT_SOURCE_CAPABILITIES\s*=\s*)(\[[^\r\n]*\])(;)")


def _json_script_bytes(value: Any) -> bytes:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    escaped = text.translate(
        str.maketrans(
            {
                "<": r"\u003c",
                ">": r"\u003e",
                "&": r"\u0026",
                "\u2028": r"\u2028",
                "\u2029": r"\u2029",
            }
        )
    )
    return escaped.encode("utf-8")


def _filter_amazon_source_html(body: bytes) -> bytes:
    def _replace(match: re.Match[bytes]) -> bytes:
        try:
            caps = json.loads(match.group(2).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return match.group(0)
        if not isinstance(caps, list):
            return match.group(0)
        filtered = [c for c in caps if isinstance(c, dict) and c.get("id") == AMAZON_ADS_SOURCE]
        return match.group(1) + _json_script_bytes(filtered) + match.group(3)

    return _CAPABILITIES_RE.sub(_replace, body, count=1)


def _filter_amazon_sources_json(body: bytes) -> bytes:
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return body
    if isinstance(payload, dict) and isinstance(payload.get("sources"), list):
        payload["sources"] = [
            s for s in payload["sources"]
            if isinstance(s, dict) and s.get("id") == AMAZON_ADS_SOURCE
        ]
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return body


def resolve_ads_funnel_dir(ads_funnel_dir: Path | str | None = None) -> Path:
    """Resolve the sibling ads_dashboard/ads_funnel directory without modifying it."""
    if ads_funnel_dir is not None:
        return Path(ads_funnel_dir).resolve()
    override = os.environ.get("PORTAL_ADS_FUNNEL_DIR")
    if override:
        return Path(override).resolve()
    projects_root = Path(
        os.environ.get("PORTAL_PROJECTS_ROOT", Path(__file__).resolve().parents[2])
    )
    return (projects_root / "ads_dashboard" / "ads_funnel").resolve()


class AdsSubappManager:
    """Manages lazy initialization and status reporting for ads_funnel's FastAPI app."""

    def __init__(self, funnel_dir: Path | str | None = None) -> None:
        self.funnel_dir = resolve_ads_funnel_dir(funnel_dir)
        self.api_main: Any = None
        self.subapp: Any = None
        self.load_error: str | None = None
        self._init_lock = threading.Lock()
        self._initialized = False
        self._load_subapp()

    def _load_subapp(self) -> None:
        entry = self.funnel_dir / "api" / "main.py"
        if not entry.is_file():
            self.load_error = f"未找到广告漏斗分析入口: {entry}"
            logger.warning("%s", self.load_error)
            return
        funnel_str = str(self.funnel_dir)
        if funnel_str not in sys.path:
            sys.path.insert(0, funnel_str)
        try:
            module = importlib.import_module("api.main")
            subapp = getattr(module, "app", None)
            if subapp is None:
                raise RuntimeError("api.main 未导出 FastAPI app 实例")
            self.api_main = module
            self.subapp = subapp
            self.load_error = None
        except Exception as exc:
            self.load_error = f"加载广告漏斗分析模块失败: {exc}"
            logger.exception("Failed to load ads_funnel app from %s", self.funnel_dir)

    def ensure_initialized(self) -> bool:
        """Run ads_funnel's lifespan DB initialization once (thread-safe, idempotent)."""
        if self._initialized or self.api_main is None:
            return self._initialized
        with self._init_lock:
            if self._initialized:
                return True
            try:
                self.api_main.db.init_db()
                self.api_main.market_monitor_repository.init_market_db(seed_defaults=True)
                self._initialized = True
                return True
            except Exception:
                logger.exception("Failed to initialize ads_funnel database tables")
                return False

    def summary(self) -> dict[str, Any]:
        """Return Amazon Ads API summary metrics for the console sidebar and topbar."""
        if self.subapp is None or self.api_main is None:
            return {
                "available": False,
                "data_source": AMAZON_ADS_SOURCE,
                "mounted_path": "../ads-funnel/",
                "funnel_dir": str(self.funnel_dir),
                "report_count": 0,
                "reports_by_country": {},
                "db_ready": False,
                "error": self.load_error or "广告漏斗分析模块未就绪",
            }
        try:
            self.ensure_initialized()
            reports = self.api_main.db.list_reports(data_source=AMAZON_ADS_SOURCE) or []
            by_country: dict[str, int] = {}
            for item in reports:
                country = str((item or {}).get("country") or "").strip().upper()
                if country:
                    by_country[country] = by_country.get(country, 0) + 1
            return {
                "available": True,
                "data_source": AMAZON_ADS_SOURCE,
                "mounted_path": "../ads-funnel/",
                "funnel_dir": str(self.funnel_dir),
                "report_count": len(reports),
                "reports_by_country": by_country,
                "db_ready": True,
                "error": None,
            }
        except Exception as exc:
            logger.warning("Failed to query ads_funnel summary: %s", exc)
            return {
                "available": True,
                "data_source": AMAZON_ADS_SOURCE,
                "mounted_path": "../ads-funnel/",
                "funnel_dir": str(self.funnel_dir),
                "report_count": 0,
                "reports_by_country": {},
                "db_ready": False,
                "error": f"广告数据库暂不可用: {exc}",
            }


async def _forward_with_body_transform(
    subapp: Any,
    scope: Scope,
    receive: Receive,
    send: Send,
    transform: Callable[[bytes], bytes],
) -> None:
    """Buffer a 200 HTTP response from subapp, transform its body, and emit updated headers."""
    start_message: Message | None = None
    body_chunks: list[bytes] = []

    async def capture_send(message: Message) -> None:
        nonlocal start_message
        if message["type"] == "http.response.start":
            start_message = message
            return
        if message["type"] == "http.response.body":
            body_chunks.append(message.get("body", b""))
            if not message.get("more_body", False):
                assert start_message is not None
                raw_body = b"".join(body_chunks)
                status = start_message.get("status", 200)
                new_body = transform(raw_body) if status == 200 else raw_body
                headers = [
                    (k, v)
                    for k, v in start_message.get("headers", [])
                    if k.lower() != b"content-length"
                ]
                headers.append((b"content-length", str(len(new_body)).encode("ascii")))
                await send({**start_message, "headers": headers})
                await send({"type": "http.response.body", "body": new_body, "more_body": False})
            return
        await send(message)

    await subapp(scope, receive, capture_send)


def install_ads_routes(
    app: FastAPI,
    *,
    session_username: Callable[[Request], str | None],
    require_full_access: Callable[[Request], str],
    external_prefix: Callable[[Request], str],
    ads_funnel_dir: Path | str | None = None,
) -> None:
    """Mount ads_funnel (Amazon Ads API source only) under /ads-funnel/ with portal auth."""
    manager = AdsSubappManager(ads_funnel_dir)
    app.state.ads_manager = manager

    @app.get("/api/ads/summary")
    def ads_summary(request: Request):
        require_full_access(request)
        active_manager = getattr(app.state, "ads_manager", manager)
        return JSONResponse(active_manager.summary(), headers={"Cache-Control": "no-store"})

    @app.get("/ads-funnel")
    def ads_funnel_redirect(request: Request):
        prefix = external_prefix(request)
        query = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(f"{prefix}/ads-funnel/{query}", status_code=308)

    class _ProtectedAdsApp:
        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            active_manager = getattr(app.state, "ads_manager", manager)
            if scope["type"] != "http":
                if active_manager.subapp is not None:
                    await active_manager.subapp(scope, receive, send)
                return

            request = Request(scope, receive)
            subpath = get_route_path(scope) or "/"
            username = session_username(request)
            if username is None:
                if subpath in ("", "/"):
                    prefix = external_prefix(request)
                    raw_next = f"{prefix}/ads-funnel/"
                    if request.url.query:
                        raw_next = f"{raw_next}?{request.url.query}"
                    resp = RedirectResponse(
                        f"{prefix}/login?next={quote(raw_next, safe='/')}",
                        status_code=302,
                    )
                else:
                    resp = JSONResponse({"detail": "请先登录"}, status_code=401)
                await resp(scope, receive, send)
                return

            try:
                require_full_access(request)
            except HTTPException as exc:
                resp = JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
                await resp(scope, receive, send)
                return

            if active_manager.subapp is None:
                resp = JSONResponse(
                    {"detail": active_manager.load_error or "广告漏斗分析模块未就绪"},
                    status_code=503,
                )
                await resp(scope, receive, send)
                return

            # Enforce Amazon Ads API source only for portal integration without touching upstream code.
            if subpath == "/api/import" or subpath.startswith("/api/import/"):
                resp = JSONResponse(
                    {"detail": "中台仅启用 Amazon Ads API 数据源，已禁用领星导入"},
                    status_code=403,
                )
                await resp(scope, receive, send)
                return

            qs = parse_qs(scope.get("query_string", b"").decode("latin-1"), keep_blank_values=True)
            requested_sources = qs.get("source")
            if requested_sources and any(val != AMAZON_ADS_SOURCE for val in requested_sources):
                resp = JSONResponse(
                    {"detail": "中台当前仅启用 Amazon Ads API 数据源"},
                    status_code=422,
                )
                await resp(scope, receive, send)
                return
            if subpath in ("", "/") and "id" in qs:
                resp = JSONResponse(
                    {"detail": "中台当前仅启用 Amazon Ads API 数据源"},
                    status_code=422,
                )
                await resp(scope, receive, send)
                return

            if not (subpath == "/static" or subpath.startswith("/static/")):
                await anyio.to_thread.run_sync(active_manager.ensure_initialized)

            if subpath in ("", "/"):
                await _forward_with_body_transform(
                    active_manager.subapp, scope, receive, send, _filter_amazon_source_html
                )
                return
            if subpath == "/api/reports/sources":
                await _forward_with_body_transform(
                    active_manager.subapp, scope, receive, send, _filter_amazon_sources_json
                )
                return

            await active_manager.subapp(scope, receive, send)

    app.mount("/ads-funnel", _ProtectedAdsApp(), name="ads_funnel")
