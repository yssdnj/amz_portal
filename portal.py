from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from dotenv import load_dotenv
from contextlib import asynccontextmanager
from html import escape
import json
import logging
import os
from pathlib import Path
import platform
import secrets
import socket
from urllib.parse import quote, unquote, urlsplit
from uuid import NAMESPACE_URL, uuid5
import uvicorn
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from backfill.routes import BackfillService, install_backfill_routes
from login_page import render_login_page
from portal_theme import apply_theme
from third_party_page import SOURCES, render_source
from service_control import PROJECT_CONFIG, ServiceController
from scheduled_tasks import ScheduledTaskMonitor
from scheduler import install_scheduler_routes
from schedule_panel import apply_schedule_panel
from backfill_panel import apply_backfill_panel
from registry import REGISTRY, web_services
from console import install_console_routes
from console.audit import AuditLog
from catalog import CatalogService, default_catalog_store, install_catalog_routes
from inventory import InventoryService, default_inventory_store, install_inventory_routes
from launch import default_launch_store, install_launch_routes
from ads import install_ads_routes
from ads_tools import AdsToolsService, install_ads_tools_routes
from ffc import default_ffc_store, install_ffc_routes
from promotions import PromotionCatalogStore, PromotionsStore, install_promotions_routes
from notify import NotifyConfigStore, NotifyService, WecomBotService, install_notify_routes


load_dotenv(Path(__file__).with_name(".env"))


def required_setting(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing required environment variable: {name}")
    return value


def parse_cookie_secure(value: str | None) -> bool:
    if value is None:
        return False
    normalized = value.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise RuntimeError(
        "PORTAL_COOKIE_SECURE must be true/false, yes/no, on/off, or 1/0"
    )


def load_extra_users(value: str | None, primary_username: str) -> dict[str, str]:
    if not value:
        return {}

    def unique_object(pairs):
        result = {}
        for key, password in pairs:
            if key in result:
                raise ValueError
            result[key] = password
        return result

    try:
        accounts = json.loads(value, object_pairs_hook=unique_object)
        if not isinstance(accounts, dict) or primary_username in accounts:
            raise ValueError
        if any(not username or not isinstance(password, str) or not password
               for username, password in accounts.items()):
            raise ValueError
    except (ValueError, TypeError, RecursionError):
        raise RuntimeError("Invalid PORTAL_EXTRA_USERS configuration") from None
    return accounts


def user_id_for(username: str) -> str:
    return str(uuid5(NAMESPACE_URL, "urn:amz-portal:user:" + username))


LOGIN_USERNAME = required_setting("PORTAL_LOGIN_USERNAME")
LOGIN_USER_ID = user_id_for(LOGIN_USERNAME)
LOGIN_PASSWORD = required_setting("PORTAL_LOGIN_PASSWORD")
EXTRA_USERS = load_extra_users(os.environ.get("PORTAL_EXTRA_USERS"), LOGIN_USERNAME)
LIMITED_USER = "howgo05"
LIMITED_PASSWORD = os.environ.get("PORTAL_HOWGO05_PASSWORD")
if LOGIN_USERNAME == LIMITED_USER or (LIMITED_PASSWORD and LIMITED_USER in EXTRA_USERS):
    raise RuntimeError("Restricted account cannot also be configured in another role")
SESSION_SECRET = required_setting("PORTAL_SESSION_SECRET")
COOKIE_SECURE = parse_cookie_secure(os.environ.get("PORTAL_COOKIE_SECURE"))


def configured_accounts() -> dict[str, str]:
    accounts = {LOGIN_USERNAME: LOGIN_PASSWORD, **EXTRA_USERS}
    if LIMITED_PASSWORD:
        accounts[LIMITED_USER] = LIMITED_PASSWORD
    return accounts


@asynccontextmanager
async def portal_lifespan(app):
    app.state.backfill_service.startup()
    app.state.catalog_service.start_auto_scheduler()
    app.state.wecom_bot_service.boot_check()
    try:
        yield
    finally:
        app.state.wecom_bot_service.stop()
        app.state.notify_service.shutdown()
        app.state.catalog_service.stop_auto_scheduler()


app = FastAPI(title="整合入口 - Amazon Tools Portal", lifespan=portal_lifespan)
app.state.audit_log = AuditLog(Path(__file__).resolve().parent / ".portal-runtime" / "audit.sqlite3")
app.state.catalog_service = CatalogService(default_catalog_store())
app.state.inventory_service = InventoryService(default_inventory_store(), catalog_store=app.state.catalog_service.store)
app.state.launch_store = default_launch_store()
app.state.ads_tools_service = AdsToolsService()
app.state.notify_store = NotifyConfigStore()
app.state.wecom_bot_service = WecomBotService(app.state.notify_store)
app.state.notify_service = NotifyService(
    app.state.notify_store,
    wecom_bot_service=app.state.wecom_bot_service,
)
app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    session_cookie="amazon_portal_session",
    max_age=12 * 60 * 60,
    path="/",
    same_site="lax",
    https_only=COOKIE_SECURE,
)


class LoginRequest(BaseModel):
    username: str
    password: str
    next: str | None = None

SERVICES = web_services(REGISTRY)

controller = ServiceController(
    {key: {**service, **PROJECT_CONFIG[key]} for key, service in SERVICES.items()},
    os.environ.get("PORTAL_PROJECTS_ROOT", Path(__file__).resolve().parent.parent),
    Path(__file__).resolve().parent / ".portal-runtime",
)
schedule_monitor = ScheduledTaskMonitor({
    key: {"name": service["name"], "root": str(controller.project_dir(key))}
    for key, service in SERVICES.items()
})


