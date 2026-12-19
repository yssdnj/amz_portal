"""MySQL-backed gateway log store."""
from __future__ import annotations

import json
import zlib
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

import pymysql

from ads_tools.config import load_gateway_db_config
from .errors import EntityLocked, GatewayUnavailable
from .timeutil import utcnow


def _pack(value: Any) -> bytes | None:
    if value is None:
        return None
    return zlib.compress(json.dumps(value, ensure_ascii=False, default=str).encode("utf-8"))


def _unpack(blob) -> Any:
    if blob is None:
        return None
    return json.loads(zlib.decompress(blob).decode("utf-8"))


def _js(value: Any) -> str | None:
    return None if value is None else json.dumps(value, ensure_ascii=False, default=str)


def _jl(value: Any) -> Any:
    return json.loads(value) if isinstance(value, (str, bytes)) else value


_BATCH_COLS = (
    "idempotency_key", "parent_key", "body_hash", "call_kind", "caller_type", "caller_id", "purpose",
    "user_confirmed", "machine", "batch_ref", "override_reason", "token_identity", "profile_id",
    "country_code", "ad_product", "method", "path", "request_body", "rollback_of_batch_id", "started_at",
)
_ITEM_COLS = (
    "entity_key", "entity_type", "entity_id", "campaign_id", "ad_group_id", "operation", "before_json",
    "after_json", "changed_fields", "result", "error", "created_id", "irreversible", "rollback_of_item_id",
)


