"""Local append-only backup of gateway writes (not the primary record)."""
from __future__ import annotations

import json
import socket
from pathlib import Path

from .timeutil import utcnow


def append_jsonl(directory: Path | None, record: dict) -> None:
    if directory is None:
        return
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{utcnow():%Y-%m-%d}.{socket.gethostname()}.jsonl"
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