def is_port_open(port: int, host: str = "127.0.0.1", timeout: float = 0.2) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def get_service_statuses() -> dict[str, dict[str, object]]:
    return {
        key: {
            "name": service["name"],
            "port": service["port"],
            "online": is_port_open(service["port"]),
            **controller.details(key),
        }
        for key, service in SERVICES.items()
    }

BASE_HTML = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>整合入口 · Amazon Tools</title>
__THEME_CSS__
__THEME_INIT__
<style>
*, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

body {
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Hiragino Sans GB", sans-serif;
  background: var(--page-bg);
  color: var(--text);
  min-height: 100vh;
  display: flex;
  flex-direction: column;
}

/* ── Topbar ── */
.topbar {
  background: var(--topbar-bg);
  padding: 16px 32px;
  border-bottom: 1px solid rgba(59, 130, 246, 0.2);
  display: flex;
  align-items: center;
  gap: 14px;
  position: sticky;
  top: 0;
  z-index: 10;
}
.topbar-logo { font-size: 22px; line-height: 1; }
.topbar-title {
  font-size: 17px;
  font-weight: 700;
  letter-spacing: 0;
  white-space: nowrap;
  color: var(--heading);
}
.topbar-sub {
  font-size: 11px;
  color: var(--subtle);
  margin-left: 8px;
  letter-spacing: 0;
}
.topbar-actions { display: flex; align-items: center; gap: 10px; margin-left: auto; min-width: 0; }
.current-user { min-width: 0; max-width: 180px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 13px; color: var(--muted); }
.console-link { font-size: 12px; color: var(--accent); text-decoration: none; padding: 5px 10px; border: 1px solid var(--border); border-radius: 6px; white-space: nowrap; }
.console-link:hover { background: var(--hover-bg); }
@media (max-width: 540px) {
  .topbar { padding: 12px 16px; gap: 8px; }
  .topbar-sub { display: none; }
  .topbar-title { font-size: 14px; }
  .topbar-actions { gap: 8px; }
}
.logout-button {
  width: 34px;
  height: 34px;
  flex: 0 0 34px;
  display: grid;
  place-items: center;
  border: 1px solid var(--border);
  border-radius: 6px;
  background: transparent;
  color: var(--muted);
}
.logout-button:hover { color: var(--heading); background: var(--hover-bg); }
.logout-button svg { width: 17px; height: 17px; }

/* ── Hero ── */
.hero {
  text-align: center;
  padding: 52px 24px 36px;
}
.hero h2 {
  font-size: 26px;
  font-weight: 700;
  color: var(--heading);
  margin-bottom: 8px;
  letter-spacing: 0;
}
.hero p {
  font-size: 13px;
  color: var(--subtle);
}

/* ── Grid ── */
.grid {
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  gap: 20px;
  max-width: 1080px;
  margin: 0 auto;
  padding: 0 24px 64px;
  width: 100%;
}
@media (max-width: 860px) { .grid { grid-template-columns: repeat(2, 1fr); } }
@media (max-width: 540px) { .grid { grid-template-columns: 1fr; } }

/* ── Card base ── */
.card {
  background: var(--surface);
  border: 1px solid var(--soft-border);
  border-radius: 14px;
  padding: 28px 24px 24px;
  position: relative;
  overflow: hidden;
}

/* Active card (clickable) */
a.card {
  display: block;
  text-decoration: none;
  color: inherit;
  cursor: pointer;
  transition: transform 0.22s ease, box-shadow 0.22s ease, border-color 0.22s ease;
}
a.card::before {
  content: '';
  position: absolute;
  top: 0; left: 24px; right: 24px;
  height: 2px;
  background: linear-gradient(90deg, transparent, var(--blue), transparent);
  opacity: 0;
  transition: opacity 0.22s;
}
a.card:hover {
  transform: translateY(-5px);
  box-shadow: 0 16px 48px rgba(59, 130, 246, 0.16);
  border-color: rgba(59, 130, 246, 0.5);
}
a.card:hover::before { opacity: 1; }
a.card:hover .card-icon { transform: scale(1.12); }

/* Arrow indicator on active cards */
a.card .card-arrow {
  position: absolute;
  bottom: 20px; right: 20px;
  font-size: 14px;
  color: var(--subtle);
  transition: color 0.22s, transform 0.22s;
}
a.card:hover .card-arrow {
  color: var(--blue);
  transform: translate(2px, -2px);
}

/* Coming-soon card */
div.card {
  cursor: not-allowed;
}
div.card .card-icon { opacity: 0.55; filter: grayscale(0.25); }
div.card .card-name { color: var(--muted); }

/* ── Card internals ── */
.card-icon {
  font-size: 38px;
  display: block;
  margin-bottom: 16px;
  line-height: 1;
  transition: transform 0.22s;
}
.card-icon img { display: block; width: 38px; height: 38px; border-radius: 8px; }
.card-name {
  font-size: 17px;
  font-weight: 700;
  color: var(--heading);
  margin-bottom: 4px;
}
.card-sub {
  font-size: 10px;
  color: var(--subtle);
  text-transform: uppercase;
  letter-spacing: 0;
  margin-bottom: 14px;
  font-weight: 600;
}
.card-desc {
  font-size: 13px;
  color: var(--muted);
  line-height: 1.65;
}

