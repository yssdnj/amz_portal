"""Display-only business progress. Never used to infer wrapper exit or dispatch eligibility."""
from datetime import datetime, timedelta
import json
import re
from zoneinfo import ZoneInfo

from .evidence import BJ, INVALID, PROFILES, ZONES, _attempt, _read, _require, night_prefix


class ActiveRuns(set):
    """Keep the existing set of active cycles, plus private details from the same scan."""

    def __init__(self):
        super().__init__()
        self.processes = {}
        self.available = True


def _latest(logs, spec, planned, now):
    # The filename stamp can precede the wrapper's recorded start by several seconds.
    # Don't borrow an earlier retry's file if a newer log is missing or malformed.
    prefix = night_prefix(spec.product, spec.country)
    due = spec.due(planned)
    stamps = set()
    for day in (planned, planned + timedelta(days=1)):
        for path in logs.glob(f"{prefix}_{day:%Y%m%d}_*"):
            match = re.fullmatch(rf"{prefix}_(\d{{8}}_\d{{6}})\.(?:log|summary\.json)", path.name)
            if match:
                stamp = datetime.strptime(match[1], "%Y%m%d_%H%M%S").replace(tzinfo=BJ)
                if due <= stamp < due + timedelta(days=1) and stamp <= now:
                    stamps.add(stamp)
                    _require(len(stamps) <= 12)
    stamp = max(stamps)
    _require(stamp.astimezone(ZoneInfo(ZONES[spec.country])).date() == planned)
    return logs / f"{prefix}_{stamp:%Y%m%d_%H%M%S}", stamp


def _unique_fields(pairs):
    obj = dict(pairs)
    _require(len(obj) == len(pairs))
    return obj


def _marker(path, spec, planned, stamp, wrapper, now):
    _require(path.is_file() and not path.is_symlink() and path.resolve() == path and path.stat().st_nlink == 1)
    with path.open("rb") as stream:
        data = stream.read(4097)
    _require(len(data) <= 4096)
    doc = json.loads(data.decode("utf-8-sig"), object_pairs_hook=_unique_fields)
    scope = dict(version=1, product=spec.product, country=spec.country, profile=PROFILES[spec.country],
                 anchor=planned.isoformat(), stamp=stamp.strftime("%Y%m%d_%H%M%S"))
    _require(doc.keys() == scope.keys() | {"pid", "startedAt", "updatedAt", "role", "state", "exitCode"})
    _require(type(doc["version"]) is int and all(doc[k] == v for k, v in scope.items()))
    _require(type(doc["pid"]) is int and 0 < doc["pid"] < 2**32 and doc["role"] in (None, "D-1", "D-8"))
    started, updated = (datetime.fromisoformat(doc[k]) for k in ("startedAt", "updatedAt"))
    _require(started.tzinfo == updated.tzinfo == BJ and stamp <= wrapper <= started <= updated <= now
             and started - stamp <= timedelta(minutes=5) and updated < spec.due(planned) + timedelta(days=1))
    return doc, started, updated


def _confirmed(path, spec, planned, code):
    # read_cycle already validated the pair and stages. Also check that the aggregate
    # and both command return codes agree with the terminal marker from this attempt.
    doc = json.loads(_read(path), object_pairs_hook=_unique_fields)
    _require((doc["product"], doc["countryCode"], doc["profileId"], doc["anchor"]) ==
             (spec.product, spec.country, PROFILES[spec.country], planned.isoformat()))
    ok = code == 0
    _require(doc["dryRun"] is False and doc["status"] == ("COMPLETED" if ok else "FAILED")
             and doc["complete"] is ok and doc["requestedComplete"] is ok and len(doc["runs"]) == 2)
    for delta, run in zip((1, 8), doc["runs"]):
        _require(run["role"] == f"D-{delta}" and run["date"] == (planned - timedelta(days=delta)).isoformat()
                 and type(run["exitCode"]) is int and run["exitCode"] in (0, 2))
        result = run["result"]
        if run["exitCode"] == 0:
            _require(result.get("requestedComplete", result.get("complete")) is True)
    _require(all(run["exitCode"] == 0 for run in doc["runs"]) == ok)


def read_progress(root, spec, planned, record, now, active, last):
    """Join a single verified outer attempt to its process or paired business summary."""
    key = (spec.key, planned)
    try:
        wrapper = record["attempts"][-1]
        start = datetime.fromisoformat(wrapper["started"])
        if last and last.replace(microsecond=0) > start:
            return None
        logs = root.resolve() / "logs"
        _require(logs.resolve() == logs)
        base, stamp = _latest(logs, spec, planned, now)
        _require(_attempt(base.with_suffix(".log"), stamp, spec.product, spec.country, planned, now) == wrapper)
    except INVALID:
        return None

    # A paired legacy summary only proves that the business file exists.
    paired = len(record["days"]) == 2
    fallback = (dict(state="已生成汇总", code=None, role=None, updated_at=None, stale=False)
                if paired and key not in active else None)
    try:
        doc, started, updated = _marker(base.with_suffix(".progress.json"), spec, planned, stamp, start, now)
        code = doc["exitCode"]
        stale = False
        if key in active:
            _require(doc["state"] == "running" and code is None)
            _require(any(stamp == attempt and pid == doc["pid"] and start <= created <= started
                         for attempt, pid, created in active.processes[key]))
            stale = now - updated > timedelta(seconds=180)
            state = "待核实" if stale else "运行中"
        else:
            _require(paired and active.available and type(code) is int and code in (0, 2)
                     and doc["state"] == ("completed" if code == 0 else "failed") and doc["role"] == "D-8")
            if wrapper["finished"] and wrapper["code"] in (0, 2):
                # The wrapper logs whole seconds after the child returns. An interrupted
                # wrapper may have no end marker at all while its child continues.
                _require(updated < datetime.fromisoformat(wrapper["finished"]) + timedelta(seconds=1))
            _confirmed(base.with_suffix(".summary.json"), spec, planned, code)
            state = "已结束" if code == 0 else "失败"
        return dict(state=state, code=code, role=doc["role"], updated_at=updated.isoformat(), stale=stale)
    except INVALID:
        return fallback
