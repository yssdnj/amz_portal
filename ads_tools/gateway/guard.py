"""Guarded write flow for Amazon Ads API mutations."""
from __future__ import annotations

import copy
import hashlib
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Protocol

from .caller import CallerContext
from .endpoints import (
    CallKind,
    EntitySpec,
    body_items,
    classify,
    entity_key,
    parse_item_results,
    with_items,
    write_spec,
)
from .errors import (
    BatchOutcomeUnknown,
    EntityLocked,
    GatewayError,
    GatewayUnavailable,
    IdempotencyConflict,
    IrreversibleNeedsAck,
    RecentChangesNeedAck,
)
from .jsonl import append_jsonl
from .timeutil import utcnow

_REVERSIBLE_CREATES = {"negativeKeyword", "campaignNegativeKeyword", "negativeTarget", "campaignNegativeTarget"}


def read_current(transport, spec: EntitySpec, ids: list[str]) -> dict[str, dict]:
    if not ids:
        return {}
    if spec.list_method == "GET":
        out = {}
        for i in ids:
            r = transport.raw_request("GET", spec.list_path.format(id=i), None, accept=spec.list_accept)
            if r:
                out[str(i)] = r
        return out
    resp = transport.raw_request(
        "POST",
        spec.list_path,
        {spec.list_id_filter: {"include": list(ids)}, "maxResults": max(len(ids), 10)},
        content_type=spec.list_content_type,
        accept=spec.list_accept,
    ) or {}
    objs = resp.get(spec.list_key) if isinstance(resp, dict) else None
    return {str(o.get(spec.id_field)): o for o in (objs if isinstance(objs, list) else []) if isinstance(o, dict)}


class Transport(Protocol):
    def raw_request(
        self,
        method: str,
        path: str,
        body=None,
        *,
        content_type: str | None = None,
        accept: str | None = None,
        params: dict | None = None,
    ) -> Any: ...


@dataclass
class WriteResult:
    batch_ids: list[int]
    status: str
    responses: list[Any]
    replayed: bool = False
    skipped_keys: list[str] = field(default_factory=list)


def _canon(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, default=str)


