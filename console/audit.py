"""Lightweight SQLite audit log for portal control operations."""
from __future__ import annotations

from contextlib import AbstractContextManager
from datetime import datetime
from pathlib import Path
import sqlite3
import threading
from typing import Any

from portal_sqlite import sqlite_session


class AuditLog:
    """Append-only operational audit store backed by SQLite."""

    def __init__(self, path: Path | str):
        self._path = Path(path)
        self._lock = threading.Lock()

    def _connect(self) -> AbstractContextManager[sqlite3.Connection]:
        return sqlite_session(self._path, timeout=5.0)

    def _ensure_schema(self, conn: sqlite3.Connection) -> None:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ts TEXT NOT NULL,
                username TEXT NOT NULL,
                target TEXT NOT NULL,
                action TEXT NOT NULL,
                result TEXT NOT NULL,
                detail TEXT NOT NULL
            )
            """
        )

    def record(
        self,
        username: str,
        target: str,
        action: str,
        result: str,
        detail: str = "",
    ) -> None:
        ts = datetime.now().astimezone().isoformat(timespec="seconds")
        with self._lock:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with self._connect() as conn:
                self._ensure_schema(conn)
                conn.execute(
                    "INSERT INTO audit (ts, username, target, action, result, detail) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (ts, username, target, action, result, detail),
                )
                conn.commit()

    def recent(self, limit: int = 20, *, username: str | None = None) -> list[dict[str, Any]]:
        if limit <= 0:
            return []
        with self._lock:
            if not self._path.is_file():
                return []
            with self._connect() as conn:
                self._ensure_schema(conn)
                if username is None:
                    rows = conn.execute(
                        "SELECT id, ts, username, target, action, result, detail "
                        "FROM audit ORDER BY id DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT id, ts, username, target, action, result, detail "
                        "FROM audit WHERE username = ? ORDER BY id DESC LIMIT ?",
                        (username, limit),
                    ).fetchall()
        return [dict(row) for row in rows]