/* ── Badges ── */
.badge {
  position: absolute;
  top: 16px; right: 16px;
  font-size: 10px;
  font-weight: 700;
  padding: 3px 9px;
  border-radius: 20px;
  letter-spacing: 0;
}
.badge-live {
  background: var(--blue-bg);
  color: var(--blue);
  border: 1px solid rgba(59, 130, 246, 0.28);
}
.badge-checking {
  background: rgba(148, 163, 184, 0.1);
  color: var(--muted);
  border: 1px solid rgba(148, 163, 184, 0.22);
}
.badge-offline {
  background: var(--red-bg);
  color: var(--red);
  border: 1px solid rgba(239, 68, 68, 0.25);
}
.badge-soon {
  background: var(--gold-bg);
  color: var(--gold);
  border: 1px solid rgba(212, 168, 67, 0.28);
}

/* ── Footer ── */
.footer {
  margin-top: auto;
  text-align: center;
  padding: 20px 24px;
  font-size: 11px;
  color: var(--subtle);
  border-top: 1px solid var(--surface);
}

.service-card { padding: 0; display: flex; flex-direction: column; }
.service-card:hover { border-color: rgba(59, 130, 246, 0.5); }
.card-link { display: block; padding: 28px 24px 24px; color: inherit; text-decoration: none; flex: 1; }
.card-link .card-arrow { float: right; color: var(--subtle); }
.card-link:focus-visible, button:focus-visible { outline: 2px solid var(--blue); outline-offset: -3px; }
.service-controls { display: flex; align-items: center; gap: 10px; padding: 12px 24px; border-top: 1px solid var(--soft-border); }
button { font: inherit; cursor: pointer; }
button:disabled { cursor: not-allowed; opacity: 0.45; }
.service-switch { width: 42px; height: 24px; flex: 0 0 42px; border: 1px solid var(--subtle); border-radius: 20px; background: var(--switch-off); padding: 3px; }
.switch-thumb { display: block; width: 16px; height: 16px; background: var(--switch-thumb); border-radius: 50%; transition: transform 0.15s; }
.service-switch[aria-checked="true"] { background: var(--success-bg); border-color: var(--success-border); }
.service-switch[aria-checked="true"] .switch-thumb { transform: translateX(17px); }
.control-label { font-size: 12px; color: var(--muted); }
.restart-wrap { margin-left: auto; display: inline-flex; }
.restart-button { width: 34px; height: 34px; display: grid; place-items: center; border: 1px solid var(--border); border-radius: 6px; color: var(--text); background: transparent; }
.restart-button:not(:disabled):hover { color: var(--heading); background: var(--hover-bg); }
.restart-button svg { width: 17px; height: 17px; }
.service-message { color: var(--red); font-size: 12px; line-height: 1.6; padding: 0 24px 12px; overflow-wrap: anywhere; }
.service-message:empty { display: none; }
.source-row .service-controls { padding: 7px 12px; gap: 6px; flex-wrap: wrap; }
.source-row .source-name { font-size: 12px; font-weight: 600; }
.source-row .badge { position: static; white-space: nowrap; }
.source-row .control-label { display: none; }
dialog { margin: auto; width: min(420px, calc(100% - 32px)); max-height: calc(100% - 32px); overflow: auto; background: var(--dialog-bg); color: var(--text); border: 1px solid var(--border); border-radius: 8px; padding: 24px; }
dialog::backdrop { background: rgba(0, 0, 0, 0.65); }
dialog h3 { font-size: 18px; overflow-wrap: anywhere; }
dialog p { margin-top: 14px; color: var(--muted); font-size: 14px; line-height: 1.7; }
dialog .warning { color: var(--gold); }
.dialog-actions { display: flex; justify-content: flex-end; gap: 10px; margin-top: 24px; }
.dialog-actions button { border: 1px solid var(--border); border-radius: 6px; padding: 9px 16px; background: var(--button-bg); color: var(--heading); }
.dialog-actions .confirm-button { background: var(--success-bg); border-color: var(--success-border); color: var(--on-success); }
@media (prefers-reduced-motion: reduce) { .switch-thumb { transition: none; } }
</style>
__SCHEDULE_CSS__
__BACKFILL_CSS__
</head>
<body>

<div class="topbar">
  <span class="topbar-logo">🚀</span>
  <span class="topbar-title">整合入口</span>
  <span class="topbar-sub">Amazon Tools Portal &nbsp;·&nbsp; 47.84.113.76</span>
  <div class="topbar-actions">
    __CONSOLE_LINK__
    <span class="current-user" title="__CURRENT_USERNAME__">__CURRENT_USERNAME__</span>
    __ACCOUNT_ROLE__
    __THEME_BUTTON__
  <button type="button" class="logout-button" id="logout-button" aria-label="退出登录" title="退出登录">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M10 17l5-5-5-5"/><path d="M15 12H3"/><path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4"/></svg>
  </button>
  </div>
</div>

<!-- account-layout -->
<div class="portal-layout">
__SCHEDULE_PANEL__
<main class="tool-modules">
<div class="hero">
  <h2>Amazon 运营工具中心</h2>
  <p>选择下方工具开始工作</p>
</div>