class Guard:
    def __init__(
        self,
        transport: Transport,
        store,
        caller: CallerContext,
        *,
        jsonl_dir: Path | None,
        lock_ttl_seconds: int = 600,
        recent_days: int = 7,
        clock: Callable[[], datetime] = utcnow,
        skip_conflicts: bool = False,
        profile_id: str | None = None,
        country_code: str | None = None,
    ):
        self.transport = transport
        self.store = store
        self.caller = caller
        self.jsonl_dir = jsonl_dir
        self.lock_ttl_seconds = lock_ttl_seconds
        self.recent_days = recent_days
        self.clock = clock
        self.skip_conflicts = skip_conflicts
        self.profile_id = profile_id
        self.country_code = country_code

    @staticmethod
    def body_hash(body: Any) -> str:
        return hashlib.sha256(_canon(body).encode("utf-8")).hexdigest()

    def write(
        self,
        method: str,
        path: str,
        body: Any,
        *,
        content_type: str | None = None,
        accept: str | None = None,
        idempotency_key: str | None = None,
        rollback_of_batch_id: int | None = None,
        split_parent_key: str | None = None,
    ) -> WriteResult:
        self.caller.validate()
        method = method.upper()
        key = idempotency_key or uuid.uuid4().hex
        kind = classify(method, path)
        spec = write_spec(method, path) if kind is CallKind.WRITE else None
        if spec is None:
            return self._one(method, path, body, None, kind, key, None, content_type, accept, rollback_of_batch_id)
        items = body_items(spec, body)
        chunks = [items[i : i + spec.max_batch] for i in range(0, len(items), spec.max_batch)] or [[]]
        if len(chunks) == 1:
            return self._one(method, path, body, spec, kind, key, None, content_type, accept, rollback_of_batch_id)
        parent = split_parent_key or key
        results = [
            self._one(method, path, with_items(spec, body, chunk), spec, kind, f"{key}#{n}", parent, content_type, accept, rollback_of_batch_id)
            for n, chunk in enumerate(chunks, start=1)
        ]
        statuses = {r.status for r in results}
        status = statuses.pop() if len(statuses) == 1 else ("FAILED" if statuses <= {"FAILED", "REJECTED"} else "PARTIAL")
        return WriteResult(
            [b for r in results for b in r.batch_ids],
            status,
            [x for r in results for x in r.responses],
            all(r.replayed for r in results),
            [k for r in results for k in r.skipped_keys],
        )

    def _one(self, method, path, body, spec: EntitySpec | None, kind: CallKind, key: str, parent_key: str | None, content_type, accept, rollback_of_batch_id) -> WriteResult:
        body_hash = self.body_hash(body)
        existing = self.store.get_batch_by_key(key)
        if existing is not None:
            if existing["body_hash"] != body_hash:
                raise IdempotencyConflict(f"幂等键 {key} 已被用于不同的请求体")
            if existing["status"] in ("PENDING", "UNKNOWN"):
                raise BatchOutcomeUnknown(existing["id"], key)
            return WriteResult([existing["id"]], existing["status"], [existing.get("response_body")], replayed=True)

        items = body_items(spec, body) if spec else []
        keyed = [(self._item_key(spec, it), it) for it in items]
        self._check_irreversible(method, spec, keyed)

        now = self.clock()
        batch_id = self.store.create_batch(
            dict(
                idempotency_key=key,
                parent_key=parent_key,
                body_hash=body_hash,
                call_kind=kind.value,
                **self.caller.as_log_fields(),
                profile_id=self.profile_id,
                country_code=self.country_code,
                ad_product=spec.ad_product if spec else None,
                method=method,
                path=path,
                request_body=body,
                rollback_of_batch_id=rollback_of_batch_id,
                started_at=now,
            )
        )
        append_jsonl(
            self.jsonl_dir,
            dict(phase="intent", at=now, idempotency_key=key, batch_id=batch_id, caller=self.caller.as_log_fields(), method=method, path=path, body=body),
        )
        try:
            try:
                skipped: list[str] = []
                if spec is not None and keyed:
                    skipped = self._lock_and_check(spec, keyed, batch_id, key, now)
                    if skipped:
                        keyed = [(k, it) for k, it in keyed if k not in skipped]
                        if not keyed:
                            self._log_skipped(spec, batch_id, items, skipped, now)
                            self.store.finish_batch(batch_id, status="REJECTED", http_status=None, response=None, elapsed_ms=0, reject_reason=f"all objects skipped: {skipped}")
                            return WriteResult([batch_id], "REJECTED", [None], skipped_keys=skipped)
                        body = with_items(spec, body, [it for _, it in keyed])
                before = self._read_current(spec, keyed) if spec and spec.operation != "CREATE" else {}
            except (EntityLocked, RecentChangesNeedAck):
                raise
            except Exception as exc:
                self._best_effort(self._reject, batch_id, key, f"aborted before Amazon call: {exc}")
                raise
            return self._call_and_log(method, path, body, spec, key, batch_id, keyed, before, skipped, items, content_type, accept, now)
        finally:
            if spec is not None and keyed:
                self._best_effort(self.store.release_locks, batch_id)

    def _item_key(self, spec: EntitySpec, item: dict) -> str:
        if spec.operation == "CREATE" or item.get(spec.id_field) is None:
            digest = hashlib.sha1(_canon(item).encode("utf-8")).hexdigest()[:16]
            return entity_key(spec, f"new:{digest}")
        return entity_key(spec, item[spec.id_field])

    def _check_irreversible(self, method: str, spec: EntitySpec | None, keyed) -> None:
        if self.caller.caller_type not in ("session", "script") or self.caller.ack_irreversible:
            return
        if spec is None:
            if method == "DELETE":
                raise IrreversibleNeedsAck([f"unknown:{method}"])
            return
        hits = [k for k, it in keyed if spec.operation == "DELETE" or str(it.get("state", "")).upper() == "ARCHIVED"]
        if hits:
            raise IrreversibleNeedsAck(hits)

    @staticmethod
    def _best_effort(fn, *args) -> None:
        try:
            fn(*args)
        except GatewayError:
            pass

    def _reject(self, batch_id: int, key: str, reason: str) -> None:
        self.store.finish_batch(batch_id, status="REJECTED", http_status=None, response=None, elapsed_ms=0, reject_reason=reason)
        self.store.rekey_batch(batch_id, f"{key}~rejected~{batch_id}")

    def _lock_and_check(self, spec: EntitySpec, keyed, batch_id: int, key: str, now: datetime) -> list[str]:
        keys = [k for k, _ in keyed]
        skipped: list[str] = []
        try:
            held = self.store.acquire_locks(keys, batch_id, self.caller.caller_id, self.lock_ttl_seconds, now)
        except EntityLocked as exc:
            held = exc.holders
        if held:
            if not self.skip_conflicts:
                self._reject(batch_id, key, f"locked: {held}")
                raise EntityLocked(held)
            skipped = [h["entity_key"] for h in held]
            rest = [k for k in keys if k not in skipped]
            if rest and self.store.acquire_locks(rest, batch_id, self.caller.caller_id, self.lock_ttl_seconds, now):
                self.store.release_locks(batch_id)
                self._reject(batch_id, key, "locks changed while retrying")
                raise EntityLocked(held)
        if spec.operation == "CREATE" or self.caller.ack_recent_changes:
            return skipped
        check = [k for k in keys if k not in skipped]
        recent = self.store.recent_changes(check, now - timedelta(days=self.recent_days), self.caller.caller_id)
        if recent:
            if not self.skip_conflicts:
                self.store.release_locks(batch_id)
                self._reject(batch_id, key, f"recent changes by other callers: {recent}")
                raise RecentChangesNeedAck(recent)
            skipped += sorted({r["entity_key"] for r in recent} - set(skipped))
        return skipped

    def _read_current(self, spec: EntitySpec, keyed) -> dict[str, dict]:
        return copy.deepcopy(read_current(self.transport, spec, [str(it[spec.id_field]) for _, it in keyed if it.get(spec.id_field) is not None]))

    def _call_and_log(self, method, path, body, spec, key, batch_id, keyed, before, skipped, all_items, content_type, accept, now) -> WriteResult:
        started = time.monotonic()
        try:
            response = self.transport.raw_request(method, path, body, content_type=content_type, accept=accept)
        except Exception as exc:
            elapsed = int((time.monotonic() - started) * 1000)
            http_status = getattr(getattr(exc, "response", None), "status_code", None)
            rejected = http_status is not None and 400 <= int(http_status) < 500
            append_jsonl(self.jsonl_dir, dict(phase="result", at=self.clock(), idempotency_key=key, batch_id=batch_id, error=str(exc), http_status=http_status, outcome="FAILED" if rejected else "UNKNOWN"))
            if not rejected:
                self._best_effort(lambda: self.store.finish_batch(batch_id, status="UNKNOWN", http_status=http_status, response={"error": str(exc)}, elapsed_ms=elapsed, reject_reason="no definite answer from Amazon; check live state"))
                raise BatchOutcomeUnknown(batch_id, key) from exc
            try:
                if spec is not None:
                    self.store.add_items(batch_id, [self._item_row(spec, k, it, before, None, "ERROR", str(exc), None) for k, it in keyed], caller_id=self.caller.caller_id, at=now)
                self.store.finish_batch(batch_id, status="FAILED", http_status=http_status, response={"error": str(exc)}, elapsed_ms=elapsed, reject_reason=None)
            except GatewayError:
                pass
            raise
        elapsed = int((time.monotonic() - started) * 1000)
        append_jsonl(self.jsonl_dir, dict(phase="result", at=self.clock(), idempotency_key=key, batch_id=batch_id, response=response))
        try:
            status = "SUCCEEDED"
            if spec is not None:
                results = parse_item_results(spec, body, response)
                ok_ids = [r.entity_id for r in results if r.ok and r.entity_id and spec.operation == "UPDATE"]
                try:
                    after_live = self._read_current(spec, [(None, {spec.id_field: i}) for i in ok_ids]) if ok_ids else {}
                except Exception:
                    after_live = {}
                rows = []
                for r in results:
                    k, it = keyed[r.index]
                    after = None
                    if r.ok and spec.operation == "UPDATE":
                        after = after_live.get(str(r.entity_id)) or {**before.get(str(r.entity_id), {}), **it}
                    elif r.ok and spec.operation == "CREATE":
                        after = {**it, spec.id_field: r.created_id}
                    rows.append(self._item_row(spec, k, it, before, after, "OK" if r.ok else "ERROR", r.error, r.created_id, entity_id=r.entity_id))
                rows += self._skipped_rows(spec, all_items, skipped)
                self.store.add_items(batch_id, rows, caller_id=self.caller.caller_id, at=now)
                oks = sum(1 for r in results if r.ok)
                status = "SUCCEEDED" if oks == len(results) and not skipped else ("FAILED" if oks == 0 else "PARTIAL")
            self.store.finish_batch(batch_id, status=status, http_status=None, response=response, elapsed_ms=elapsed)
        except GatewayUnavailable as exc:
            raise GatewayUnavailable(f"Amazon 请求已执行，但日志写入失败（幂等键 {key}，批次 {batch_id}），JSONL 已记录结果：{exc}") from exc
        except Exception as exc:
            self._best_effort(lambda: self.store.finish_batch(batch_id, status="UNKNOWN", http_status=None, response=response, elapsed_ms=elapsed, reject_reason=f"response could not be logged per object: {exc}"))
            raise BatchOutcomeUnknown(batch_id, key) from exc
        return WriteResult([batch_id], status, [response], skipped_keys=list(skipped))

    def _item_row(self, spec, k, it, before, after, result, error, created_id, entity_id=None) -> dict:
        eid = entity_id or (None if it.get(spec.id_field) is None else str(it.get(spec.id_field)))
        prev = before.get(str(eid)) if eid else None
        changed = sorted(f for f in it if f != spec.id_field and (prev or {}).get(f) != it[f]) if prev else None
        irreversible = spec.operation == "DELETE" or str(it.get("state", "")).upper() == "ARCHIVED" or (spec.operation == "CREATE" and spec.entity_type not in _REVERSIBLE_CREATES)
        return dict(
            entity_key=k if spec.operation != "CREATE" or not created_id else entity_key(spec, created_id),
            entity_type=spec.entity_type,
            entity_id=eid,
            campaign_id=it.get("campaignId") or (prev or {}).get("campaignId"),
            ad_group_id=it.get("adGroupId") or (prev or {}).get("adGroupId"),
            operation=spec.operation,
            before_json=prev,
            after_json=after,
            changed_fields=changed,
            result=result,
            error=error,
            created_id=created_id,
            irreversible=irreversible,
            rollback_of_item_id=None,
        )

    def _skipped_rows(self, spec, all_items, skipped) -> list[dict]:
        rows = []
        for it in all_items:
            k = self._item_key(spec, it)
            if k in skipped:
                rows.append(self._item_row(spec, k, it, {}, None, "SKIPPED", "conflict: locked or recently changed", None))
        return rows

    def _log_skipped(self, spec, batch_id, all_items, skipped, now) -> None:
        self.store.add_items(batch_id, self._skipped_rows(spec, all_items, skipped), caller_id=self.caller.caller_id, at=now)
