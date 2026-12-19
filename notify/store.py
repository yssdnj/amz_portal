"""Persistent configuration and masked secret store for outbound notification channels."""
from __future__ import annotations

import copy
import json
import logging
import os
from pathlib import Path
import re
import secrets
import threading
from typing import Any, Iterable
from urllib.parse import urlsplit, urlunsplit

logger = logging.getLogger(__name__)

RUNTIME_DIR = Path(__file__).resolve().parent.parent / ".portal-runtime"
DEFAULT_CONFIG_PATH = RUNTIME_DIR / "notify_settings.json"
DEFAULT_SECRETS_PATH = RUNTIME_DIR / "notify_secrets.json"

PUSH_CHANNELS = frozenset({"feishu", "wecom", "custom", "email"})
TESTABLE_CHANNELS = frozenset({"feishu", "wecom", "custom", "email", "wecom_bot"})
FEISHU_CHANNEL_DEFAULT = "feishu"
FEISHU_CHANNEL_PREFIX = "feishu:"
MAX_FEISHU_WEBHOOKS = 10
FEISHU_NAME_MAX_LEN = 40
_FEISHU_EXTRA_ID_RE = re.compile(r"^feishu:[a-z0-9][a-z0-9_-]{0,31}$")

FEISHU_HOOK_PREFIX = "https://open.feishu.cn/open-apis/bot/v2/hook/"
WECOM_HOOK_PREFIX = "https://qyapi.weixin.qq.com/cgi-bin/webhook/send"
SMTP_SECURITY_MODES = frozenset({"ssl", "starttls", "none"})

BUILTIN_SCENES: tuple[dict[str, Any], ...] = (
    {
        "id": "restock_finalized",
        "name": "FBA 补货人工定稿通知",
        "desc": "FBA 补货测算修改「人工定稿发货」数量后，通知仓库备货或发货",
        "default_enabled": True,
    },
    {
        "id": "inventory_alert",
        "name": "库存预警与库龄异常",
        "desc": "可售天数不足、超龄仓储费风险等库存预警推送",
        "default_enabled": False,
    },
    {
        "id": "scheduler_alert",
        "name": "计划任务与同步异常",
        "desc": "定时数据同步、后台任务失败时发送告警",
        "default_enabled": False,
    },
)
BUILTIN_SCENE_MAP: dict[str, dict[str, Any]] = {s["id"]: s for s in BUILTIN_SCENES}

_EMAIL_SMTP_DEFAULTS: dict[str, Any] = {
    "host": "",
    "port": 465,
    "security": "ssl",
    "username": "",
    "from_address": "",
    "to_addresses": [],
}


