"""Shared campaign-name normalization helpers."""
from __future__ import annotations

import re
from collections.abc import Iterable

_ASIN_RE = re.compile(r"^B0[A-Z0-9]{8}$")


def _normalize_one_camp_name(name: str) -> str:
    value = str(name or "").strip()
    parts = value.split("_")
    part1 = parts[1] if len(parts) > 1 else ""
    part2 = parts[2] if len(parts) > 2 else ""

    if _ASIN_RE.match(part1):
        return "_".join(parts[:2]) if len(parts) >= 2 else "_".join(parts)

    if part1 in {"0", "1", "2", "3", "4"} and not (part1 == "0" and part2.startswith("合集")):
        return "_".join(parts[:3]) if len(parts) >= 3 else "_".join(parts)

    return value


def _normalize_camp_name(names):
    if hasattr(names, "apply") and hasattr(names, "astype"):
        return names.astype(str).apply(_normalize_one_camp_name)
    if isinstance(names, str):
        return _normalize_one_camp_name(names)
    if isinstance(names, Iterable):
        return [_normalize_one_camp_name(name) for name in names]
    return _normalize_one_camp_name(str(names or ""))