<div class="grid">

  <!-- 产品列表 -->
  <a class="card" href="/products/" target="_blank" rel="noopener" data-service="products" data-local-url="http://127.0.0.1:5003/">
    <span class="badge badge-checking" data-status-badge>● 检测中</span>
    <span class="card-icon">📦</span>
    <div class="card-name">产品列表</div>
    <div class="card-sub">Product Catalog</div>
    <p class="card-desc">产品 SKU 档案管理，含 ASIN / MSKU / FNSKU 映射、颜色尺寸属性查询</p>
    <span class="card-arrow">↗</span>
  </a>

  <!-- 广告漏斗分析 -->
  <a class="card" href="/ads/" target="_blank" rel="noopener" data-service="ads" data-local-url="http://127.0.0.1:5001/">
    <span class="badge badge-checking" data-status-badge>● 检测中</span>
    <span class="card-icon">📊</span>
    <div class="card-name">广告漏斗分析</div>
    <div class="card-sub">Ad Analytics Dashboard</div>
    <p class="card-desc">广告数据导入、漏斗分析、多维度可视化报告，支持多周对比与数据导出</p>
    <span class="card-arrow">↗</span>
  </a>

  <!-- 运营工具箱 -->
  <a class="card" href="/toolkit/" target="_blank" rel="noopener" data-service="toolkit" data-local-url="http://127.0.0.1:5002/">
    <span class="badge badge-checking" data-status-badge>● 检测中</span>
    <span class="card-icon">🛠️</span>
    <div class="card-name">运营工具箱</div>
    <div class="card-sub">Operations Toolkit</div>
    <p class="card-desc">周报数据清洗与写入、广告批量调价、FBA/FBM 自动化运营工具集合</p>
    <span class="card-arrow">↗</span>
  </a>

  <article class="card service-card">
    <a class="card-link" href="3rd/xiyou/" target="_blank" rel="noopener">
      <span class="card-icon" aria-hidden="true"><svg width="38" height="38" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"><path d="m12 3 9 5-9 5-9-5zM3 12l9 5 9-5M3 16l9 5 9-5"/></svg></span>
      <div class="card-name">第三方数据源</div>
      <div class="card-sub">Third-party data sources</div>
      <p class="card-desc">西柚关键词分析与 Sorftime 多平台商品、关键词和类目数据</p>
      <span class="card-arrow">↗</span>
    </a>
    <div class="source-row" data-service="xiyou" data-name="西柚关键词"></div>
    <div class="source-row" data-service="sorftime" data-name="Sorftime API"></div>
  </article>

  <!-- 亚马逊官方SP API -->
  <a class="card" href="/amazon-official-sp/" target="_blank" rel="noopener" data-service="amazon_official_sp" data-local-url="http://127.0.0.1:5007/">
    <span class="badge badge-checking" data-status-badge>● 检测中</span>
    <span class="card-icon">🛍️</span>
    <div class="card-name">亚马逊官方SP API</div>
    <div class="card-sub">Amazon Selling Partner API</div>
    <p class="card-desc">官方促销与优惠券报告同步、每日快照、活动及 ASIN 表现分析</p>
    <span class="card-arrow">↗</span>
  </a>

  <!-- 亚马逊官方广告API -->
  <a class="card" href="/amazon-official-ads/" target="_blank" rel="noopener" data-service="amazon_official_ads" data-local-url="http://127.0.0.1:5008/">
    <span class="badge badge-checking" data-status-badge>● 检测中</span>
    <span class="card-icon">🔗</span>
    <div class="card-name">亚马逊官方广告API</div>
    <div class="card-sub">Amazon Ads API</div>
    <p class="card-desc">官方广告接口授权、报表拉取、广告数据同步与管理</p>
    <span class="card-arrow">↗</span>
  </a>

  <!-- TikTok Shop OpenAPI -->
  <a class="card" href="/tiktok/" target="_blank" rel="noopener" data-service="tiktok" data-local-url="http://127.0.0.1:5009/reference/">
    <span class="badge badge-checking" data-status-badge>● 检测中</span>
    <span class="card-icon" aria-hidden="true"><img width="38" height="38" alt="" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAAACXBIWXMAAC4jAAAuIwF4pT92AAAC/ElEQVR42u3XWUhUcRTH8TtzZ5xRJ1PH0Wm1KHOYLNuhxSiEFiorWiiKigkLood6MCyShHYMWoweoh7aC2kTo9JcSK1UCk2iHhRMxtw1SZt07r3fRNQc6Elnxhd/cN7uhc//4Zz/+QvdUbqL4aoRwAhgSABx1CjM+w4w5WgSUxOPEzJzFmqvAkLDWJ6Zy9sOB2VdTvKv3iJGF+xdwKrXObTKMgBU1XJ+dqz3Ac2STF8q014QZTQPHwAFXj15xpTZcxC0Wm8CXFNqr+Hg/UdY1m3AR1B5B6A4OkFR6IsEVN55js0wcegAlU6Pz9QI/BbH4DtvAYJGRG0KdQE43xTx/fIt2hua6M+jTJIDI4cAUKsxLFnK5MvXWJ1fxLGKKlILiomfFI2fyewCkB9nc9E0gx3zY3ifdIG2hy9xJqaSHDRIgEqjwbjbxpLCEm40NFPX5exvt8LodQSHjmXlAIDyNJezwdaef42CyDK9EVtAOAv1QYMDjF4Tx9LiUrJ//sIllXYKZq79L+Cc0eqeOaAJCSHywWPuNrYAgCQj5ZbgSLxC7fYjPJmwiMAwDwIMy2PZWv6NFqcEgPN5HlXW9ST4TyJaNDBOrUPb0wUeAhht8aTU1APAny7adx3nkH84rm0Y6jmAaf8B7je1AkD7b6rjDhIl+rsCzGNYlZX3D5CWxblgNwECN27mbn1T/3itOXYJq8rX5Ru/hYvZ9KmcNkkCQEp9SHJAhHsA2mkWTn7+Ql+kqhoOr9+KoNcjaH3QWayE37hNir0OBaCziw7bCfb4jnMPQBBFYs+cp2XAaG1obSUpPYNlN2+zIreQU9U/aOydDXJBKRXWOKxag/uuY/2EiVzPyWNgFKBRVqh3SkgAgGyvx7ElgbOBFtSCyr37wPhICxnpGdDbjq4aBfnjVxzbEkkzzcUs6jyzE5pHB5GyMx77vXSkd2Xwobyn5RwJF6mYtann5GGizrNLqbq7onwCiDdFcHpsNKeMVvb6jWe6xoBaUI28C0YAQwMMZ/0FmrrK3uRP9CwAAAAASUVORK5CYII="></span>
    <div class="card-name">TikTok Shop OpenAPI</div>
    <div class="card-sub">TikTok Shop OpenAPI</div>
    <p class="card-desc">店铺接口速查与实时调用，支持订单、商品等生产数据查询</p>
    <span class="card-arrow">↗</span>
  </a>

  <!-- 选品开发 -->
  <a class="card" href="/selection/" target="_blank" rel="noopener" data-service="selection" data-local-url="http://127.0.0.1:5006/">
    <span class="badge badge-checking" data-status-badge>● 检测中</span>
    <span class="card-icon">🔍</span>
    <div class="card-name">选品开发</div>
    <div class="card-sub">Product Selection</div>
    <p class="card-desc">浏览美国站类目树，查看 Top 100 快照、月度趋势并比较子类目</p>
    <span class="card-arrow">↗</span>
  </a>

  <!-- Listing 制作 -->
  <div class="card">
    <span class="badge badge-soon">开发中</span>
    <span class="card-icon">✍️</span>
    <div class="card-name">Listing 制作</div>
    <div class="card-sub">Listing Creator</div>
    <p class="card-desc">AI 辅助标题 / 五点 / 描述撰写，关键词优化与 A+ 内容管理</p>
  </div>

  <!-- 广告自动优化 -->
  <div class="card">
    <span class="badge badge-soon">开发中</span>
    <span class="card-icon">🤖</span>
    <div class="card-name">广告自动优化</div>
    <div class="card-sub">Ad Auto-Optimization</div>
    <p class="card-desc">规则引擎驱动的竞价调价、预算管理与广告策略自动执行</p>
  </div>

