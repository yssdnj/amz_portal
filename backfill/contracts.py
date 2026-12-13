"""Bounded, credential-free protocol v1 values shared by backfill adapters."""

from dataclasses import dataclass, fields
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import re
from uuid import UUID
from zoneinfo import ZoneInfo


_COUNTRY_TIMEZONES = {"US": "America/Los_Angeles", "UK": "Europe/London"}
_DAY_STATES = {"complete", "partial", "missing", "blocked", "unknown", "not_available"}
_RUN_STATES = {"queued", "running", "waiting", "succeeded", "partial", "failed", "needs_review", "cancelled"}
_OPERATIONS = {"ads": {"reports", "history"}, "promotion": {"promotions"}, "influencer": {"influencer"}}
_COUNT_KEYS = {"source", "saved", "durable", "matching", "records", "orders", "order_time", "tracking"}
_ENVELOPE_KEYS = {
    "protocol", "task_key", "checked_at_utc", "days", "steps", "disclosure",
    "scope_digest", "private_scope", "error_codes",
}
_MAX_REPLY_BYTES = 4 * 1024 * 1024


def _require(condition: bool) -> None:
    if not condition:
        raise ValueError("Invalid backfill contract")


@dataclass(frozen=True)
class TaskSpec:
    key: str
    project_id: str
    task_id: str
    kind: str
    product: str | None
    country: str
    profile_id: str | None
    timezone: str
    project_dir: Path | None = None
    python_executable: Path | None = None
    bridge_script: Path | None = None

    def __post_init__(self) -> None:
        _require(all(
            getattr(self, field.name) is None or type(getattr(self, field.name)) is str
            for field in fields(self)[:8]
        ))
        _require(self.kind in _OPERATIONS)
        paths = (self.project_dir, self.python_executable, self.bridge_script)
        _require(all(path is None or isinstance(path, Path) and path.is_absolute() for path in paths))

    @property
    def bridge_files_available(self) -> bool:
        """Check local files only; this is not protocol or execution readiness."""
        if self.project_dir is None or self.python_executable is None or self.bridge_script is None:
            return False
        try:
            return (
                self.python_executable.is_relative_to(self.project_dir)
                and self.bridge_script.is_relative_to(self.project_dir)
                and self.python_executable.is_file()
                and self.bridge_script.is_file()
            )
        except OSError:
            return False


def _date(value: object) -> date:
    _require(type(value) is str and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is not None)
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError("Invalid backfill date") from None


def selected_dates(start: str, end: str, *, country: str, now_utc: datetime) -> tuple[str, ...]:
    """Return an inclusive range ending no later than the account's yesterday."""
    _require(type(country) is str and country in _COUNTRY_TIMEZONES)
    _require(isinstance(now_utc, datetime) and now_utc.utcoffset() is not None)
    first, last = _date(start), _date(end)
    count = (last - first).days + 1
    _require(1 <= count <= 31)
    _require(last < now_utc.astimezone(ZoneInfo(_COUNTRY_TIMEZONES[country])).date())
    return tuple((first + timedelta(days=offset)).isoformat() for offset in range(count))


def _object(value: object, required: set[str], optional: set[str] = frozenset()) -> dict:
    _require(type(value) is dict)
    _require(all(type(key) is str for key in value))
    _require(required <= value.keys() <= required | optional)
    return value


def _array(value: object, limit: int) -> list:
    _require(type(value) is list and len(value) <= limit)
    return value


def _token(value: object) -> None:
    _require(type(value) is str and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value) is not None)


def _digest(value: object) -> None:
    _require(type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None)


def _count(value: object) -> None:
    _require(type(value) is int and 0 <= value < 2**63)


def _counts(value: object) -> None:
    obj = _object(value, set(), _COUNT_KEYS)
    for count in obj.values():
        if count is not None:
            _count(count)


def _codes(value: object) -> None:
    for code in _array(value, 32):
        _require(type(code) is str and re.fullmatch(r"[A-Z][A-Z0-9_]{0,63}", code) is not None)


