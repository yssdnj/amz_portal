"""Lightweight SQLite metadata cache for Creative Assets (no media binaries stored)."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from threading import Lock
from typing import Any


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class CreativeAssetsMetaStore:
    """Per-profile SQLite metadata store for instant full-library search and filtering."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self._lock = Lock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS ca_assets (
                    country_code TEXT NOT NULL,
                    profile_id TEXT NOT NULL,
                    asset_id TEXT NOT NULL,
                    version TEXT NOT NULL DEFAULT '',
                    name TEXT NOT NULL DEFAULT '',
                    asset_type TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT '',
                    category TEXT NOT NULL DEFAULT 'OTHER',
                    is_auto_imported INTEGER NOT NULL DEFAULT 0,
                    size INTEGER NOT NULL DEFAULT 0,
                    creation_time INTEGER NOT NULL DEFAULT 0,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    asins_json TEXT NOT NULL DEFAULT '[]',
                    payload_json TEXT NOT NULL,
                    synced_at TEXT NOT NULL,
                    PRIMARY KEY (country_code, profile_id, asset_id)
                );
                CREATE INDEX IF NOT EXISTS idx_ca_assets_scope_cat
                    ON ca_assets (country_code, profile_id, category, creation_time DESC);
                CREATE TABLE IF NOT EXISTS ca_sync_state (
                    country_code TEXT NOT NULL,
                    profile_id TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'IDLE',
                    fetched_count INTEGER NOT NULL DEFAULT 0,
                    total_remote INTEGER,
                    started_at TEXT,
                    finished_at TEXT,
                    error TEXT,
                    PRIMARY KEY (country_code, profile_id)
                );
                """
            )

    def get_sync_state(self, country_code: str, profile_id: str) -> dict[str, Any]:
        cc, pid = country_code.upper(), str(profile_id)
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM ca_sync_state WHERE country_code=? AND profile_id=?",
                (cc, pid),
            ).fetchone()
            cnt_row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM ca_assets WHERE country_code=? AND profile_id=?",
                (cc, pid),
            ).fetchone()
        cached_count = int(cnt_row["cnt"]) if cnt_row else 0
        if not row:
            return {
                "status": "IDLE",
                "fetchedCount": 0,
                "totalRemote": None,
                "cachedCount": cached_count,
                "hasLocalCache": cached_count > 0,
                "startedAt": None,
                "finishedAt": None,
                "error": None,
            }
        return {
            "status": row["status"],
            "fetchedCount": int(row["fetched_count"] or 0),
            "totalRemote": row["total_remote"],
            "cachedCount": cached_count,
            "hasLocalCache": cached_count > 0,
            "startedAt": row["started_at"],
            "finishedAt": row["finished_at"],
            "error": row["error"],
        }

    def set_sync_state(
        self,
        country_code: str,
        profile_id: str,
        *,
        status: str,
        fetched_count: int | None = None,
        total_remote: int | None = None,
        started_at: str | None = None,
        finished_at: str | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        cc, pid = country_code.upper(), str(profile_id)
        with self._lock, self._connect() as conn:
            existing = conn.execute(
                "SELECT * FROM ca_sync_state WHERE country_code=? AND profile_id=?",
                (cc, pid),
            ).fetchone()
            f_cnt = fetched_count if fetched_count is not None else (int(existing["fetched_count"]) if existing else 0)
            t_rem = total_remote if total_remote is not None else (existing["total_remote"] if existing else None)
            s_at = started_at if started_at is not None else (existing["started_at"] if existing else None)
            fin_at = finished_at if finished_at is not None else (existing["finished_at"] if existing else None)
            conn.execute(
                """
                INSERT INTO ca_sync_state
                    (country_code, profile_id, status, fetched_count, total_remote, started_at, finished_at, error)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(country_code, profile_id) DO UPDATE SET
                    status=excluded.status,
                    fetched_count=excluded.fetched_count,
                    total_remote=excluded.total_remote,
                    started_at=excluded.started_at,
                    finished_at=excluded.finished_at,
                    error=excluded.error
                """,
                (cc, pid, status, f_cnt, t_rem, s_at, fin_at, error),
            )
        return self.get_sync_state(cc, pid)

    def replace_scope(self, country_code: str, profile_id: str, assets: list[dict[str, Any]]) -> int:
        cc, pid = country_code.upper(), str(profile_id)
        now = _utc_now_iso()
        records = [
            (
                cc,
                pid,
                str(a.get("assetId") or ""),
                str(a.get("version") or ""),
                str(a.get("name") or ""),
                str(a.get("assetType") or ""),
                str(a.get("status") or ""),
                str(a.get("category") or "OTHER"),
                1 if a.get("isAutoImported") else 0,
                int(a.get("size") or 0),
                int(a.get("creationTime") or 0),
                json.dumps(a.get("tags") or [], ensure_ascii=False),
                json.dumps(a.get("asins") or [], ensure_ascii=False),
                json.dumps(a, ensure_ascii=False),
                now,
            )
            for a in assets
            if a.get("assetId")
        ]
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM ca_assets WHERE country_code=? AND profile_id=?", (cc, pid))
            if records:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO ca_assets (
                        country_code, profile_id, asset_id, version, name, asset_type, status,
                        category, is_auto_imported, size, creation_time, tags_json, asins_json,
                        payload_json, synced_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    records,
                )
        return len(records)

    def upsert_assets(self, country_code: str, profile_id: str, assets: list[dict[str, Any]]) -> int:
        cc, pid = country_code.upper(), str(profile_id)
        now = _utc_now_iso()
        records = [
            (
                cc,
                pid,
                str(a.get("assetId") or ""),
                str(a.get("version") or ""),
                str(a.get("name") or ""),
                str(a.get("assetType") or ""),
                str(a.get("status") or ""),
                str(a.get("category") or "OTHER"),
                1 if a.get("isAutoImported") else 0,
                int(a.get("size") or 0),
                int(a.get("creationTime") or 0),
                json.dumps(a.get("tags") or [], ensure_ascii=False),
                json.dumps(a.get("asins") or [], ensure_ascii=False),
                json.dumps(a, ensure_ascii=False),
                now,
            )
            for a in assets
            if a.get("assetId")
        ]
        if not records:
            return 0
        with self._lock, self._connect() as conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO ca_assets (
                    country_code, profile_id, asset_id, version, name, asset_type, status,
                    category, is_auto_imported, size, creation_time, tags_json, asins_json,
                    payload_json, synced_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                records,
            )
        return len(records)

    def query_scope(
        self,
        country_code: str,
        profile_id: str,
        *,
        text: str = "",
        tag: str = "",
        asset_type: str = "",
    ) -> dict[str, Any]:
        """Return matching cached assets for the scope, plus user tag summary and sync state."""
        cc, pid = country_code.upper(), str(profile_id)
        sync_state = self.get_sync_state(cc, pid)
        with self._connect() as conn:
            db_rows = conn.execute(
                """
                SELECT payload_json FROM ca_assets
                WHERE country_code=? AND profile_id=?
                ORDER BY creation_time DESC, asset_id ASC
                """,
                (cc, pid),
            ).fetchall()

        all_assets = [json.loads(r["payload_json"]) for r in db_rows]
        canonical_tags = {
            "sl": "SL",
            "dl": "DL",
            "toy": "Toy",
            "toydh": "ToyDH",
            "dsl": "DSL",
            "mfl": "MFL",
            "shortl": "ShortL",
            "vhan1": "VHAN1",
            "vhan2": "VHAN2",
            "sc": "SC",
            "sc2": "SC2",
            "dhl": "DHL",
            "dhl2": "DHL2",
            "sfm": "SFM",
            "raincoat": "Raincoat",
            "wb": "WB",
            "bundle": "Bundle",
            "leather": "Leather",
            "flyer": "Flyer",
        }
        tag_counts: Counter[str] = Counter()
        display_name: dict[str, str] = {}
        for a in all_assets:
            seen_keys: set[str] = set()
            for t in a.get("tags") or []:
                raw = str(t or "").strip()
                if not raw:
                    continue
                key = raw.lower()
                if key in seen_keys:
                    continue
                seen_keys.add(key)
                tag_counts[key] += 1
                if key in canonical_tags:
                    display_name[key] = canonical_tags[key]
                elif key not in display_name:
                    display_name[key] = raw

        q_text = text.strip().lower()
        q_tag = tag.strip().lower()
        q_type = asset_type.strip().upper()

        matched: list[dict[str, Any]] = []
        for a in all_assets:
            if q_type and str(a.get("assetType") or "").upper() != q_type:
                continue
            if q_tag:
                asset_tags = [str(t).lower() for t in (a.get("tags") or [])]
                if q_tag not in asset_tags:
                    continue
            if q_text:
                haystack = " ".join(
                    [
                        str(a.get("name") or ""),
                        str(a.get("assetId") or ""),
                        " ".join(a.get("asins") or []),
                        " ".join(a.get("tags") or []),
                    ]
                ).lower()
                if q_text not in haystack:
                    continue
            matched.append(a)

        return {
            "source": "local_cache",
            "rows": matched,
            "total": len(all_assets),
            "matched": len(matched),
            "hasMore": False,
            "nextToken": None,
            "userTags": [{"tag": display_name[k], "count": c} for k, c in tag_counts.most_common(40)],
            "syncState": sync_state,
        }