class MySQLGatewayStore:
    def __init__(self, db_config: dict):
        self.db_config = db_config

    @classmethod
    def from_config(cls, path: str | None = None) -> "MySQLGatewayStore":
        try:
            cfg = load_gateway_db_config(path)
        except OSError as exc:
            raise GatewayUnavailable(f"无法读取网关日志数据库配置：{exc}") from exc
        return cls(cfg)

    @contextmanager
    def _conn(self):
        try:
            conn = pymysql.connect(
                host=self.db_config["host"],
                port=self.db_config["port"],
                user=self.db_config["user"],
                password=self.db_config["password"],
                database=self.db_config["database"],
                charset="utf8mb4",
                connect_timeout=15,
                read_timeout=60,
                write_timeout=60,
                cursorclass=pymysql.cursors.DictCursor,
                autocommit=False,
            )
        except pymysql.MySQLError as e:
            raise GatewayUnavailable(f"无法连接网关日志数据库：{e}") from e
        try:
            yield conn
            conn.commit()
        except pymysql.MySQLError as e:
            conn.rollback()
            raise GatewayUnavailable(f"网关日志数据库错误：{e}") from e
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def create_batch(self, row: dict) -> int:
        values = {c: row.get(c) for c in _BATCH_COLS}
        values["request_body"] = _pack(row.get("request_body"))
        values["call_kind"] = values["call_kind"] or "WRITE"
        values["user_confirmed"] = int(bool(values["user_confirmed"]))
        cols = ", ".join(f"`{c}`" for c in values)
        with self._conn() as conn, conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO ads_api_write_batches ({cols}) VALUES ({', '.join(['%s'] * len(values))})",
                tuple(values.values()),
            )
            return cur.lastrowid

    def _batch(self, where: str, arg) -> dict | None:
        with self._conn() as conn, conn.cursor() as cur:
            cur.execute(f"SELECT * FROM ads_api_write_batches WHERE {where}", (arg,))
            row = cur.fetchone()
        if row:
            row["request_body"] = _unpack(row.get("request_body"))
            row["response_body"] = _unpack(row.get("response_body"))
        return row

    def get_batch_by_key(self, key: str) -> dict | None:
        return self._batch("idempotency_key = %s", key)

    def finish_batch(
        self,
        batch_id: int,
        *,
        status: str,
        http_status: int | None,
        response: Any,
        elapsed_ms: int,
        reject_reason: str | None = None,
        finished_at: datetime | None = None,
    ) -> None:
        with self._conn() as conn, conn.cursor() as cur:
            cur.execute(
                "UPDATE ads_api_write_batches SET status=%s, http_status=%s, response_body=%s, elapsed_ms=%s,"
                " reject_reason=%s, finished_at=%s WHERE id=%s",
                (
                    status,
                    http_status,
                    _pack(response),
                    elapsed_ms,
                    None if reject_reason is None else str(reject_reason)[:2000],
                    finished_at or utcnow(),
                    batch_id,
                ),
            )

    def rekey_batch(self, batch_id: int, new_key: str) -> None:
        with self._conn() as conn, conn.cursor() as cur:
            cur.execute("UPDATE ads_api_write_batches SET idempotency_key=%s WHERE id=%s", (new_key, batch_id))

    def add_items(self, batch_id: int, items: list[dict], *, caller_id: str, at: datetime) -> None:
        if not items:
            return
        rows = []
        for it in items:
            v = {c: it.get(c) for c in _ITEM_COLS}
            for c in ("before_json", "after_json", "changed_fields"):
                v[c] = _js(v[c])
            v["irreversible"] = int(bool(v["irreversible"]))
            v["error"] = None if v["error"] is None else str(v["error"])[:2000]
            rows.append((batch_id, *v.values(), caller_id, at))
        cols = ", ".join(f"`{c}`" for c in ("batch_id", *_ITEM_COLS, "caller_id", "changed_at"))
        with self._conn() as conn, conn.cursor() as cur:
            cur.executemany(
                f"INSERT INTO ads_api_write_items ({cols}) VALUES ({', '.join(['%s'] * len(rows[0]))})",
                rows,
            )

    @staticmethod
    def _item_row(r: dict) -> dict:
        for c in ("before_json", "after_json", "changed_fields"):
            r[c] = _jl(r.get(c))
        return r

    def acquire_locks(self, keys: list[str], batch_id: int, caller_id: str, ttl_seconds: int, now: datetime) -> list[dict]:
        keys = sorted(set(keys))
        if not keys:
            return []
        for attempt in (1, 2):
            try:
                return self._acquire_once(keys, batch_id, caller_id, ttl_seconds, now)
            except GatewayUnavailable as exc:
                code = getattr(exc.__cause__, "args", (None,))[0]
                if code not in (1205, 1213):
                    raise
                if attempt == 2:
                    raise EntityLocked([dict(entity_key=k, batch_id=None, caller_id="(concurrent writer)") for k in keys]) from exc
        return []

    def _acquire_once(self, keys, batch_id, caller_id, ttl_seconds, now) -> list[dict]:
        expires = now + timedelta(seconds=ttl_seconds)
        marks = ", ".join(["%s"] * len(keys))
        with self._conn() as conn, conn.cursor() as cur:
            for k in keys:
                cur.execute(
                    "INSERT INTO ads_api_entity_locks (entity_key, batch_id, caller_id, locked_at, expires_at)"
                    " VALUES (%s,%s,%s,%s,%s) ON DUPLICATE KEY UPDATE"
                    " batch_id = IF(expires_at <= %s, VALUES(batch_id), batch_id),"
                    " caller_id = IF(expires_at <= %s, VALUES(caller_id), caller_id),"
                    " locked_at = IF(expires_at <= %s, VALUES(locked_at), locked_at),"
                    " expires_at = IF(expires_at <= %s, VALUES(expires_at), expires_at)",
                    (k, batch_id, caller_id, now, expires, now, now, now, now),
                )
            cur.execute(
                f"SELECT entity_key, batch_id, caller_id, expires_at FROM ads_api_entity_locks WHERE entity_key IN ({marks})",
                tuple(keys),
            )
            held = [r for r in cur.fetchall() if r["batch_id"] != batch_id]
            if held:
                cur.execute(
                    f"DELETE FROM ads_api_entity_locks WHERE batch_id=%s AND entity_key IN ({marks})",
                    (batch_id, *keys),
                )
            return held

    def release_locks(self, batch_id: int) -> None:
        with self._conn() as conn, conn.cursor() as cur:
            cur.execute("DELETE FROM ads_api_entity_locks WHERE batch_id=%s", (batch_id,))

    def recent_changes(self, keys: list[str], since: datetime, exclude_caller_id: str) -> list[dict]:
        if not keys:
            return []
        marks = ", ".join(["%s"] * len(keys))
        sql = (
            f"SELECT i.entity_key, i.caller_id, i.changed_at AS at, i.batch_id, i.before_json, i.after_json,"
            f" b.purpose FROM ads_api_write_items i JOIN ads_api_write_batches b ON b.id=i.batch_id"
            f" WHERE i.entity_key IN ({marks}) AND i.result='OK' AND i.changed_at >= %s"
            f" AND i.caller_id <> %s ORDER BY i.changed_at"
        )
        fsql = (
            f"SELECT entity_key, event_time AS at, changed_field, old_value, new_value"
            f" FROM ads_api_reconcile_findings WHERE entity_key IN ({marks}) AND kind='NON_GATEWAY'"
            f" AND claimed_by IS NULL AND event_time >= %s"
        )
        with self._conn() as conn, conn.cursor() as cur:
            cur.execute(sql, (*keys, since, exclude_caller_id))
            gw = [dict(self._item_row(r), source="gateway", changed_field=None) for r in cur.fetchall()]
            cur.execute(fsql, (*keys, since))
            ng = [
                dict(r, source="non_gateway", caller_id=None, purpose=None, batch_id=None, before_json=None, after_json=None)
                for r in cur.fetchall()
            ]
        return gw + ng
