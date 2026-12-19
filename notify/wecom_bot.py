"""WeCom Intelligent Robot WebSocket long-connection keepalive & diagnostic probe."""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import uuid
from typing import Any

from .store import NotifyConfigStore, mask_secret

logger = logging.getLogger(__name__)

WECOM_WS_URL = "wss://openws.work.weixin.qq.com"
_HEARTBEAT_INTERVAL = 30.0
_RECONNECT_BASE_DELAY = 5.0
_RECONNECT_CAP = 60.0


async def probe_wecom_bot_ws(
    bot_id: str,
    secret: str,
    *,
    ws_url: str = WECOM_WS_URL,
    timeout: float = 10.0,
) -> tuple[bool, str]:
    """Perform a single aibot_subscribe handshake to verify BotID + Secret."""
    import websockets

    try:
        async with websockets.connect(
            ws_url,
            ping_interval=None,
            open_timeout=timeout,
            close_timeout=3,
        ) as ws:
            frame = {
                "cmd": "aibot_subscribe",
                "headers": {"req_id": str(uuid.uuid4())},
                "body": {"bot_id": bot_id, "secret": secret},
            }
            await ws.send(json.dumps(frame))
            raw = await asyncio.wait_for(ws.recv(), timeout=timeout)
            resp = json.loads(raw)
            errcode = resp.get("errcode", resp.get("body", {}).get("errcode", -1))
            if errcode == 0:
                return True, "智能机器人长连接鉴权成功"
            errmsg = resp.get("errmsg", resp.get("body", {}).get("errmsg", "未知错误"))
            return False, f"鉴权失败 (errcode={errcode}): {errmsg}"
    except asyncio.TimeoutError:
        return False, "智能机器人连接或鉴权响应超时"
    except Exception as exc:
        return False, f"连接失败: {type(exc).__name__}"