def atomic_write_json(path: Path, payload: dict[str, Any], *, mode: int | None = None) -> None:
    """Write JSON atomically via temp file + os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    text = json.dumps(payload, indent=2, ensure_ascii=False)
    try:
        tmp_path.write_text(text, encoding="utf-8")
        if mode is not None and os.name != "nt":
            os.chmod(tmp_path, mode)
        os.replace(tmp_path, path)
        if mode is not None and os.name != "nt":
            os.chmod(path, mode)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def mask_secret(value: str, *, prefix: int = 3, suffix: int = 4) -> str:
    """Return a masked representation that never leaks the full secret."""
    text = (value or "").strip()
    if not text:
        return ""
    if len(text) <= 4:
        return "•" * len(text)
    if len(text) <= prefix + suffix:
        return f"{text[:1]}{'•' * 4}{text[-1:]}"
    return f"{text[:prefix]}{'•' * 6}{text[-suffix:]}"


def mask_webhook_url(url: str) -> str:
    """Mask sensitive token/key segments in a webhook URL while keeping origin recognizable."""
    raw = (url or "").strip()
    if not raw:
        return ""
    if raw.startswith(FEISHU_HOOK_PREFIX):
        token = raw[len(FEISHU_HOOK_PREFIX):]
        return f"{FEISHU_HOOK_PREFIX}{mask_secret(token, prefix=4, suffix=4)}"
    if raw.startswith(WECOM_HOOK_PREFIX):
        parsed = urlsplit(raw)
        if "key=" in parsed.query:
            parts = []
            for item in parsed.query.split("&"):
                if item.startswith("key="):
                    parts.append(f"key={mask_secret(item[4:], prefix=4, suffix=4)}")
                else:
                    parts.append(item)
            return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, "&".join(parts), ""))
        return f"{WECOM_HOOK_PREFIX}?key={mask_secret(raw, prefix=4, suffix=4)}"
    try:
        parsed = urlsplit(raw)
    except ValueError:
        return mask_secret(raw)
    if not parsed.scheme or not parsed.netloc:
        return mask_secret(raw)
    masked_path = parsed.path or ""
    if len(masked_path) > 16:
        masked_path = f"{masked_path[:8]}••••{masked_path[-4:]}"
    masked_query = "?••••" if parsed.query else ""
    return f"{parsed.scheme}://{parsed.netloc}{masked_path}{masked_query}"


def is_feishu_channel(channel: object) -> bool:
    """Return whether channel ID identifies a Feishu group channel."""
    return isinstance(channel, str) and (
        channel == FEISHU_CHANNEL_DEFAULT or bool(_FEISHU_EXTRA_ID_RE.match(channel))
    )


def is_valid_push_channel(channel: object) -> bool:
    """Return whether channel ID is a valid outbound delivery channel."""
    return isinstance(channel, str) and (
        channel in PUSH_CHANNELS or bool(_FEISHU_EXTRA_ID_RE.match(channel))
    )


def is_valid_test_channel(channel: object) -> bool:
    """Return whether channel ID is supported by the diagnostic test endpoint."""
    return isinstance(channel, str) and (
        channel in TESTABLE_CHANNELS or bool(_FEISHU_EXTRA_ID_RE.match(channel))
    )


def clean_push_channels(channels: Iterable[str] | None) -> list[str]:
    """Filter invalid channel IDs and deduplicate while preserving order."""
    seen: set[str] = set()
    cleaned: list[str] = []
    for ch in channels or []:
        if is_valid_push_channel(ch) and ch not in seen:
            seen.add(ch)
            cleaned.append(ch)
    return cleaned


def is_valid_feishu_url(url: str) -> bool:
    """Validate Feishu custom bot webhook URL."""
    text = (url or "").strip()
    if not text.startswith(FEISHU_HOOK_PREFIX):
        return False
    token = text[len(FEISHU_HOOK_PREFIX):]
    return bool(token) and not any(ch.isspace() for ch in token)


def normalize_wecom_url(url: str) -> str:
    """Normalize a full WeCom webhook URL or pure key into a full webhook URL."""
    text = (url or "").strip()
    if not text:
        return ""
    if text.startswith(WECOM_HOOK_PREFIX):
        return text
    return f"{WECOM_HOOK_PREFIX}?key={text}"


def is_valid_wecom_url(url: str) -> bool:
    """Validate WeCom group webhook URL or pure key (>= 20 chars)."""
    text = (url or "").strip()
    if not text:
        return False
    if text.startswith(WECOM_HOOK_PREFIX):
        parsed = urlsplit(text)
        return "key=" in parsed.query and len(parsed.query.split("key=", 1)[1].split("&", 1)[0]) >= 6
    if any(ch in text for ch in (" ", "/", "?")):
        return False
    return len(text) >= 20


def is_valid_custom_url(url: str) -> bool:
    """Validate generic HTTP(S) webhook URL (LAN allowed, embedded credentials disallowed)."""
    try:
        parsed = urlsplit((url or "").strip())
    except ValueError:
        return False
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc) and not parsed.username


def is_valid_email(address: str) -> bool:
    """Small dependency-free mailbox check."""
    from email.utils import parseaddr

    text = (address or "").strip()
    parsed = parseaddr(text)[1]
    if parsed != text or parsed.count("@") != 1:
        return False
    local, domain = parsed.rsplit("@", 1)
    return bool(local and domain and "." in domain and " " not in parsed)


def _clean_feishu_name(name: object, fallback: str) -> str:
    text = str(name or "").strip()[:FEISHU_NAME_MAX_LEN]
    return text or fallback


class NotifyConfigStore:
    """Thread-safe store separating non-secret settings from secrets."""

    def __init__(
        self,
        config_path: Path | str = DEFAULT_CONFIG_PATH,
        secrets_path: Path | str = DEFAULT_SECRETS_PATH,
    ) -> None:
        self._config_path = Path(config_path)
        self._secrets_path = Path(secrets_path)
        self._lock = threading.RLock()

    def _load_json(self, path: Path) -> dict[str, Any]:
        if not path.is_file():
            return {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception as exc:
            logger.warning("Failed to load %s: %s", path.name, type(exc).__name__)
            return {}

    def _save_config(self, data: dict[str, Any]) -> None:
        atomic_write_json(self._config_path, data)

    def _save_secrets(self, data: dict[str, Any]) -> None:
        atomic_write_json(self._secrets_path, data, mode=0o600)

    def _load_both(self) -> tuple[dict[str, Any], dict[str, Any]]:
        return self._load_json(self._config_path), self._load_json(self._secrets_path)

    # ── Feishu (Multi-group) ──────────────────────────────────────

    def get_feishu_webhooks(self, *, include_secrets: bool = True) -> list[dict[str, Any]]:
        """Return all Feishu webhook entries (always starting with default id='feishu')."""
        with self._lock:
            cfg, sec = self._load_both()
        raw_meta = cfg.get("feishu_webhooks")
        raw_sec = sec.get("feishu_webhooks")
        sec_map: dict[str, dict[str, str]] = raw_sec if isinstance(raw_sec, dict) else {}

        default_name = "飞书"
        extras: list[dict[str, Any]] = []
        seen = {FEISHU_CHANNEL_DEFAULT}

        if isinstance(raw_meta, list):
            for item in raw_meta:
                if not isinstance(item, dict):
                    continue
                cid = str(item.get("id") or "").strip()
                if cid == FEISHU_CHANNEL_DEFAULT:
                    default_name = _clean_feishu_name(item.get("name"), "飞书")
                    continue
                if not _FEISHU_EXTRA_ID_RE.match(cid) or cid in seen:
                    continue
                seen.add(cid)
                s_entry = sec_map.get(cid) if isinstance(sec_map.get(cid), dict) else {}
                url = str(s_entry.get("url") or "").strip()
                secret = str(s_entry.get("secret") or "").strip()
                fallback = f"飞书 {len(extras) + 2}"
                entry: dict[str, Any] = {
                    "id": cid,
                    "name": _clean_feishu_name(item.get("name"), fallback),
                    "configured": is_valid_feishu_url(url),
                    "url_set": bool(url),
                    "url_masked": mask_webhook_url(url),
                    "secret_set": bool(secret),
                    "secret_masked": mask_secret(secret),
                }
                if include_secrets:
                    entry["url"] = url
                    entry["secret"] = secret
                extras.append(entry)
                if len(extras) >= MAX_FEISHU_WEBHOOKS - 1:
                    break

        d_sec = sec_map.get(FEISHU_CHANNEL_DEFAULT) if isinstance(sec_map.get(FEISHU_CHANNEL_DEFAULT), dict) else {}
        d_url = str(d_sec.get("url") or "").strip()
        d_secret = str(d_sec.get("secret") or "").strip()
        default_entry: dict[str, Any] = {
            "id": FEISHU_CHANNEL_DEFAULT,
            "name": default_name,
            "configured": is_valid_feishu_url(d_url),
            "url_set": bool(d_url),
            "url_masked": mask_webhook_url(d_url),
            "secret_set": bool(d_secret),
            "secret_masked": mask_secret(d_secret),
        }
        if include_secrets:
            default_entry["url"] = d_url
            default_entry["secret"] = d_secret
        return [default_entry, *extras]

    def get_feishu_webhook(self, channel_id: str, *, include_secrets: bool = True) -> dict[str, Any] | None:
        if not is_feishu_channel(channel_id):
            return None
        for item in self.get_feishu_webhooks(include_secrets=include_secrets):
            if item["id"] == channel_id:
                return item
        return None

    def set_feishu_webhooks(self, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Save all Feishu channels; None for url/secret preserves stored values, '' clears."""
        if len(items) > MAX_FEISHU_WEBHOOKS:
            raise ValueError(f"飞书通道最多配置 {MAX_FEISHU_WEBHOOKS} 个")

        with self._lock:
            cfg, sec = self._load_both()
            existing_sec = sec.get("feishu_webhooks")
            if not isinstance(existing_sec, dict):
                existing_sec = {}

            seen: set[str] = set()
            default_meta: dict[str, str] | None = None
            extras_meta: list[dict[str, str]] = []
            new_sec_map: dict[str, dict[str, str]] = {}

            for idx, raw in enumerate(items):
                if not isinstance(raw, dict):
                    raise ValueError("飞书通道格式无效")
                raw_id = str(raw.get("id") or "").strip()
                if raw_id == FEISHU_CHANNEL_DEFAULT or (idx == 0 and not raw_id and default_meta is None):
                    cid = FEISHU_CHANNEL_DEFAULT
                elif not raw_id:
                    while True:
                        candidate = f"{FEISHU_CHANNEL_PREFIX}{secrets.token_hex(4)}"
                        if candidate not in seen:
                            cid = candidate
                            break
                elif _FEISHU_EXTRA_ID_RE.match(raw_id):
                    cid = raw_id
                else:
                    raise ValueError(f"非法的飞书通道 ID: {raw_id}")

                if cid in seen:
                    raise ValueError(f"重复的飞书通道 ID: {cid}")
                seen.add(cid)

                prev_sec = existing_sec.get(cid) if isinstance(existing_sec.get(cid), dict) else {}
                raw_url = raw.get("url")
                if raw_url is None:
                    url = str(prev_sec.get("url") or "").strip()
                else:
                    url = str(raw_url).strip()

                fallback_name = "飞书" if cid == FEISHU_CHANNEL_DEFAULT else f"飞书 {len(extras_meta) + 2}"
                name = _clean_feishu_name(raw.get("name"), fallback_name)
                if url and not is_valid_feishu_url(url):
                    raise ValueError(
                        f"「{name}」Webhook 地址非法，需以 {FEISHU_HOOK_PREFIX} 开头"
                    )

                raw_secret = raw.get("secret")
                if not url:
                    secret = ""
                elif raw_secret is None:
                    secret = str(prev_sec.get("secret") or "").strip()
                else:
                    secret = str(raw_secret).strip()

                meta_item = {"id": cid, "name": name}
                if cid == FEISHU_CHANNEL_DEFAULT:
                    default_meta = meta_item
                else:
                    extras_meta.append(meta_item)
                new_sec_map[cid] = {"url": url, "secret": secret}

            if default_meta is None:
                default_meta = {"id": FEISHU_CHANNEL_DEFAULT, "name": "飞书"}
                new_sec_map[FEISHU_CHANNEL_DEFAULT] = {"url": "", "secret": ""}

            saved_meta = [default_meta, *extras_meta[: MAX_FEISHU_WEBHOOKS - 1]]
            valid_ids = {item["id"] for item in saved_meta}
            new_sec_map = {k: v for k, v in new_sec_map.items() if k in valid_ids}

            def _prune(channels: list[str]) -> list[str]:
                return [
                    ch for ch in clean_push_channels(channels)
                    if not is_feishu_channel(ch) or ch in valid_ids
                ]

            cfg["feishu_webhooks"] = saved_meta
            if isinstance(cfg.get("default_channels"), list):
                cfg["default_channels"] = _prune(cfg["default_channels"])
            if isinstance(cfg.get("scenes"), dict):
                for scene_cfg in cfg["scenes"].values():
                    if isinstance(scene_cfg, dict) and isinstance(scene_cfg.get("channels"), list):
                        scene_cfg["channels"] = _prune(scene_cfg["channels"])

            sec["feishu_webhooks"] = new_sec_map
            self._save_config(cfg)
            self._save_secrets(sec)

        return self.get_feishu_webhooks(include_secrets=False)

    # ── WeCom Webhook ──────────────────────────────────────────────

    def get_wecom_webhook_url(self) -> str:
        with self._lock:
            sec = self._load_json(self._secrets_path)
        return str(sec.get("wecom_webhook_url") or "").strip()

    def set_wecom_webhook_url(self, url: str | None) -> str:
        with self._lock:
            if url is None:
                return self.get_wecom_webhook_url()
            cleaned = str(url).strip()
            if cleaned and not is_valid_wecom_url(cleaned):
                raise ValueError(
                    "企业微信 Webhook 地址非法，需为群推送 Webhook 地址或纯 key（至少 20 位）"
                )
            normalized = normalize_wecom_url(cleaned)
            sec = self._load_json(self._secrets_path)
            if normalized:
                sec["wecom_webhook_url"] = normalized
            else:
                sec.pop("wecom_webhook_url", None)
            self._save_secrets(sec)
            return normalized

    # ── Custom JSON Webhook ────────────────────────────────────────

    def get_custom_webhook(self, *, include_secrets: bool = True) -> dict[str, Any]:
        with self._lock:
            sec = self._load_json(self._secrets_path)
        url = str(sec.get("custom_webhook_url") or "").strip()
        secret = str(sec.get("custom_webhook_secret") or "").strip()
        res: dict[str, Any] = {
            "configured": is_valid_custom_url(url),
            "url_set": bool(url),
            "url_masked": mask_webhook_url(url),
            "secret_set": bool(secret),
            "secret_masked": mask_secret(secret),
        }
        if include_secrets:
            res["url"] = url
            res["secret"] = secret
        return res

    def set_custom_webhook(self, *, url: str | None, secret: str | None = None) -> dict[str, Any]:
        with self._lock:
            sec = self._load_json(self._secrets_path)
            if url is not None:
                cleaned_url = str(url).strip()
                if cleaned_url and not is_valid_custom_url(cleaned_url):
                    raise ValueError("第三方 Webhook 地址必须是完整的 HTTP(S) URL")
                if cleaned_url:
                    sec["custom_webhook_url"] = cleaned_url
                else:
                    sec.pop("custom_webhook_url", None)
                    sec.pop("custom_webhook_secret", None)
                    self._save_secrets(sec)
                    return self.get_custom_webhook(include_secrets=False)
            if secret is not None and sec.get("custom_webhook_url"):
                cleaned_sec = str(secret).strip()
                if cleaned_sec:
                    sec["custom_webhook_secret"] = cleaned_sec
                else:
                    sec.pop("custom_webhook_secret", None)
            self._save_secrets(sec)
        return self.get_custom_webhook(include_secrets=False)

    # ── Email SMTP ─────────────────────────────────────────────────

    def get_email_smtp(self, *, include_secrets: bool = True) -> dict[str, Any]:
        with self._lock:
            cfg, sec = self._load_both()
        raw = cfg.get("email_smtp_config")
        if not isinstance(raw, dict):
            raw = {}
        security = str(raw.get("security") or _EMAIL_SMTP_DEFAULTS["security"]).lower()
        if security not in SMTP_SECURITY_MODES:
            security = _EMAIL_SMTP_DEFAULTS["security"]
        try:
            port = int(raw.get("port", _EMAIL_SMTP_DEFAULTS["port"]))
        except (TypeError, ValueError):
            port = _EMAIL_SMTP_DEFAULTS["port"]
        if not 1 <= port <= 65535:
            port = _EMAIL_SMTP_DEFAULTS["port"]
        recipients_raw = raw.get("to_addresses")
        recipients = (
            [str(item).strip() for item in recipients_raw if str(item).strip()]
            if isinstance(recipients_raw, list)
            else []
        )
        host = str(raw.get("host") or "").strip()
        username = str(raw.get("username") or "").strip()
        from_address = str(raw.get("from_address") or "").strip()
        password = str(sec.get("email_smtp_password") or "")
        configured = bool(
            host
            and from_address
            and recipients
            and (not username or bool(password))
        )
        res: dict[str, Any] = {
            "host": host,
            "port": port,
            "security": security,
            "username": username,
            "from_address": from_address,
            "to_addresses": recipients,
            "configured": configured,
            "password_set": bool(password),
            "password_masked": "••••••" if password else "",
        }
        if include_secrets:
            res["password"] = password
        return res

    def set_email_smtp(
        self,
        *,
        host: str,
        port: int = 465,
        security: str = "ssl",
        username: str = "",
        password: str | None = None,
        from_address: str = "",
        to_addresses: list[str] | None = None,
    ) -> dict[str, Any]:
        cleaned_host = (host or "").strip()
        cleaned_user = (username or "").strip()
        cleaned_from = (from_address or cleaned_user).strip()
        cleaned_security = (security or "ssl").strip().lower()
        if cleaned_security not in SMTP_SECURITY_MODES:
            raise ValueError("加密方式仅支持 ssl / starttls / none")
        if not 1 <= int(port) <= 65535:
            raise ValueError("端口必须在 1~65535 之间")
        recipients = list(dict.fromkeys(str(item).strip() for item in (to_addresses or []) if str(item).strip()))

        with self._lock:
            cfg, sec = self._load_both()
            if cleaned_host:
                if not cleaned_from or not is_valid_email(cleaned_from):
                    raise ValueError("请填写有效的发件人邮箱")
                if not recipients or any(not is_valid_email(addr) for addr in recipients):
                    raise ValueError("请至少填写一个有效的收件人邮箱")
                effective_pwd = str(sec.get("email_smtp_password") or "") if password is None else password
                if cleaned_user and not effective_pwd:
                    raise ValueError("已填写 SMTP 登录用户名，请同时填写密码或授权码")
            else:
                cleaned_user = ""
                cleaned_from = ""
                recipients = []

            cfg["email_smtp_config"] = {
                "host": cleaned_host,
                "port": int(port),
                "security": cleaned_security,
                "username": cleaned_user,
                "from_address": cleaned_from,
                "to_addresses": recipients,
            }
            if not cleaned_host or not cleaned_user:
                sec.pop("email_smtp_password", None)
            elif password is not None:
                if password:
                    sec["email_smtp_password"] = password
                else:
                    sec.pop("email_smtp_password", None)

            self._save_config(cfg)
            self._save_secrets(sec)
        return self.get_email_smtp(include_secrets=False)

    # ── WeCom Intelligent Bot (Long Connection) ────────────────────

    def get_wecom_bot(self, *, include_secrets: bool = True) -> dict[str, Any]:
        with self._lock:
            cfg, sec = self._load_both()
        bot_id = str(sec.get("wecom_bot_id") or "").strip()
        secret = str(sec.get("wecom_bot_secret") or "").strip()
        enabled = bool(cfg.get("wecom_bot_enabled", False)) and bool(bot_id) and bool(secret)
        res: dict[str, Any] = {
            "configured": bool(bot_id) and bool(secret),
            "enabled": enabled,
            "bot_id_set": bool(bot_id),
            "bot_id_masked": mask_secret(bot_id, prefix=4, suffix=4),
            "secret_set": bool(secret),
            "secret_masked": mask_secret(secret, prefix=3, suffix=4),
        }
        if include_secrets:
            res["bot_id"] = bot_id
            res["secret"] = secret
        return res

    def set_wecom_bot(
        self,
        *,
        bot_id: str | None = None,
        secret: str | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            cfg, sec = self._load_both()
            if bot_id is not None:
                cleaned_id = str(bot_id).strip()
                if cleaned_id:
                    sec["wecom_bot_id"] = cleaned_id
                else:
                    sec.pop("wecom_bot_id", None)
            if secret is not None:
                cleaned_sec = str(secret).strip()
                if cleaned_sec:
                    sec["wecom_bot_secret"] = cleaned_sec
                else:
                    sec.pop("wecom_bot_secret", None)
            cur_id = str(sec.get("wecom_bot_id") or "").strip()
            cur_sec = str(sec.get("wecom_bot_secret") or "").strip()
            if enabled is not None:
                cfg["wecom_bot_enabled"] = bool(enabled) and bool(cur_id) and bool(cur_sec)
            elif not cur_id or not cur_sec:
                cfg["wecom_bot_enabled"] = False
            self._save_config(cfg)
            self._save_secrets(sec)
        return self.get_wecom_bot(include_secrets=False)

    # ── Default Channels & Per-Scene Rules ─────────────────────────

    def get_default_channels(self) -> list[str]:
        with self._lock:
            cfg = self._load_json(self._config_path)
        raw = cfg.get("default_channels")
        if not isinstance(raw, list):
            return []
        valid_feishu = {item["id"] for item in self.get_feishu_webhooks(include_secrets=False)}
        return [
            ch for ch in clean_push_channels(raw)
            if not is_feishu_channel(ch) or ch in valid_feishu
        ]

    def set_default_channels(self, channels: Iterable[str]) -> list[str]:
        valid_feishu = {item["id"] for item in self.get_feishu_webhooks(include_secrets=False)}
        cleaned = [
            ch for ch in clean_push_channels(channels)
            if not is_feishu_channel(ch) or ch in valid_feishu
        ]
        with self._lock:
            cfg = self._load_json(self._config_path)
            cfg["default_channels"] = cleaned
            self._save_config(cfg)
        return cleaned

    def get_scenes(self) -> list[dict[str, Any]]:
        with self._lock:
            cfg = self._load_json(self._config_path)
        raw_scenes = cfg.get("scenes")
        stored: dict[str, Any] = raw_scenes if isinstance(raw_scenes, dict) else {}
        valid_feishu = {item["id"] for item in self.get_feishu_webhooks(include_secrets=False)}

        result: list[dict[str, Any]] = []
        for meta in BUILTIN_SCENES:
            sid = meta["id"]
            entry = stored.get(sid) if isinstance(stored.get(sid), dict) else {}
            enabled = bool(entry.get("enabled", meta["default_enabled"]))
            use_default = bool(entry.get("use_default", True))
            raw_ch = entry.get("channels") if isinstance(entry.get("channels"), list) else []
            channels = [
                ch for ch in clean_push_channels(raw_ch)
                if not is_feishu_channel(ch) or ch in valid_feishu
            ]
            result.append({
                "id": sid,
                "name": meta["name"],
                "desc": meta["desc"],
                "enabled": enabled,
                "use_default": use_default,
                "channels": channels,
            })
        return result

    def set_scene(
        self,
        scene_id: str,
        *,
        enabled: bool | None = None,
        use_default: bool | None = None,
        channels: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        if scene_id not in BUILTIN_SCENE_MAP:
            raise ValueError(f"未知业务场景: {scene_id}")
        valid_feishu = {item["id"] for item in self.get_feishu_webhooks(include_secrets=False)}
        with self._lock:
            cfg = self._load_json(self._config_path)
            scenes = cfg.get("scenes")
            if not isinstance(scenes, dict):
                scenes = {}
            cur = copy.deepcopy(scenes.get(scene_id)) if isinstance(scenes.get(scene_id), dict) else {}
            meta = BUILTIN_SCENE_MAP[scene_id]
            if enabled is not None:
                cur["enabled"] = bool(enabled)
            elif "enabled" not in cur:
                cur["enabled"] = meta["default_enabled"]
            if use_default is not None:
                cur["use_default"] = bool(use_default)
            elif "use_default" not in cur:
                cur["use_default"] = True
            if channels is not None:
                cur["channels"] = [
                    ch for ch in clean_push_channels(channels)
                    if not is_feishu_channel(ch) or ch in valid_feishu
                ]
            elif "channels" not in cur:
                cur["channels"] = []
            scenes[scene_id] = cur
            cfg["scenes"] = scenes
            self._save_config(cfg)

        for item in self.get_scenes():
            if item["id"] == scene_id:
                return item
        raise RuntimeError(f"Scene missing after save: {scene_id}")

    def resolve_scene_channels(self, scene_id: str | None) -> tuple[bool, list[str]]:
        """Return (enabled, channel_ids) for a business scene or default channels."""
        if not scene_id:
            return True, self.get_default_channels()
        for item in self.get_scenes():
            if item["id"] == scene_id:
                if not item["enabled"]:
                    return False, []
                if item["use_default"]:
                    return True, self.get_default_channels()
                return True, list(item["channels"])
        return True, self.get_default_channels()

    def public_snapshot(self, wecom_bot_status: dict[str, Any] | None = None) -> dict[str, Any]:
        """Return safe, masked settings snapshot for UI consumption."""
        wecom_url = self.get_wecom_webhook_url()
        wecom_bot = self.get_wecom_bot(include_secrets=False)
        return {
            "feishu_webhooks": self.get_feishu_webhooks(include_secrets=False),
            "wecom": {
                "configured": is_valid_wecom_url(wecom_url),
                "url_set": bool(wecom_url),
                "url_masked": mask_webhook_url(wecom_url),
            },
            "custom": self.get_custom_webhook(include_secrets=False),
            "email": self.get_email_smtp(include_secrets=False),
            "wecom_bot": {
                **wecom_bot,
                "status": wecom_bot_status or {
                    "enabled": wecom_bot["enabled"],
                    "running": False,
                    "connected": False,
                    "last_error": "",
                },
            },
            "default_channels": self.get_default_channels(),
            "scenes": self.get_scenes(),
            "limits": {"max_feishu_webhooks": MAX_FEISHU_WEBHOOKS},
        }
