"""General outbound notification subsystem (Feishu, WeCom, Custom Webhook, SMTP Email, WeCom Bot)."""

from .routes import install_notify_routes
from .service import NotifyService
from .store import (
    BUILTIN_SCENES,
    DEFAULT_CONFIG_PATH,
    DEFAULT_SECRETS_PATH,
    FEISHU_CHANNEL_DEFAULT,
    FEISHU_CHANNEL_PREFIX,
    MAX_FEISHU_WEBHOOKS,
    NotifyConfigStore,
    clean_push_channels,
    is_feishu_channel,
    is_valid_custom_url,
    is_valid_email,
    is_valid_feishu_url,
    is_valid_push_channel,
    is_valid_wecom_url,
    mask_secret,
    mask_webhook_url,
    normalize_wecom_url,
)
from .wecom_bot import WecomBotService

__all__ = [
    "BUILTIN_SCENES",
    "DEFAULT_CONFIG_PATH",
    "DEFAULT_SECRETS_PATH",
    "FEISHU_CHANNEL_DEFAULT",
    "FEISHU_CHANNEL_PREFIX",
    "MAX_FEISHU_WEBHOOKS",
    "NotifyConfigStore",
    "NotifyService",
    "WecomBotService",
    "clean_push_channels",
    "install_notify_routes",
    "is_feishu_channel",
    "is_valid_custom_url",
    "is_valid_email",
    "is_valid_feishu_url",
    "is_valid_push_channel",
    "is_valid_wecom_url",
    "mask_secret",
    "mask_webhook_url",
    "normalize_wecom_url",
]
