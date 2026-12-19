"""General-purpose outbound notification dispatcher and business scene helpers."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor
import logging
from typing import Any, Iterable

from . import adapters
from .store import (
    NotifyConfigStore,
    clean_push_channels,
    is_feishu_channel,
    is_valid_custom_url,
    is_valid_feishu_url,
    is_valid_wecom_url,
)
from .wecom_bot import WecomBotService

logger = logging.getLogger(__name__)


class NotifyService:
    """Coordinates scene routing, channel delivery, and diagnostic testing."""

    def __init__(
        self,
        store: NotifyConfigStore,
        *,
        wecom_bot_service: WecomBotService | None = None,
    ) -> None:
        self.store = store
        self.wecom_bot_service = wecom_bot_service
        self._executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="notify-dispatch")

    def test_channel(self, channel_id: str) -> dict[str, Any]:
        """Send a single-attempt diagnostic message using the saved channel config."""
        title = "星枢跨境中台 · 推送测试"
        body = "如果你看到这条消息，说明当前推送通道配置正确。"

        if is_feishu_channel(channel_id):
            target = self.store.get_feishu_webhook(channel_id, include_secrets=True)
            if target is None:
                return {"ok": False, "channel": channel_id, "detail": "未找到该飞书通道，请先保存配置"}
            url = target.get("url", "")
            label = target.get("name") or "飞书"
            if not url:
                return {"ok": False, "channel": channel_id, "detail": f"尚未配置「{label}」Webhook，请先保存"}
            if not is_valid_feishu_url(url):
                return {"ok": False, "channel": channel_id, "detail": f"已保存的「{label}」Webhook 地址非法，请重新保存"}
            test_body = body if label in ("", "飞书") else f"通道：{label}\n{body}"
            ok = adapters.send_feishu(
                url,
                title,
                test_body,
                target.get("secret", ""),
                max_attempts=1,
            )
            return self._test_outcome(channel_id, ok)

        if channel_id == "wecom":
            url = self.store.get_wecom_webhook_url()
            if not url:
                return {"ok": False, "channel": channel_id, "detail": "尚未配置企业微信 Webhook，请先保存"}
            if not is_valid_wecom_url(url):
                return {"ok": False, "channel": channel_id, "detail": "已保存的企业微信 Webhook 地址非法，请重新保存"}
            ok = adapters.send_wecom(url, title, body, max_attempts=1)
            return self._test_outcome(channel_id, ok)

        if channel_id == "custom":
            cfg = self.store.get_custom_webhook(include_secrets=True)
            url = cfg.get("url", "")
            if not url:
                return {"ok": False, "channel": channel_id, "detail": "尚未配置第三方系统 Webhook，请先保存"}
            if not is_valid_custom_url(url):
                return {"ok": False, "channel": channel_id, "detail": "已保存的第三方系统 Webhook 地址非法，请重新保存"}
            ok = adapters.send_custom(
                url,
                title,
                body,
                event_type="test",
                data={"source": "nexus_ops", "channel": "custom"},
                secret=cfg.get("secret", ""),
                max_attempts=1,
            )
            return self._test_outcome(channel_id, ok)

        if channel_id == "email":
            cfg = self.store.get_email_smtp(include_secrets=True)
            if not cfg.get("configured"):
                return {"ok": False, "channel": channel_id, "detail": "尚未完整配置邮件 SMTP，请先保存"}
            ok = adapters.send_email(
                cfg,
                cfg.get("password", ""),
                title,
                body,
                max_attempts=1,
            )
            return self._test_outcome(channel_id, ok)

        if channel_id == "wecom_bot":
            if self.wecom_bot_service is None:
                return {"ok": False, "channel": channel_id, "detail": "智能机器人服务未初始化"}
            ok, detail = self.wecom_bot_service.test_connection()
            return {"ok": ok, "channel": channel_id, "detail": detail}

        return {"ok": False, "channel": channel_id, "detail": f"不支持的推送通道: {channel_id}"}

    @staticmethod
    def _test_outcome(channel_id: str, ok: bool) -> dict[str, Any]:
        if ok:
            return {"ok": True, "channel": channel_id, "detail": "测试消息已发送，请检查对应接收端"}
        return {"ok": False, "channel": channel_id, "detail": "推送失败：网络不可达或地址/密钥不正确，请检查配置"}

    def _deliver_one(
        self,
        channel_id: str,
        *,
        event_type: str,
        title: str,
        body: str,
        markdown: str | None = None,
        subtitle: str = "",
        data: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if is_feishu_channel(channel_id):
            target = self.store.get_feishu_webhook(channel_id, include_secrets=True)
            if target is None or not target.get("configured"):
                return {"status": "skipped", "reason": "unconfigured"}
            if markdown:
                ok = adapters.send_feishu_card(
                    target["url"],
                    title,
                    subtitle,
                    markdown,
                    target.get("secret", ""),
                )
            else:
                ok = adapters.send_feishu(
                    target["url"],
                    title,
                    body,
                    target.get("secret", ""),
                )
            return {"status": "sent" if ok else "failed"}

        if channel_id == "wecom":
            url = self.store.get_wecom_webhook_url()
            if not is_valid_wecom_url(url):
                return {"status": "skipped", "reason": "unconfigured"}
            if markdown:
                ok = adapters.send_wecom_markdown(url, title, markdown)
            else:
                ok = adapters.send_wecom(url, title, body)
            return {"status": "sent" if ok else "failed"}

        if channel_id == "custom":
            cfg = self.store.get_custom_webhook(include_secrets=True)
            url = cfg.get("url", "")
            if not is_valid_custom_url(url):
                return {"status": "skipped", "reason": "unconfigured"}
            ok = adapters.send_custom(
                url,
                title,
                body,
                event_type=event_type,
                data=data,
                secret=cfg.get("secret", ""),
            )
            return {"status": "sent" if ok else "failed"}

        if channel_id == "email":
            cfg = self.store.get_email_smtp(include_secrets=True)
            if not cfg.get("configured"):
                return {"status": "skipped", "reason": "unconfigured"}
            ok = adapters.send_email(cfg, cfg.get("password", ""), title, body)
            return {"status": "sent" if ok else "failed"}

        return {"status": "skipped", "reason": "unsupported"}

    def dispatch(
        self,
        *,
        event_type: str,
        title: str,
        body: str,
        markdown: str | None = None,
        subtitle: str = "",
        data: dict[str, Any] | None = None,
        scene: str | None = None,
        channels: Iterable[str] | None = None,
    ) -> dict[str, Any]:
        """Deliver a notification across resolved scene/default or explicit channels."""
        if channels is not None:
            target_channels = clean_push_channels(channels)
            enabled = True
        else:
            enabled, target_channels = self.store.resolve_scene_channels(scene)

        if not enabled:
            return {"ok": False, "skipped": True, "reason": "scene_disabled", "scene": scene, "results": {}}
        if not target_channels:
            return {"ok": False, "skipped": True, "reason": "no_channels", "scene": scene, "results": {}}

        results: dict[str, dict[str, Any]] = {}
        any_sent = False
        for ch_id in target_channels:
            try:
                res = self._deliver_one(
                    ch_id,
                    event_type=event_type,
                    title=title,
                    body=body,
                    markdown=markdown,
                    subtitle=subtitle,
                    data=data,
                )
            except Exception as exc:
                logger.warning("通知发送异常 (channel=%s): %s", ch_id, type(exc).__name__)
                res = {"status": "failed", "reason": type(exc).__name__}
            results[ch_id] = res
            if res.get("status") == "sent":
                any_sent = True

        return {
            "ok": any_sent,
            "skipped": False,
            "scene": scene,
            "results": results,
        }

    def dispatch_async(
        self,
        *,
        event_type: str,
        title: str,
        body: str,
        markdown: str | None = None,
        subtitle: str = "",
        data: dict[str, Any] | None = None,
        scene: str | None = None,
        channels: Iterable[str] | None = None,
    ) -> Future[dict[str, Any]]:
        """Submit notification delivery to background thread pool."""
        return self._executor.submit(
            self.dispatch,
            event_type=event_type,
            title=title,
            body=body,
            markdown=markdown,
            subtitle=subtitle,
            data=data,
            scene=scene,
            channels=channels,
        )

    def notify_restock_finalized(
        self,
        *,
        marketplace: str,
        plan_code: str,
        items: list[dict[str, Any]],
        operator: str = "",
        note: str = "",
        async_send: bool = False,
    ) -> dict[str, Any] | Future[dict[str, Any]]:
        """Format and dispatch FBA restock manual-finalized quantity notice for warehouse."""
        mkt = (marketplace or "US").upper().strip()
        pcode = (plan_code or "").strip()
        title = f"FBA 补货人工定稿通知 · {mkt} {pcode}".strip()
        subtitle = f"操作人：{operator or '系统'}"

        lines = [f"站点：{mkt} | 补货批次：{pcode or '-'}"]
        md_lines = [f"**站点**：{mkt}　|　**补货批次**：`{pcode or '-'}`", ""]
        if operator:
            lines.append(f"定稿人：{operator}")
            md_lines.append(f"**定稿人**：{operator}")
        if note:
            lines.append(f"备注：{note}")
            md_lines.append(f"**备注**：{note}")
        lines.append(f"变更明细（共 {len(items)} 项）：")
        md_lines.append(f"\n**变更明细（共 {len(items)} 项）**：")

        for item in items[:20]:
            msku = str(item.get("msku") or "-")
            item_name = str(item.get("item_name") or "").strip()
            item_note = str(item.get("note") or "").strip()
            qty = item.get("final_ship_qty")
            prev = item.get("prev_qty")
            if prev is not None and qty is not None:
                delta = f"{prev} → {qty}"
            elif prev is None and qty is not None:
                delta = f"未定稿 → {qty}"
            elif prev is not None and qty is None:
                delta = f"{prev} → 已清空"
            else:
                delta = "已清空"
            name_part = f"（{item_name}）" if item_name else ""
            note_part = f" | 备注：{item_note}" if item_note else ""
            lines.append(f"- {msku}{name_part}: {delta}{note_part}")
            md_lines.append(f"- `{msku}`{name_part}：**{delta}**{note_part}")
        if len(items) > 20:
            extra = f"…其余 {len(items) - 20} 项请回中台查看"
            lines.append(extra)
            md_lines.append(extra)

        body = "\n".join(lines)
        markdown = "\n".join(md_lines)
        payload = {
            "marketplace": mkt,
            "plan_code": pcode,
            "operator": operator,
            "note": note,
            "items": items,
        }
        fn = self.dispatch_async if async_send else self.dispatch
        return fn(
            event_type="restock_finalized",
            title=title,
            body=body,
            markdown=markdown,
            subtitle=subtitle,
            data=payload,
            scene="restock_finalized",
        )

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False)
