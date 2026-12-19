"""One-way JSON boundary for an operator repair, run in the business interpreter.

Project writes, connection objects, order identifiers and raw diagnostics must stay
in the child. A batch preview commits to *each* step independently, so confirming
a partial preview cannot expand into a batch of writes.
"""
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timezone, timedelta
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import sys

if __package__:
    from .catalog import ADS, SELLING, CATALOG, validate
else:
    # -I does not add the script directory to sys.path. Append, don't prepend:
    # scheduler/calendar.py must never shadow the standard library.
    sys.path.append(str(Path(__file__).resolve().parents[1]))
    from repairs.catalog import ADS, SELLING, CATALOG, validate


def _require(ok):
    if not ok:
        raise ValueError("执行器返回内容无法核验")


def single(selection, day, content):
    return dict(selection, dates=[day] if day else [], contents=[content])


def _text(value, limit=320):
    _require(isinstance(value, str) and value.strip() and len(value) <= limit)
    _require(not re.search(
        r"[\x00-\x1f\x7f]|(?<![a-z])[a-z]:[\\/]|\\\\|(?:secret|refresh_token|access_token|password|signature)"
        r"\s*[:=]\s*[a-z0-9+/._-]{6,}|Bearer\s+\S{8,}|[?&]X-Amz-|\b\d{3}-\d{7}-\d{7}\b",
        value, re.I))
    return value


def _hash(value):
    raw = json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _pairs(selection):
    return [(d, c) for d in selection["dates"] or [""] for c in selection["contents"]]


def _inspect(backend, selection, root, now):
    batch = CATALOG[selection["key"]].project == ADS
    parts = [selection] if batch else [single(selection, *pair) for pair in _pairs(selection)]
    items, disclosure, bindings = [], [], {}
    for part in parts:
        result = backend.preview(part, root, now)
        scope = result["binding"]
        _require(type(scope) is dict and isinstance(result["items"], list))
        _require(isinstance(result["disclosure"], list) and len(result["disclosure"]) <= 48)
        for line in result["disclosure"]:
            if line not in disclosure:
                disclosure.append(_text(line, 640))
        _require(len(disclosure) <= 48)
        required = set(_pairs(part))
        for row in result["items"]:
            pair = (row["date"], row["content"])
            _require(pair in required and row["state"] in ("ready", "skip", "blocked"))
            required.remove(pair)
            item = dict(date=pair[0], content=pair[1], state=row["state"], note=_text(row["note"]))
            if row["state"] == "ready":
                bound = scope
                if batch:
                    matches = [b for b in scope["items"] if (b["date"], b["content"]) == pair]
                    _require(len(matches) == 1 and matches[0].get("fingerprint"))
                    bound = dict(items=matches)
                _require(bound and result["disclosure"])
                bindings[pair] = bound
                item["digest"] = _hash([single(selection, *pair), bound, item["note"]])
            items.append(item)
        _require(not required)
    items.sort(key=lambda row: (row["date"], row["content"]))
    return dict(items=items, disclosure=disclosure), bindings


def outcome(reply):
    _require(type(reply) is dict and reply["state"] in ("succeeded", "failed", "needs_review", "skipped"))
    return dict(state=reply["state"], note=_text(reply["note"]))


def action(backend, verb, selection, root, now, *, expected=None):
    selection = validate(selection, now)
    if verb == "preview":
        return _inspect(backend, selection, root, now)[0]
    _require(verb == "execute" and len(_pairs(selection)) == 1
             and type(expected) is str and re.fullmatch("[0-9a-f]{64}", expected))
    scanned, bindings = _inspect(backend, selection, root, now)
    item, = scanned["items"]
    if item["state"] == "skip":
        return dict(state="skipped", note=item["note"])
    if item["state"] != "ready" or not hmac.compare_digest(expected, item["digest"]):
        return dict(state="needs_review", note="数据或可补范围已变化，未按旧预览执行。请重新核对。")
    return outcome(backend.execute(selection, root, now, bindings[(item["date"], item["content"])]))


def _main():
    raw = sys.stdin.buffer.read(8193)
    _require(len(raw) <= 8192)
    request = json.loads(raw)
    now = datetime.now(timezone(timedelta(hours=8)))
    selection = validate(request["selection"], now)
    verb = request["verb"]
    if verb == "execute":
        _require(request["confirmation"] == "Confirm" and len(sys.argv) == 3 and sys.argv[1] == "--run-id"
                 and re.fullmatch("[a-f0-9]{32}", sys.argv[2]))
    else:
        _require(verb == "preview" and len(sys.argv) == 1)
    root = Path.cwd().resolve()
    project = CATALOG[selection["key"]].project
    sys.path.insert(0, str(root))
    if project == ADS:
        from repairs import ads as provider
    elif project == SELLING:
        from repairs import selling as provider
    else:
        from repairs import extras as provider
    return action(provider, verb, selection, root, now, expected=request.get("expected"))


if __name__ == "__main__":
    with open(os.devnull, "w", encoding="utf-8") as sink, redirect_stdout(sink), redirect_stderr(sink):
        try:
            response = _main()
            encoded = json.dumps(response, ensure_ascii=False, allow_nan=False).encode("utf-8")
        except Exception:
            raise SystemExit(2) from None
    sys.stdout.buffer.write(encoded)
