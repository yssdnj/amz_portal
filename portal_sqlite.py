"""SQLite sessions for request-scoped portal stores."""
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
from typing import Iterator


@contextmanager
def sqlite_session(path: Path, *, timeout: float = 10.0) -> Iterator[sqlite3.Connection]:
    # Connection.__exit__ commits or rolls back but does not close the handle.
    # Finalize statements on the thread that opened them, before releasing the store lock.
    with closing(sqlite3.connect(path, timeout=timeout)) as conn:
        conn.row_factory = sqlite3.Row
        with conn:
            yield conn