def _state(value: object, allowed: set[str]) -> None:
    _require(type(value) is str and value in allowed)


def _dates(value: object, limit: int, allowed: set[str] | None = None) -> list[str]:
    dates = _array(value, limit)
    for day in dates:
        _date(day)
    _require(dates == sorted(set(dates)))
    if allowed is not None:
        _require(set(dates) <= allowed)
    return dates


def _summary(obj: dict, states: set[str]) -> None:
    if "state" in obj:
        _state(obj["state"], states)
    if "counts" in obj:
        _counts(obj["counts"])
    if "error_codes" in obj:
        _codes(obj["error_codes"])


def _days(value: object) -> set[str]:
    dates = []
    for day in _array(value, 31):
        obj = _object(day, {"date", "state"}, {"counts", "evidence", "error_codes"})
        _date(obj["date"])
        dates.append(obj["date"])
        _summary(obj, _DAY_STATES)
        keys = set()
        for evidence in _array(obj.get("evidence", []), 32):
            item = _object(evidence, {"key", "state"}, {"counts", "error_codes"})
            _token(item["key"])
            _require(item["key"] not in keys)
            keys.add(item["key"])
            _summary(item, _DAY_STATES)
    _dates(dates, 31)
    return set(dates)


def _steps(value: object, task: TaskSpec, dates: set[str]) -> None:
    seen = set()
    for step in _array(value, 62):
        obj = _object(step, {"operation", "dates"}, {"state", "counts", "error_codes"})
        _state(obj["operation"], _OPERATIONS[task.kind])
        selected = _dates(obj["dates"], 2, dates)
        _require(bool(selected) or task.kind == "influencer")
        identities = {(obj["operation"], day) for day in selected or [None]}
        _require(not seen & identities)
        seen.update(identities)
        _summary(obj, _RUN_STATES)


def _query(value: object, task: TaskSpec, dates: set[str]) -> None:
    obj = _object(value, set(), {
        "country", "profile_id", "start_date", "end_date", "report_id",
        "report_type", "marketplace_ids", "page_size",
    })
    for key, item in obj.items():
        if key in {"country", "profile_id"}:
            _require(item == getattr(task, key))
        elif key in {"start_date", "end_date"}:
            _date(item)
            _require(item in dates)
        elif key == "page_size":
            _count(item)
        elif key == "marketplace_ids":
            for marketplace in _array(item, 16):
                _token(marketplace)
        else:
            _token(item)


def _promotion_request_body(value: object, task: TaskSpec, disclosure: dict) -> None:
    _require(task.kind == "promotion" and task.country == "US")
    _require(disclosure["method"] == "POST" and disclosure["path"] == "/reports/2021-06-30/reports")
    _require(disclosure["region"] == "NA" and disclosure["marketplace"] == "ATVPDKIKX0DER")
    obj = _object(value, {"reportType", "marketplaceIds", "reportOptions"})
    option_keys = {
        "GET_COUPON_PERFORMANCE_REPORT": ("couponStartDateFrom", "couponStartDateTo"),
        "GET_PROMOTION_PERFORMANCE_REPORT": ("promotionStartDateFrom", "promotionStartDateTo"),
    }
    _require(type(obj["reportType"]) is str and obj["reportType"] in option_keys)
    _require(_array(obj["marketplaceIds"], 1) == ["ATVPDKIKX0DER"])
    keys = option_keys[obj["reportType"]]
    options = _object(obj["reportOptions"], set(keys))
    # Selection bounds describe the report population, not observation dates.
    bounds = []
    for key in keys:
        bound = options[key]
        _require(type(bound) is str and re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)", bound,
        ) is not None)
        try:
            bounds.append(datetime.fromisoformat(bound))
        except ValueError:
            raise ValueError("Invalid backfill UTC selection bound") from None
    _require(bounds[0] <= bounds[1])


