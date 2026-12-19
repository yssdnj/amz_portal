"""Outbound notification transport adapters (Feishu, WeCom, Custom JSON Webhook, SMTP Email)."""
from __future__ import annotations

import base64
from contextlib import suppress
from email.message import EmailMessage
import hashlib
import hmac
import json
import logging
import smtplib
import time
from typing import Any

from .store import (
    SMTP_SECURITY_MODES,
    is_valid_custom_url,
    is_valid_email,
    is_valid_feishu_url,
    is_valid_wecom_url,
    mask_webhook_url,
    normalize_wecom_url,
)

logger = logging.getLogger(__name__)

_FEISHU_TEXT_MAX_LEN = 2000
_FEISHU_CARD_MAX_LEN = 28000
_WECOM_TEXT_MAX_BYTES = 2000
_WECOM_MD_MAX_BYTES = 4000
_WECOM_TRUNCATED_HINT = "\n\n…内容较长已截断，完整明细请回到星枢跨境中台查看。"


def _truncate_chars(text: str, limit: int) -> str:
    cleaned = (text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[:limit] + "…"


def _truncate_to_bytes(text: str, max_bytes: int, suffix: str = "…") -> str:
    cleaned = (text or "").strip()
    encoded = cleaned.encode("utf-8")
    if len(encoded) <= max_bytes:
        return cleaned
    suffix_bytes = suffix.encode("utf-8")
    budget = max(0, max_bytes - len(suffix_bytes))
    return encoded[:budget].decode("utf-8", errors="ignore") + suffix


def _gen_feishu_sign(timestamp: str, secret: str) -> str:
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(string_to_sign.encode("utf-8"), digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


# ── Feishu Group Webhook ─────────────────────────────────────────

def _post_feishu(
    webhook_url: str,
    payload: dict[str, Any],
    secret: str = "",
    *,
    max_attempts: int = 3,
) -> bool:
    import httpx

    last_err = ""
    masked_target = mask_webhook_url(webhook_url)
    for attempt in range(1, max(1, max_attempts) + 1):
        try:
            body = dict(payload)
            if secret:
                ts = str(int(time.time()))
                body["timestamp"] = ts
                body["sign"] = _gen_feishu_sign(ts, secret)
            resp = httpx.post(webhook_url, json=body, timeout=5.0)
            if resp.status_code == 200:
                try:
                    data = resp.json()
                except ValueError:
                    return True
                if isinstance(data, dict):
                    code = data.get("code", data.get("StatusCode", 0))
                    if code == 0:
                        return True
                    logger.warning("飞书推送业务失败 (%s): code=%s msg=%s", masked_target, code, data.get("msg"))
                    return False
                return True
            last_err = f"HTTP {resp.status_code}"
            if resp.status_code < 500:
                logger.warning("飞书推送客户端错误 (%s): %s", masked_target, last_err)
                return False
        except Exception as exc:
            last_err = type(exc).__name__
        if attempt < max_attempts:
            time.sleep(min(2 ** (attempt - 1), 3))

    logger.warning("飞书推送最终失败 (%s, attempts=%d): %s", masked_target, max_attempts, last_err)
    return False


def send_feishu(
    webhook_url: str,
    title: str,
    body: str,
    secret: str = "",
    *,
    max_attempts: int = 3,
) -> bool:
    if not is_valid_feishu_url(webhook_url):
        return False
    text = _truncate_chars(f"{title}\n{body}".strip(), _FEISHU_TEXT_MAX_LEN)
    if not text:
        return False
    return _post_feishu(
        webhook_url,
        {"msg_type": "text", "content": {"text": text}},
        secret,
        max_attempts=max_attempts,
    )


def send_feishu_card(
    webhook_url: str,
    title: str,
    subtitle: str,
    body_md: str,
    secret: str = "",
    *,
    max_attempts: int = 3,
) -> bool:
    if not is_valid_feishu_url(webhook_url):
        return False
    elements: list[dict[str, Any]] = []
    if (subtitle or "").strip():
        elements.append({
            "tag": "div",
            "text": {"tag": "lark_md", "content": f"**{subtitle.strip()}**"},
        })
        elements.append({"tag": "hr"})
    elements.append({
        "tag": "div",
        "text": {"tag": "lark_md", "content": _truncate_chars(body_md, _FEISHU_CARD_MAX_LEN)},
    })
    card = {
        "config": {"wide_screen_mode": True},
        "header": {
            "title": {"tag": "plain_text", "content": (title or "星枢跨境中台通知")[:100]},
            "template": "blue",
        },
        "elements": elements,
    }
    return _post_feishu(
        webhook_url,
        {"msg_type": "interactive", "card": card},
        secret,
        max_attempts=max_attempts,
    )


# ── WeCom Group Webhook ──────────────────────────────────────────

def _post_wecom(webhook_url: str, payload: dict[str, Any], *, max_attempts: int = 2) -> bool:
    import httpx

    masked_target = mask_webhook_url(webhook_url)
    last_err = ""
    for attempt in range(1, max(1, max_attempts) + 1):
        try:
            resp = httpx.post(webhook_url, json=payload, timeout=5.0)
            if resp.status_code == 200:
                try:
                    data = resp.json()
                except ValueError:
                    return True
                if isinstance(data, dict):
                    if data.get("errcode") == 0:
                        return True
                    logger.warning("企业微信推送业务失败 (%s): errcode=%s", masked_target, data.get("errcode"))
                    return False
                return True
            last_err = f"HTTP {resp.status_code}"
            if resp.status_code < 500:
                logger.warning("企业微信推送客户端错误 (%s): %s", masked_target, last_err)
                return False
        except Exception as exc:
            last_err = type(exc).__name__
        if attempt < max_attempts:
            time.sleep(1)

    logger.warning("企业微信推送最终失败 (%s): %s", masked_target, last_err)
    return False


def send_wecom(
    webhook_url: str,
    title: str,
    body: str,
    *,
    max_attempts: int = 2,
) -> bool:
    normalized = normalize_wecom_url(webhook_url)
    if not is_valid_wecom_url(normalized):
        return False
    text = _truncate_to_bytes(f"{title}\n{body}".strip(), _WECOM_TEXT_MAX_BYTES)
    if not text:
        return False
    return _post_wecom(normalized, {"msgtype": "text", "text": {"content": text}}, max_attempts=max_attempts)


def send_wecom_markdown(
    webhook_url: str,
    title: str,
    body_md: str,
    *,
    max_attempts: int = 2,
) -> bool:
    normalized = normalize_wecom_url(webhook_url)
    if not is_valid_wecom_url(normalized):
        return False
    raw = f"## {title}\n\n{body_md}".strip()
    content = _truncate_to_bytes(raw, _WECOM_MD_MAX_BYTES, suffix=_WECOM_TRUNCATED_HINT)
    if not content.strip():
        return False
    return _post_wecom(normalized, {"msgtype": "markdown", "markdown": {"content": content}}, max_attempts=max_attempts)


# ── Generic Third-Party JSON Webhook ─────────────────────────────

def send_custom(
    webhook_url: str,
    title: str,
    body: str,
    event_type: str = "notification",
    data: dict[str, Any] | None = None,
    secret: str = "",
    *,
    max_attempts: int = 3,
) -> bool:
    """POST stable JSON envelope; optional HMAC-SHA256 in X-NexusOps-Signature."""
    if not is_valid_custom_url(webhook_url):
        return False
    import httpx

    timestamp = str(int(time.time()))
    payload = {
        "event": str(event_type or "notification"),
        "timestamp": int(timestamp),
        "title": str(title or ""),
        "body": str(body or ""),
        "data": data or {},
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True, default=str
    ).encode("utf-8")
    headers = {"Content-Type": "application/json", "User-Agent": "NexusOps-Webhook/1.0"}
    if secret:
        digest = hmac.new(secret.encode("utf-8"), encoded, hashlib.sha256).hexdigest()
        headers["X-NexusOps-Timestamp"] = timestamp
        headers["X-NexusOps-Signature"] = f"sha256={digest}"

    masked_target = mask_webhook_url(webhook_url)
    last_err = ""
    for attempt in range(1, max(1, max_attempts) + 1):
        try:
            resp = httpx.post(webhook_url, content=encoded, headers=headers, timeout=5.0)
            if 200 <= resp.status_code < 300:
                return True
            last_err = f"HTTP {resp.status_code}"
            if resp.status_code < 500:
                logger.warning("第三方 Webhook 推送失败 (%s): %s", masked_target, last_err)
                return False
        except Exception as exc:
            last_err = type(exc).__name__
        if attempt < max_attempts:
            time.sleep(min(2 ** (attempt - 1), 3))

    logger.warning("第三方 Webhook 推送最终失败 (%s, attempts=%d): %s", masked_target, max_attempts, last_err)
    return False


# ── SMTP Email ───────────────────────────────────────────────────

def is_email_configured(config: dict[str, Any]) -> bool:
    sender = str(config.get("from_address") or config.get("username") or "").strip()
    recipients = config.get("to_addresses") or []
    return bool(config.get("host") and sender and recipients)


def send_email(
    config: dict[str, Any],
    password: str,
    subject: str,
    body: str,
    *,
    max_attempts: int = 2,
) -> bool:
    if not is_email_configured(config):
        return False

    host = str(config.get("host") or "").strip()
    try:
        port = int(config.get("port", 465))
    except (TypeError, ValueError):
        return False
    security = str(config.get("security") or "ssl").lower()
    username = str(config.get("username") or "").strip()
    sender = str(config.get("from_address") or username).strip()
    recipients = [str(item).strip() for item in config.get("to_addresses", []) if str(item).strip()]
    if (
        not 1 <= port <= 65535
        or security not in SMTP_SECURITY_MODES
        or not is_valid_email(sender)
        or not recipients
        or any(not is_valid_email(addr) for addr in recipients)
    ):
        return False

    message = EmailMessage()
    message["Subject"] = str(subject or "星枢跨境中台通知")
    message["From"] = sender
    message["To"] = ", ".join(recipients)
    message.set_content(str(body or ""))

    last_err = ""
    for attempt in range(1, max(1, max_attempts) + 1):
        smtp = None
        try:
            if security == "ssl":
                smtp = smtplib.SMTP_SSL(host, port, timeout=10)
            else:
                smtp = smtplib.SMTP(host, port, timeout=10)
                if security == "starttls":
                    smtp.ehlo()
                    smtp.starttls()
                    smtp.ehlo()
            if username:
                smtp.login(username, password)
            smtp.send_message(message)
            try:
                smtp.quit()
            except Exception:
                with suppress(Exception):
                    smtp.close()
            return True
        except Exception as exc:
            last_err = type(exc).__name__
            if smtp is not None:
                with suppress(Exception):
                    smtp.close()
        if attempt < max_attempts:
            time.sleep(1)

    logger.warning("邮件推送最终失败 (%s:%d, attempts=%d): %s", host, port, max_attempts, last_err)
    return False