</div>

</main>
</div>
<div class="footer">Amazon Tools Portal &nbsp;·&nbsp; 整合入口 &nbsp;·&nbsp; 2026</div>

<dialog id="restart-dialog" aria-labelledby="restart-title">
  <form method="dialog">
    <h3 id="restart-title">确认重启</h3>
    <p>部署脚本可能更新代码，服务将短暂中断。</p>
    <p class="warning" id="restart-warning" hidden>此项目的部署脚本可能同时停止其他同名入口的服务。</p>
    <div class="dialog-actions">
      <button value="cancel" autofocus>取消</button>
      <button value="confirm" class="confirm-button">确认重启</button>
    </div>
  </form>
</dialog>
__BACKFILL_DIALOG__
<script>
let serviceStatuses = {};
let controlSettings = {};
let refreshing = false;
const pendingServices = new Set();

function redirectToLogin() {
  const prefix = location.pathname.replace(/\/$/, '');
  location.assign(prefix + '/login?next=' + encodeURIComponent(location.pathname));
}

function initializeControls() {
  document.querySelectorAll('a.card[data-service]').forEach((link) => {
    const card = document.createElement('article');
    card.className = 'card service-card';
    card.dataset.service = link.dataset.service;
    delete link.dataset.service;
    link.className = 'card-link';
    link.before(card);
    card.append(link);
  });
  document.querySelectorAll('.grid [data-service]').forEach((card) => {
    const controls = document.createElement('div');
    controls.className = 'service-controls';
    // Lucide rotate-cw icon, ISC license: https://lucide.dev/license
    controls.innerHTML = `
      <button type="button" class="service-switch" role="switch" aria-checked="false" aria-label="服务开关" disabled><span class="switch-thumb"></span></button>
      <span class="control-label">检测中</span>
      <span class="restart-wrap" tabindex="0"><button type="button" class="restart-button" aria-label="重启" disabled>
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12a9 9 0 1 1-9-9c2.52 0 4.93 1 6.74 2.74L21 8"/><path d="M21 3v5h-5"/></svg>
      </button></span>`;
    if (card.classList.contains('source-row')) {
      const name = document.createElement('span');
      name.className = 'source-name';
      name.textContent = card.dataset.name;
      const badge = document.createElement('span');
      badge.className = 'badge badge-checking';
      badge.dataset.statusBadge = '';
      badge.textContent = '检测中';
      controls.prepend(name, badge);
    }
    const message = document.createElement('p');
    message.className = 'service-message';
    message.setAttribute('role', 'status');
    card.append(controls, message);
    controls.querySelector('.service-switch').addEventListener('click', () => {
      const service = serviceStatuses[card.dataset.service];
      if (service) performAction(card, service.online ? 'stop' : 'start');
    });
    controls.querySelector('.restart-button').addEventListener('click', () => performAction(card, 'restart'));
  });
}

function useLocalModuleLinks() {
  const isLocalHost = location.hostname === '127.0.0.1' || location.hostname === 'localhost';
  if (!isLocalHost || location.port !== '5000') return;
  document.querySelectorAll('[data-local-url]').forEach((card) => {
    card.href = card.dataset.localUrl;
  });
}