def _disclosure(value: object, task: TaskSpec, dates: set[str]) -> None:
    required = {
        "method", "path", "query", "region", "marketplace", "environment",
        "purpose", "dates", "sensitive_fields", "storage",
    }
    for disclosure in _array(value, 64):
        obj = _object(disclosure, required, {"counts", "request_body"})
        _state(obj["method"], {"GET", "POST"})
        path = obj["path"]
        _require(type(path) is str and len(path) <= 512)
        _require(re.fullmatch(r"/[A-Za-z0-9_./{}-]+", path) is not None)
        _require(not any(part in {".", "..", ""} for part in path[1:].split("/")))
        _query(obj["query"], task, dates)
        _state(obj["region"], {"NA", "EU", "FE"})
        if obj["marketplace"] is not None:
            _token(obj["marketplace"])
        _state(obj["environment"], {"production", "sandbox"})
        _token(obj["purpose"])
        _dates(obj["dates"], 31, dates)
        for key in ("sensitive_fields", "storage"):
            for item in _array(obj[key], 32):
                _token(item)
        if "counts" in obj:
            _counts(obj["counts"])
        if "request_body" in obj:
            _promotion_request_body(obj["request_body"], task, obj)


def _uuid(value: object) -> None:
    _require(type(value) is str and len(value) == 36)
    try:
        _require(str(UUID(value)) == value)
    except (ValueError, AttributeError):
        raise ValueError("Invalid backfill record identity") from None


def _private_scope(value: object, task: TaskSpec, dates: set[str]) -> None:
    obj = _object(value, set(), {"identities", "records", "record_ids", "creation_permissions"})
    record_ids = _array(obj.get("record_ids", []), 10000)
    for record_id in record_ids:
        _uuid(record_id)
    _require(len(set(record_ids)) == len(record_ids))
    seen = set()
    for record in _array(obj.get("records", []), 10000):
        item = _object(record, {"record_id", "version", "identity_digest"})
        _uuid(item["record_id"])
        _require(item["record_id"] not in seen)
        seen.add(item["record_id"])
        _count(item["version"])
        _digest(item["identity_digest"])
    if "record_ids" in obj and "records" in obj:
        _require(set(record_ids) == seen)
    for identity in _array(obj.get("identities", []), 256):
        item = _object(identity, {"product", "country", "profile_id"}, {
            "date", "report_key", "spec_version", "request_hash", "report_id",
        })
        for key in ("product", "country", "profile_id"):
            _require(item[key] == getattr(task, key))
        if "date" in item:
            _date(item["date"])
            _require(item["date"] in dates)
        for key in ("report_key", "report_id"):
            if key in item:
                _token(item[key])
        if "spec_version" in item:
            _count(item["spec_version"])
        if "request_hash" in item:
            _digest(item["request_hash"])
    permissions = _array(obj.get("creation_permissions", []), 256)
    for permission in permissions:
        _digest(permission)
    _require(len(set(permissions)) == len(permissions))


def validate_bridge_reply(payload: object, *, task: TaskSpec) -> dict:
    """Validate protocol v1 without interpreting business evidence as success.

    Return a detached JSON dictionary. The caller must remove private_scope
    before exposing this result over HTTP or putting it in public logs.
    """
    _require(isinstance(task, TaskSpec))
    obj = _object(payload, _ENVELOPE_KEYS)
    try:
        encoded = json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, RecursionError, UnicodeError):
        raise ValueError("Invalid backfill JSON") from None
    _require(len(encoded) <= _MAX_REPLY_BYTES)
    _require(type(obj["protocol"]) is int and obj["protocol"] == 1)
    _require(type(obj["task_key"]) is str and obj["task_key"] == task.key)
    checked = obj["checked_at_utc"]
    _require(type(checked) is str and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)", checked,
    ) is not None)
    try:
        datetime.fromisoformat(checked)
    except ValueError:
        raise ValueError("Invalid backfill UTC timestamp") from None
    _digest(obj["scope_digest"])
    dates = _days(obj["days"])
    _steps(obj["steps"], task, dates)
    _disclosure(obj["disclosure"], task, dates)
    _private_scope(obj["private_scope"], task, dates)
    _codes(obj["error_codes"])
    return json.loads(encoded)