class WecomBotService:
    """Manages the WeCom Intelligent Robot WebSocket keepalive thread."""

    def __init__(self, store: NotifyConfigStore, *, ws_url: str = WECOM_WS_URL) -> None:
        self._store = store
        self._ws_url = ws_url
        self._lock = threading.Lock()
        self._running = False
        self._thread: threading.Thread | None = None
        self._ws_loop: asyncio.AbstractEventLoop | None = None
        self._connected = False
        self._last_error: str = ""

    def start(self) -> bool:
        bot_cfg = self._store.get_wecom_bot(include_secrets=True)
        bot_id = bot_cfg.get("bot_id", "")
        secret = bot_cfg.get("secret", "")
        if not bot_id or not secret:
            return False
        with self._lock:
            if self._running:
                return False
            self._running = True
            self._last_error = ""
            self._thread = threading.Thread(
                target=self._run_loop,
                name="wecom-bot-keepalive",
                daemon=True,
            )
            self._thread.start()
        logger.info("智能机器人长连接服务已启动 (bot_id=%s)", mask_secret(bot_id))
        return True

    def stop(self) -> None:
        with self._lock:
            self._running = False
            loop = self._ws_loop
            thread = self._thread
        if loop and loop.is_running():
            loop.call_soon_threadsafe(loop.stop)
        if thread and thread is not threading.current_thread():
            thread.join(timeout=8)
        with self._lock:
            self._thread = None
            self._ws_loop = None
            self._connected = False

    def boot_check(self) -> None:
        try:
            bot_cfg = self._store.get_wecom_bot(include_secrets=False)
            if bot_cfg.get("enabled"):
                self.start()
        except Exception as exc:
            logger.warning("智能机器人启动自检失败: %s", type(exc).__name__)

    def apply_credential_change(self) -> None:
        was_running = self._running
        if was_running:
            self.stop()
        bot_cfg = self._store.get_wecom_bot(include_secrets=False)
        if bot_cfg.get("enabled"):
            self.start()

    def test_connection(self) -> tuple[bool, str]:
        bot_cfg = self._store.get_wecom_bot(include_secrets=True)
        bot_id = bot_cfg.get("bot_id", "")
        secret = bot_cfg.get("secret", "")
        if not bot_id or not secret:
            return False, "尚未配置智能机器人 BotID 与 Secret，请先保存"
        if self._connected:
            return True, "智能机器人长连接在线且鉴权正常"
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(
                probe_wecom_bot_ws(bot_id, secret, ws_url=self._ws_url)
            )
        finally:
            loop.close()

    def status(self) -> dict[str, Any]:
        bot_cfg = self._store.get_wecom_bot(include_secrets=False)
        return {
            "enabled": bool(bot_cfg.get("enabled")),
            "running": self._running,
            "connected": self._connected,
            "configured": bool(bot_cfg.get("configured")),
            "last_error": self._last_error,
        }

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        with self._lock:
            self._ws_loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(self._connect_loop())
        except Exception as exc:
            if not isinstance(exc, RuntimeError) or "Event loop stopped" not in str(exc):
                self._last_error = type(exc).__name__
                logger.warning("智能机器人连接线程异常: %s", self._last_error)
        finally:
            with self._lock:
                self._connected = False
                self._ws_loop = None
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(
                        asyncio.wait_for(
                            asyncio.gather(*pending, return_exceptions=True),
                            timeout=3.0,
                        )
                    )
            except Exception:
                pass
            try:
                loop.close()
            except Exception:
                pass

    async def _connect_loop(self) -> None:
        import websockets

        attempt = 0
        while self._running:
            bot_cfg = self._store.get_wecom_bot(include_secrets=True)
            bot_id = bot_cfg.get("bot_id", "")
            secret = bot_cfg.get("secret", "")
            if not bot_id or not secret:
                self._last_error = "缺少 BotID 或 Secret"
                await self._sleep_interruptible(5.0)
                continue

            try:
                async with websockets.connect(
                    self._ws_url,
                    ping_interval=None,
                    close_timeout=5,
                ) as ws:
                    subscribe_frame = {
                        "cmd": "aibot_subscribe",
                        "headers": {"req_id": str(uuid.uuid4())},
                        "body": {"bot_id": bot_id, "secret": secret},
                    }
                    await ws.send(json.dumps(subscribe_frame))
                    resp_raw = await asyncio.wait_for(ws.recv(), timeout=15)
                    resp = json.loads(resp_raw)
                    errcode = resp.get("errcode", resp.get("body", {}).get("errcode", -1))
                    if errcode != 0:
                        errmsg = resp.get("errmsg", resp.get("body", {}).get("errmsg", "未知错误"))
                        self._last_error = f"鉴权失败(errcode={errcode}): {errmsg}"
                        logger.warning("智能机器人鉴权失败: errcode=%s", errcode)
                        await self._sleep_interruptible(30.0)
                        continue

                    with self._lock:
                        self._connected = True
                    self._last_error = ""
                    attempt = 0
                    await self._maintain_connection(ws)
            except asyncio.TimeoutError:
                self._last_error = "鉴权响应超时"
            except Exception as exc:
                self._last_error = type(exc).__name__
            finally:
                with self._lock:
                    self._connected = False

            if not self._running:
                break
            attempt += 1
            delay = min(_RECONNECT_BASE_DELAY * (2 ** (attempt - 1)), _RECONNECT_CAP)
            await self._sleep_interruptible(delay)

    async def _maintain_connection(self, ws: Any) -> None:
        while self._running:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=_HEARTBEAT_INTERVAL)
                self._log_incoming(raw)
                continue
            except asyncio.TimeoutError:
                pass
            await ws.send(json.dumps({"cmd": "ping"}))

    @staticmethod
    def _log_incoming(raw: Any) -> None:
        try:
            frame = json.loads(raw)
        except (ValueError, TypeError):
            return
        cmd = frame.get("cmd", "?")
        logger.debug("智能机器人收到帧 cmd=%s", cmd)

    async def _sleep_interruptible(self, seconds: float) -> None:
        waited = 0.0
        while self._running and waited < seconds:
            await asyncio.sleep(min(0.5, seconds - waited))
            waited += 0.5