function renderStatus(card, service) {
  const badge = card.querySelector('[data-status-badge]');
  const toggle = card.querySelector('.service-switch');
  const restart = card.querySelector('.restart-button');
  const busy = service.busy || pendingServices.has(card.dataset.service);
  const actionNames = {start: '启动中', stop: '暂停中', restart: '重启中'};
  const label = busy ? (actionNames[service.action] || '处理中') : (service.online ? '运行中' : '未启动');
  badge.className = 'badge ' + (busy ? 'badge-checking' : service.online ? 'badge-live' : 'badge-offline');
  badge.textContent = '● ' + label;
  toggle.setAttribute('aria-checked', String(service.online));
  toggle.disabled = busy || !controlSettings.enabled || (!service.online && !service.can_start);
  toggle.title = !controlSettings.enabled ? '当前账号没有启停权限' : !service.online && !service.can_start ? '项目目录不存在或系统不支持' : (service.online ? '暂停' : '启动');
  toggle.setAttribute('aria-label', service.name + '：' + (service.online ? '暂停' : '启动'));
  card.querySelector('.control-label').textContent = busy ? label : service.online ? '已开启' : '已关闭';
  restart.disabled = busy || !controlSettings.can_restart || !service.can_restart;
  restart.setAttribute('aria-label', '重启' + service.name);
  restart.parentElement.title = !controlSettings.can_restart ? '仅管理员可重启服务' : controlSettings.platform !== 'Linux' ? '重启仅支持 Linux 服务端' : !service.can_restart ? '项目目录下未找到 deploy.sh' : '重启';
  card.querySelector('.service-message').textContent = service.error || '';
}

async function refreshStatuses() {
  if (refreshing) return;
  refreshing = true;
  try {
    const response = await fetch('/api/status', {cache: 'no-store', signal: AbortSignal.timeout(10000)});
    if (response.status === 401) { redirectToLogin(); return; }
    if (!response.ok) throw new Error('status request failed');
    const data = await response.json();
    serviceStatuses = data.services || {};
    controlSettings = data.controls || {};
    document.querySelectorAll('.grid [data-service]').forEach((card) => {
      const service = serviceStatuses[card.dataset.service];
      if (!service) throw new Error('missing service status');
      renderStatus(card, service);
    });
  } catch (error) {
    document.querySelectorAll('.grid [data-service]').forEach((card) => {
      const badge = card.querySelector('[data-status-badge]');
      badge.className = 'badge badge-checking';
      badge.textContent = '● 状态未知';
      card.querySelectorAll('button').forEach((button) => { button.disabled = true; });
      card.querySelector('.control-label').textContent = '连接中断';
    });
  } finally {
    refreshing = false;
  }
}

function showDialog(id) {
  const dialog = document.getElementById(id);
  if (dialog.open) return Promise.resolve(false);
  dialog.returnValue = '';
  return new Promise((resolve) => {
    dialog.addEventListener('close', () => resolve(dialog.returnValue === 'confirm'), {once: true});
    dialog.showModal();
  });
}

async function performAction(card, action) {
  const id = card.dataset.service;
  if (pendingServices.has(id) || serviceStatuses[id]?.busy) return;
  if (action === 'restart') {
    document.getElementById('restart-title').textContent = '重启' + serviceStatuses[id].name + '？';
    document.getElementById('restart-warning').hidden = !serviceStatuses[id].restart_warning;
    if (!await showDialog('restart-dialog')) return;
  }
  pendingServices.add(id);
  serviceStatuses[id].error = null;
  renderStatus(card, serviceStatuses[id]);
  let failure = null;
  try {
    const headers = {'X-Portal-Control': '1'};
    const response = await fetch(`/api/services/${id}/${action}`, {method: 'POST', headers, signal: AbortSignal.timeout(15000)});
    if (response.status === 401) { redirectToLogin(); return; }
    const result = await response.json();
    if (!response.ok) {
      throw new Error(result.detail || '操作失败');
    }
    serviceStatuses[id].busy = true;
    serviceStatuses[id].action = action;
  } catch (error) {
    failure = error.message;
  } finally {
    pendingServices.delete(id);
    renderStatus(card, serviceStatuses[id]);
    await refreshStatuses();
    if (failure) card.querySelector('.service-message').textContent = failure;
  }
}

document.getElementById('logout-button').addEventListener('click', async () => {
  const response = await fetch('/api/auth/logout', {method: 'POST'});
  const result = await response.json();
  location.assign(result.redirect);
});

__BACKFILL_SCRIPT__
__SCHEDULE_SCRIPT__
initializeControls();
useLocalModuleLinks();
refreshStatuses();
setInterval(refreshStatuses, 3000);
</script>

