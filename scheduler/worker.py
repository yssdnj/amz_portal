"""Single, independent process. The login launcher only starts the shadow path."""

import argparse
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from .actions import Policy, fresh, pending
from .capture import capture
from .engine import Engine
from .native import Windows
from .overview import now_bj
from .store import Store, encode, stamp


@contextmanager
def singleton(root):
    root.mkdir(parents=True, exist_ok=True)
    path = root / "scheduler-worker.lock"
    if path.is_symlink() or root.resolve() != root.absolute():
        raise RuntimeError("Untrusted worker path")
    with path.open("a+b") as f:
        if os.fstat(f.fileno()).st_size == 0:
            f.write(b"0")
            f.flush()
        f.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
        else:
            yield True


def load_policy(root, *, managed):
    if not managed:
        return Policy()
    path = root / "scheduler-policy.json"
    try:
        if path.is_symlink() or path.stat().st_size > 4096:
            raise ValueError()
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
        if (
            not isinstance(obj, dict)
            or set(obj) != set(Policy.__dataclass_fields__)
            or not obj.get("target")
            or not isinstance(obj["pins"], dict)
            or not isinstance(obj["operations"], list)
        ):
            raise ValueError()
        return Policy(**obj)
    except (OSError, KeyError, TypeError, ValueError, RecursionError):
        raise ValueError("Missing or invalid local task approval") from None


def report(store, now=None):
    if not store.path.is_file():
        return {"mode": "offline"}
    with store.db() as tx:
        row = tx.execute("SELECT * FROM worker WHERE id=1").fetchone()
        if not fresh(row, now or now_bj()):
            return {"mode": "offline"}
        return dict(
            mode=row["mode"],
            heartbeat=row["heartbeat"],
            tasks={
                k: {x: item[x] for x in ("owner", "comparison", "matched_days", "last_decision")}
                for k, item in json.loads(row["payload"]).items()
            },
        )


def _status(engine, state):
    if state != "ok":
        try:
            with engine.store.db(write=True) as tx:
                tx.execute("UPDATE worker SET mode='offline',policy='{}' WHERE id=1")
        except (OSError, sqlite3.Error):
            # Contention can be why the tick failed. Still publish the local
            # error file and let the previous heartbeat expire on its own.
            pass
    path = engine.store.root / "scheduler-worker.json"
    temp = path.with_suffix(".tmp")
    if temp.is_symlink():
        raise RuntimeError("Invalid status path")
    temp.write_text(
        encode(
            dict(
                pid=os.getpid(),
                at=stamp(now_bj()),
                state=state,
                mode=engine.policy.mode,
                read_crash_retries=getattr(engine.adapter, "read_retries", 0),
            )
        ),
        encoding="utf-8",
    )
    os.replace(temp, path)


def _enabled(root):
    return (root / "scheduler.shadow.enabled").is_file()


def run(engine, *, once=False):
    recover = True
    managed = engine.policy.mode == "managed"
    while once or managed or _enabled(engine.store.root):
        start = time.monotonic()
        try:
            if managed and not once and load_policy(engine.store.root, managed=True) != engine.policy:
                raise ValueError("Restart required after policy change")
            if recover:
                engine.recover()
                recover = False
            engine.tick()
            _status(engine, "ok")
        except Exception:
            recover = True
            try:
                _status(engine, "error")
            except OSError:
                pass
            if once:
                raise
        if once:
            return
        while time.monotonic() - start < 60:
            if not managed and not _enabled(engine.store.root):
                return
            time.sleep(min(2, max(0, 60 - (time.monotonic() - start))))
            if managed:
                try:
                    with engine.store.db() as tx:
                        item = pending(tx)
                        if item and item["status"] == "queued":
                            break
                except Exception:
                    break


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--shadow", action="store_true")
    mode.add_argument("--managed", action="store_true")
    mode.add_argument("--status", action="store_true")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    store = Store()
    if args.status:
        print(encode(report(store)))
        return
    if args.managed and args.once:
        parser.error("Managed mode requires a persistent operator process")
    if args.shadow and not args.once and not _enabled(store.root):
        parser.error("Observation is not enabled on this installation")
    with singleton(store.root) as acquired:
        if not acquired:
            return
        policy = load_policy(store.root, managed=args.managed)
        root = Path(__file__).resolve().parents[2] / "amazon_ads_api"
        store.initialize()
        native = Windows(root, store.root, writable=args.managed)
        engine = Engine(store, native, partial(capture, native, root, store.root), policy=policy)
        try:
            run(engine, once=args.once)
            if args.once:
                print(encode(report(store)))
        finally:
            _status(engine, "stopped")


if __name__ == "__main__":
    main()
