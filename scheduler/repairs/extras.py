"""Project-isolated missing-only providers. No business dependencies at import time."""
from dataclasses import dataclass
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path

from .catalog import validate


@dataclass(frozen=True)
class Scope:
    key: str
    country: str
    date: str
    content: str
    budget: int
    now: datetime
    root: Path


@dataclass(frozen=True)
class Check:
    state: str
    note: str
    digest: str = ""
    disclosure: tuple = ()


def fingerprint(*parts):
    encoded = json.dumps(parts, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return sha256(encoded.encode()).hexdigest()


def require(condition):
    if not condition:
        raise ValueError("无法核实项目或所选范围")


def _scopes(selection, root, now):
    require(isinstance(now, datetime) and now.utcoffset() is not None)
    require(validate(selection, now) == selection)
    key = selection["key"]
    require(key in ("weekly-us", "weekly-uk", "tiktok-market", "selection-weekly"))
    if key.startswith("weekly-"):
        require(all(2000 <= date.fromisoformat(day).isocalendar().year <= 2099 for day in selection["dates"]))
    return [Scope(key, selection["country"], day, content, selection["budget"], now, root)
            for day in selection["dates"] or [""] for content in selection["contents"]]


def _provider(scope):
    require(scope.root == scope.root.resolve(strict=True))
    if scope.key.startswith("weekly-"):
        from . import extras_weekly as provider
    elif scope.key == "tiktok-market":
        from . import extras_market as provider
    else:
        from . import extras_selection as provider
    return provider


def preview(selection: dict, root: Path, now: datetime) -> dict:
    items, limits, binding = [], [], []
    for scope in _scopes(selection, root, now):
        try:
            check = _provider(scope).inspect(scope)
        except Exception:
            check = Check("blocked", "无法只读核实项目、运行范围或数据源，请先检查项目配置。")
        items.append(dict(date=scope.date, content=scope.content, state=check.state, note=check.note))
        if check.state == "ready":
            binding.append(dict(date=scope.date, content=scope.content, digest=check.digest))
            limits.extend(line for line in check.disclosure if line not in limits)
    return dict(items=items, disclosure=limits, binding=dict(items=binding))


def execute(selection: dict, root: Path, now: datetime, binding: dict) -> dict:
    scopes = _scopes(selection, root, now)
    require(len(scopes) == 1)
    scope, = scopes
    try:
        entry, = binding["items"]
        digest = entry["digest"]
        require(entry["date"] == scope.date and entry["content"] == scope.content
                and isinstance(digest, str) and len(digest) == 64)
        provider = _provider(scope)
    except Exception:
        return dict(state="failed", note="未取得对应范围的有效预览，请重新核对。")
    try:
        return provider.run(scope, digest)
    except Exception:
        # Never return an exception string. Business drivers can include credentials and raw responses.
        return dict(state="needs_review", note="项目执行中断或结果未能核实。请先检查项目记录，勿直接重复执行。")
