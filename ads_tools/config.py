"""Configuration and runtime credential/DB loader for ads_tools."""
from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import socket
from threading import Lock
from typing import Any

API_BASE_URL = "https://advertising-api.amazon.com"
API_BASE_URL_EU = "https://advertising-api-eu.amazon.com"
API_BASE_URL_FE = "https://advertising-api-fe.amazon.com"
TOKEN_URL = "https://api.amazon.com/auth/o2/token"

COUNTRY_BASE_URL: dict[str, str] = {
    # North America
    "US": API_BASE_URL,
    "CA": API_BASE_URL,
    "MX": API_BASE_URL,
    "BR": API_BASE_URL,
    # Europe
    "UK": API_BASE_URL_EU,
    "DE": API_BASE_URL_EU,
    "FR": API_BASE_URL_EU,
    "IT": API_BASE_URL_EU,
    "ES": API_BASE_URL_EU,
    "NL": API_BASE_URL_EU,
    "SE": API_BASE_URL_EU,
    "PL": API_BASE_URL_EU,
    "BE": API_BASE_URL_EU,
    "IE": API_BASE_URL_EU,
    "TR": API_BASE_URL_EU,
    "SA": API_BASE_URL_EU,
    "AE": API_BASE_URL_EU,
    "IN": API_BASE_URL_EU,
    # Far East
    "JP": API_BASE_URL_FE,
    "AU": API_BASE_URL_FE,
    "SG": API_BASE_URL_FE,
}

TOKEN_REFRESH_TIMEOUT_SECONDS = 5
AMAZON_API_REQUEST_TIMEOUT_SECONDS = 30

PORTAL_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_RUNTIME_DIR = PORTAL_ROOT / ".portal-runtime" / "ads_tools"
DEFAULT_PROFILES_CACHE_PATH = DEFAULT_RUNTIME_DIR / "amazon_ads_profiles.json"
DEFAULT_CREATIVE_ASSETS_DIR = DEFAULT_RUNTIME_DIR / "creative_assets"
DEFAULT_CREATIVE_ASSETS_META_PATH = DEFAULT_RUNTIME_DIR / "creative_assets_meta.sqlite3"
GATEWAY_JSONL_DIR = DEFAULT_RUNTIME_DIR / "gateway_jsonl"

MWL_HOSTNAME = "DESKTOP-MWL"
MWL_TAILSCALE_HOST = "100.71.211.11"
_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}

_CONFIG_CACHE_LOCK = Lock()
_CONFIG_CACHE: tuple[str, Any] | None = None


def resolve_amazon_ads_api_dir() -> Path:
    """Resolve the sibling amazon_ads_api directory without modifying it."""
    override = os.environ.get("PORTAL_AMAZON_ADS_API_DIR", "").strip()
    if override:
        return Path(override).resolve()
    projects_root = Path(os.environ.get("PORTAL_PROJECTS_ROOT", PORTAL_ROOT.parent))
    return (projects_root / "amazon_ads_api").resolve()


def _load_external_config_module() -> Any | None:
    global _CONFIG_CACHE
    config_path = resolve_amazon_ads_api_dir() / "amazon_ads_api" / "config.py"
    key = str(config_path)
    with _CONFIG_CACHE_LOCK:
        if _CONFIG_CACHE is not None and _CONFIG_CACHE[0] == key:
            return _CONFIG_CACHE[1]
        if not config_path.is_file():
            return None
        spec = importlib.util.spec_from_file_location("_external_amazon_ads_config", config_path)
        if spec is None or spec.loader is None:
            return None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _CONFIG_CACHE = (key, module)
        return module


def load_ads_credentials() -> dict[str, str]:
    """Load Amazon Ads API OAuth credentials from env or sibling amazon_ads_api/config.py."""
    client_id = os.environ.get("AMAZON_ADS_CLIENT_ID", "").strip()
    client_secret = os.environ.get("AMAZON_ADS_CLIENT_SECRET", "").strip()
    refresh_token = os.environ.get("AMAZON_ADS_REFRESH_TOKEN", "").strip()
    default_profile_id = os.environ.get("AMAZON_ADS_DEFAULT_PROFILE_ID", "").strip()
    token_url = os.environ.get("AMAZON_ADS_TOKEN_URL", "").strip() or TOKEN_URL

    if not (client_id and client_secret and refresh_token):
        ext = _load_external_config_module()
        if ext is not None:
            client_id = client_id or str(getattr(ext, "CLIENT_ID", "") or "").strip()
            client_secret = client_secret or str(getattr(ext, "CLIENT_SECRET", "") or "").strip()
            refresh_token = refresh_token or str(getattr(ext, "REFRESH_TOKEN", "") or "").strip()
            default_profile_id = default_profile_id or str(getattr(ext, "DEFAULT_PROFILE_ID", "") or "").strip()
            token_url = str(getattr(ext, "TOKEN_URL", "") or token_url).strip() or token_url

    if not (client_id and client_secret and refresh_token):
        raise RuntimeError("未找到 Amazon Ads API 凭据，请检查环境变量或 amazon_ads_api/config.py 配置。")

    return {
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "default_profile_id": default_profile_id,
        "token_url": token_url,
    }


def load_gateway_db_config(path: str | Path | None = None) -> dict[str, Any]:
    """Load MySQL config for the Amazon Ads write gateway."""
    if path is not None:
        target = Path(path)
    else:
        env_path = os.environ.get("AMAZON_ADS_DB_CONFIG", "").strip()
        target = Path(env_path) if env_path else (resolve_amazon_ads_api_dir() / "config" / "database.json")

    with target.open(encoding="utf-8") as stream:
        cfg = json.load(stream)

    if os.environ.get("AMAZON_ADS_DB_HOST"):
        cfg["host"] = os.environ["AMAZON_ADS_DB_HOST"]
    elif str(cfg.get("host")) in _LOCAL_HOSTS and socket.gethostname().upper() != MWL_HOSTNAME:
        cfg["host"] = MWL_TAILSCALE_HOST

    if os.environ.get("AMAZON_ADS_DB_PORT"):
        cfg["port"] = int(os.environ["AMAZON_ADS_DB_PORT"])
    cfg["port"] = int(cfg.get("port", 3306))
    return cfg