</body>
</html>"""

HTML = apply_backfill_panel(apply_schedule_panel(BASE_HTML))
MEMBER_HTML = BASE_HTML
for slot in ("__SCHEDULE_CSS__", "__BACKFILL_CSS__", "__SCHEDULE_PANEL__",
             "__BACKFILL_DIALOG__", "__BACKFILL_SCRIPT__", "__SCHEDULE_SCRIPT__"):
    MEMBER_HTML = MEMBER_HTML.replace(slot, "")


def external_prefix(request: Request) -> str:
    value = request.headers.get("x-forwarded-prefix", "").strip()
    if not value or value == "/":
        return ""
    parsed = urlsplit(value)
    if (
        parsed.scheme
        or parsed.netloc
        or parsed.query
        or parsed.fragment
        or not parsed.path.startswith("/")
        or parsed.path.startswith("//")
        or "\\" in parsed.path
    ):
        return ""
    return parsed.path.rstrip("/")


def prefix_root(prefix: str) -> str:
    return f"{prefix}/" if prefix else "/"


def safe_next_path(candidate: str | None, prefix: str) -> str:
    fallback = prefix_root(prefix)
    if not candidate or any(ord(char) < 32 for char in candidate):
        return fallback
    parsed = urlsplit(candidate)
    decoded_path = unquote(parsed.path)
    if (
        parsed.scheme
        or parsed.netloc
        or not parsed.path.startswith("/")
        or parsed.path.startswith("//")
        or "\\" in decoded_path
        or any(part in {".", ".."} for part in decoded_path.split("/"))
    ):
        return fallback
    if prefix and decoded_path != prefix and not decoded_path.startswith(prefix + "/"):
        return fallback
    return candidate


def render_portal_page(username: str, *, local: bool = False) -> str:
    page = HTML if username == LOGIN_USERNAME else MEMBER_HTML
    if username == LIMITED_USER:
        # Reuse the themed header only. Do not send other modules or management scripts.
        header, _ = MEMBER_HTML.split("<!-- account-layout -->", 1)
        tiktok, market, selection = ("http://127.0.0.1:5009/reference/", "http://127.0.0.1:5009/market/",
                                     "http://127.0.0.1:5006/") if local else ("tiktok/", "market/", "selection/")
        page = header + f"""
<main class="tool-modules"><div class="hero"><h2>Amazon 运营工具中心</h2></div><div class="grid">
  <article class="card service-card"><a class="card-link" href="{selection}">
    <span class="card-icon" aria-hidden="true">🔍</span><div class="card-name">选品开发</div>
    <div class="card-sub">Product Selection</div></a></article>
  <article class="card service-card"><a class="card-link" href="{tiktok}">
    <span class="card-icon" aria-hidden="true">🛍️</span><div class="card-name">TikTok Shop OpenAPI</div>
    <div class="card-sub">TikTok Shop</div></a><a class="card-link" href="{market}">市场数据</a></article>
</div></main><script>
document.getElementById('logout-button').onclick = async () => {{
  const r = await fetch('api/auth/logout', {{method:'POST'}});
  if (r.ok) location.assign((await r.json()).redirect);
}};
</script></body></html>"""
    role = '<small class="account-role">管理员</small>' if username == LOGIN_USERNAME else ""
    console_link = "" if username == LIMITED_USER else '<a class="console-link" href="console/">中台控制台</a>'
    return apply_theme(page).replace("__CONSOLE_LINK__", console_link).replace("__ACCOUNT_ROLE__", role).replace("__CURRENT_USERNAME__", escape(username, quote=True))


def session_username(request: Request) -> str | None:
    if request.session.get("authenticated") is not True:
        return None
    user_id = request.session.get("user_id")
    if not isinstance(user_id, str):
        return None
    for username in configured_accounts():
        if user_id == user_id_for(username):
            return username
    return None


def require_session(request: Request) -> str:
    username = session_username(request)
    if username is None:
        raise HTTPException(401, "请先登录")
    return username


def require_full_access(request: Request) -> str:
    username = require_session(request)
    if username == LIMITED_USER:
        raise HTTPException(403, "该账号无权访问此项目")
    return username


def require_admin(request: Request) -> str:
    username = require_session(request)
    if username != LOGIN_USERNAME:
        raise HTTPException(403, "仅管理员可执行此操作")
    return username


install_backfill_routes(app, require_session=require_session, primary_username=LOGIN_USERNAME,
                        service=BackfillService())


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, next: str | None = None):
    prefix = external_prefix(request)
    return render_login_page(safe_next_path(next, prefix), prefix)


@app.post("/api/auth/login")
def login(payload: LoginRequest, request: Request):
    verified_username = None
    for username, password in configured_accounts().items():
        username_matches = secrets.compare_digest(
            payload.username.encode("utf-8"), username.encode("utf-8")
        )
        password_matches = secrets.compare_digest(
            payload.password.encode("utf-8"), password.encode("utf-8")
        )
        if username_matches and password_matches:
            verified_username = username
    if verified_username is None:
        raise HTTPException(401, "账号或密码不正确")
    request.session.clear()
    request.session["authenticated"] = True
    request.session["user_id"] = user_id_for(verified_username)
    prefix = external_prefix(request)
    target = safe_next_path(payload.next, prefix)
    if verified_username == LIMITED_USER:
        roots = tuple(prefix + "/" + name + "/" for name in ("selection", "tiktok", "market"))
        if not urlsplit(target).path.startswith(roots):
            target = prefix_root(prefix)
    return {"redirect": target}


@app.get("/api/auth/check", status_code=204)
def auth_check(request: Request):
    require_full_access(request)
    return Response(status_code=204)


@app.get("/api/auth/check-projects", status_code=204)
def allowed_project_check(request: Request):
    require_session(request)
    return Response(status_code=204)


@app.get("/api/auth/user")
def current_user(request: Request) -> Response:
    headers = {"Cache-Control": "no-store"}
    username = session_username(request)
    if username is None:
        return JSONResponse(
            {"detail": "请先登录"}, status_code=401, headers=headers
        )
    return JSONResponse({"user_id": user_id_for(username)}, headers=headers)


@app.post("/api/auth/logout")
def logout(request: Request):
    request.session.clear()
    return {"redirect": external_prefix(request) + "/login"}


@app.get("/", response_class=HTMLResponse)
def index(request: Request):
    username = session_username(request)
    if username is None:
        prefix = external_prefix(request)
        root = prefix_root(prefix)
        return RedirectResponse(
            f"{prefix}/login?next={quote(root, safe='/')}",
            status_code=302,
        )
    local = (not external_prefix(request) and request.url.hostname in {"127.0.0.1", "localhost"}
             and request.url.port == 5000)
    return HTMLResponse(render_portal_page(username, local=local), headers={"Cache-Control": "no-store"})


@app.get("/3rd/{provider}/", response_class=HTMLResponse)
def third_party_source(request: Request, provider: str):
    if provider not in SOURCES:
        raise HTTPException(404)
    prefix = external_prefix(request)
    if session_username(request) is None:
        return RedirectResponse(f"{prefix}/login?next={prefix}/3rd/{provider}/", status_code=302)
    require_full_access(request)
    local = not prefix and request.url.hostname in {"127.0.0.1", "localhost"} and request.url.port == 5000
    return HTMLResponse(render_source(provider, local=local), headers={"Cache-Control": "no-store"})


def can_toggle_services(username: str) -> bool:
    return username in (LOGIN_USERNAME, "howgo04")


def _record_audit(username: str, target: str, action: str, result: str, detail: str = "") -> None:
    try:
        app.state.audit_log.record(username, target, action, result, detail)
    except Exception:
        logging.exception("Failed to write audit log: %s %s %s", username, target, action)


install_scheduler_routes(
    app, controller=controller, monitor=schedule_monitor, require_admin=require_admin,
    session_username=session_username, external_prefix=external_prefix,
)

install_console_routes(
    app,
    registry=REGISTRY,
    controller=controller,
    schedule_monitor=schedule_monitor,
    is_port_open=is_port_open,
    session_username=session_username,
    require_full_access=require_full_access,
    is_admin=lambda u: u == LOGIN_USERNAME,
    can_toggle=can_toggle_services,
    external_prefix=external_prefix,
    limited_user=LIMITED_USER,
)

install_catalog_routes(
    app,
    require_full_access=require_full_access,
    require_admin=require_admin,
    can_toggle=can_toggle_services,
    record_audit=_record_audit,
)

install_launch_routes(
    app,
    require_full_access=require_full_access,
    require_admin=require_admin,
    can_toggle=can_toggle_services,
    record_audit=_record_audit,
)

install_inventory_routes(
    app,
    require_full_access=require_full_access,
    require_admin=require_admin,
    record_audit=_record_audit,
)

install_ads_routes(
    app,
    session_username=session_username,
    require_full_access=require_full_access,
    external_prefix=external_prefix,
)

install_ads_tools_routes(
    app,
    require_full_access=require_full_access,
    record_audit=_record_audit,
)

app.state.ffc_store = default_ffc_store()
install_ffc_routes(
    app,
    require_full_access=require_full_access,
    require_admin=require_admin,
    record_audit=_record_audit,
    is_admin_fn=lambda u: u == LOGIN_USERNAME,
    store_provider=lambda: app.state.ffc_store,
)

app.state.promotions_store = PromotionsStore(catalog_store=app.state.catalog_service.store)
app.state.promotion_catalog_store = PromotionCatalogStore(catalog_store=app.state.catalog_service.store)
install_promotions_routes(
    app,
    require_full_access=require_full_access,
    store_provider=lambda: app.state.promotions_store,
    catalog_store_provider=lambda: app.state.promotion_catalog_store,
)

install_notify_routes(
    app,
    require_full_access=require_full_access,
    record_audit=_record_audit,
)


@app.get("/api/status")
def status(request: Request):
    username = require_full_access(request)
    return {"services": get_service_statuses(), "controls": {
        "platform": platform.system(),
        "enabled": can_toggle_services(username),
        "can_restart": username == LOGIN_USERNAME,
    }}


@app.get("/api/schedules")
def schedules(request: Request):
    require_admin(request)
    return JSONResponse(schedule_monitor.snapshot(), headers={"Cache-Control": "no-store"})


@app.post("/api/services/{service_id}/{action}", status_code=202)
def control_service(service_id: str, action: str, request: Request):
    if action in {"start", "stop"}:
        username = require_full_access(request)
        if not can_toggle_services(username):
            raise HTTPException(403, "当前账号没有启停权限")
    else:
        username = require_admin(request)
    origin = request.headers.get("origin")
    if request.headers.get("x-portal-control") != "1" or (origin and urlsplit(origin).hostname != request.url.hostname):
        raise HTTPException(403, "不允许跨站操作")
    if service_id not in SERVICES or action not in {"start", "stop", "restart"}:
        raise HTTPException(404, "项目或操作不存在")
    try:
        controller.submit(service_id, action)
    except (RuntimeError, ValueError) as exc:
        _record_audit(username, service_id, action, "rejected", str(exc))
        raise HTTPException(409, str(exc)) from None
    _record_audit(username, service_id, action, "submitted")
    return {"accepted": True, "service_id": service_id, "action": action}


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="AMZ Portal Server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument(
        "--reload",
        action="store_true",
        default=os.environ.get("PORTAL_RELOAD", "").strip().lower() in ("1", "true", "yes"),
        help="Enable auto-reload when Python source files change",
    )
    args = parser.parse_args()
    if args.reload:
        uvicorn.run(
            "portal:app",
            host=args.host,
            port=args.port,
            reload=True,
            reload_dirs=[str(Path(__file__).resolve().parent)],
            reload_includes=["*.py"],
            reload_excludes=[".test-runs/*", "data/*", "logs/*", "*.sqlite3*", "*.db*"],
        )
    else:
        uvicorn.run(app, host=args.host, port=args.port, reload=False)
