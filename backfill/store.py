"""Portal-only durable plans and atomic run orchestration; no business I/O.

Callers authorize the primary account before confirm/cancel. Worker methods
are server-only; only create_plan, confirm, get_run, active_run and cancel
return public projections.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re
import sqlite3
from uuid import uuid4

from .catalog import task_for
from .contracts import validate_bridge_reply


DEFAULT_STORE_PATH = (
    Path(__file__).resolve().parents[1] / ".portal-runtime" / "backfill" / "jobs.sqlite3"
)
_ACTIVE = ("queued", "running", "waiting", "needs_review")
_TERMINAL = {"succeeded", "partial", "failed", "cancelled"}
_STATUSES = set(_ACTIVE) | _TERMINAL
_PREVIEW_PUBLIC = (
    "protocol", "task_key", "checked_at_utc", "scope_digest", "days", "steps",
    "disclosure", "error_codes",
)
_PROGRESS = (
    "current_step", "completed_dates", "counts", "error_codes", "cancel_requested", "recovery_required",
)
_PROCESS = ("worker_pid", "worker_created_at_utc", "child_pid", "child_created_at_utc")
_COUNT_KEYS = {"source", "saved", "durable", "matching", "records", "orders", "order_time", "tracking"}
_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,63}")
_UTC = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|\+00:00)"
)


class StoreError(ValueError):
    """A fixed code for route mapping, never a database/input diagnostic."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _require(condition: bool, code: str) -> None:
    if not condition:
        raise StoreError(code)


def _encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"))


def _stamp(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _counts(value: object) -> bool:
    return (
        type(value) is dict and value.keys() <= _COUNT_KEYS
        and all(item is None or type(item) is int and 0 <= item < 2**63 for item in value.values())
    )


def _code(value: object) -> bool:
    return type(value) is str and _CODE.fullmatch(value) is not None


def _timestamp(value: object) -> bool:
    if type(value) is not str or _UTC.fullmatch(value) is None:
        return False
    try:
        datetime.fromisoformat(value)
        return True
    except ValueError:
        return False


class PlanStore:
    def __init__(self, path: Path, *, clock: Callable[[], datetime]):
        self.path = Path(path)
        self.clock = clock
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            raise StoreError("STORE_UNAVAILABLE") from None
        with self._connection(write=True) as connection:
            connection.execute("""
                CREATE TABLE IF NOT EXISTS plans (
                    plan_id TEXT PRIMARY KEY, owner TEXT NOT NULL,
                    task_key TEXT NOT NULL, preview_json TEXT NOT NULL,
                    created_at_utc TEXT NOT NULL, expires_at_utc TEXT NOT NULL
                )
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    plan_id TEXT NOT NULL UNIQUE REFERENCES plans(plan_id),
                    status TEXT NOT NULL, state_json TEXT NOT NULL,
                    launch_reserved INTEGER NOT NULL DEFAULT 0,
                    created_at_utc TEXT NOT NULL, updated_at_utc TEXT NOT NULL
                )
            """)
            connection.execute("""
                CREATE UNIQUE INDEX IF NOT EXISTS one_active_run ON runs ((1))
                WHERE status IN ('queued', 'running', 'waiting', 'needs_review')
            """)
            connection.execute("""
                CREATE TABLE IF NOT EXISTS events (
                    event_id INTEGER PRIMARY KEY,
                    run_id TEXT NOT NULL REFERENCES runs(run_id),
                    code TEXT NOT NULL, counts_json TEXT NOT NULL,
                    created_at_utc TEXT NOT NULL
                )
            """)
            connection.execute("CREATE INDEX IF NOT EXISTS run_events ON events (run_id, event_id)")

    @contextmanager
    def _connection(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        connection = None
        try:
            connection = sqlite3.connect(self.path, timeout=5, isolation_level=None)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield connection
            connection.commit()
        except (sqlite3.Error, OSError, json.JSONDecodeError):
            raise StoreError("STORE_UNAVAILABLE") from None
        finally:
            if connection is not None:
                connection.close()

    def _now(self) -> datetime:
        now = self.clock()
        _require(isinstance(now, datetime) and now.utcoffset() is not None, "STORE_UNAVAILABLE")
        return now.astimezone(timezone.utc)

    @staticmethod
    def _owner(owner: str) -> None:
        _require(type(owner) is str and 0 < len(owner) <= 128 and owner == owner.strip(), "INVALID_OWNER")

    @staticmethod
    def _load_run(connection: sqlite3.Connection, run_id: str) -> sqlite3.Row:
        _require(type(run_id) is str, "RUN_NOT_FOUND")
        row = connection.execute("""
            SELECT r.*, p.owner, p.task_key, p.preview_json, p.expires_at_utc
            FROM runs r JOIN plans p ON p.plan_id = r.plan_id WHERE r.run_id = ?
        """, (run_id,)).fetchone()
        _require(row is not None, "RUN_NOT_FOUND")
        return row

    @staticmethod
    def _active_id(connection: sqlite3.Connection) -> str | None:
        row = connection.execute(
            "SELECT run_id FROM runs WHERE status IN (?, ?, ?, ?)", _ACTIVE
        ).fetchone()
        return None if row is None else row["run_id"]

    @staticmethod
    def _public_run(connection: sqlite3.Connection, row: sqlite3.Row) -> dict:
        preview, state = json.loads(row["preview_json"]), json.loads(row["state_json"])
        result = {key: preview[key] for key in _PREVIEW_PUBLIC}
        result.update({key: state[key] for key in _PROGRESS})
        result.update({
            "run_id": row["run_id"], "plan_id": row["plan_id"], "status": row["status"],
            "created_at_utc": row["created_at_utc"], "updated_at_utc": row["updated_at_utc"],
            "expires_at_utc": row["expires_at_utc"],
        })
        events = connection.execute("""
            SELECT code, counts_json, created_at_utc FROM events
            WHERE run_id = ? ORDER BY event_id DESC LIMIT 100
        """, (row["run_id"],)).fetchall()
        result["events"] = [
            {"code": event["code"], "counts": json.loads(event["counts_json"]),
             "created_at_utc": event["created_at_utc"]}
            for event in reversed(events)
        ]
        return result

    def create_plan(self, owner: str, task_key: str, preview: dict) -> dict:
        self._owner(owner)
        try:
            task = task_for(task_key, Path(__file__).resolve().parents[2], {})
        except ValueError:
            raise StoreError("UNKNOWN_TASK") from None
        try:
            saved = validate_bridge_reply(preview, task=task)
        except ValueError:
            raise StoreError("INVALID_PREVIEW") from None
        now = self._now()
        checked = datetime.fromisoformat(saved["checked_at_utc"])
        _require(checked <= now, "INVALID_PREVIEW")
        expires = checked + timedelta(seconds=900)
        _require(now < expires, "PLAN_EXPIRED")
        plan_id, created_at, expires_at = str(uuid4()), _stamp(now), _stamp(expires)
        with self._connection(write=True) as connection:
            connection.execute("""
                INSERT INTO plans (plan_id, owner, task_key, preview_json, created_at_utc, expires_at_utc)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (plan_id, owner, task_key, _encode(saved), created_at, expires_at))
        result = {key: saved[key] for key in _PREVIEW_PUBLIC}
        result.update({"plan_id": plan_id, "created_at_utc": created_at, "expires_at_utc": expires_at})
        return result

    def confirm(
        self, plan_id: str, *, owner: str, text: str,
        validate_new: Callable[[dict, datetime], None] | None = None,
    ) -> dict:
        """Before first insert, an optional local validator may raise to reject.

        It receives a detached public preview and the UTC transaction time.
        It must not perform I/O or reenter the store. Replay never invokes it.
        """
        self._owner(owner)
        _require(type(text) is str and text == "Confirm", "INVALID_CONFIRMATION")
        _require(type(plan_id) is str, "PLAN_NOT_FOUND")
        with self._connection(write=True) as connection:
            plan = connection.execute("SELECT * FROM plans WHERE plan_id = ?", (plan_id,)).fetchone()
            _require(plan is not None, "PLAN_NOT_FOUND")
            _require(plan["owner"] == owner, "PLAN_OWNER_MISMATCH")
            existing = connection.execute("SELECT run_id FROM runs WHERE plan_id = ?", (plan_id,)).fetchone()
            # A valid replay returns the original run even after expiry or while busy.
            if existing is not None:
                return self._public_run(connection, self._load_run(connection, existing["run_id"]))
            now = self._now()
            _require(now < datetime.fromisoformat(plan["expires_at_utc"]), "PLAN_EXPIRED")
            _require(self._active_id(connection) is None, "BACKFILL_BUSY")
            # The scheduler UI shares this SQLite transaction and the same single worker slot.
            if connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scheduler_repairs'"
            ).fetchone():
                _require(not connection.execute(
                    "SELECT 1 FROM scheduler_repairs WHERE status IN ('queued','running','waiting')"
                ).fetchone(), "BACKFILL_BUSY")
            preview = json.loads(plan["preview_json"])
            if validate_new is not None:
                validate_new(deepcopy({key: preview[key] for key in _PREVIEW_PUBLIC}), now)
            state = {
                "current_step": None, "completed_dates": [], "counts": {},
                "error_codes": preview["error_codes"],
                "cancel_requested": False, "recovery_required": False,
                "report_bindings": [],
                **{key: None for key in _PROCESS},
            }
            run_id, stamp = str(uuid4()), _stamp(now)
            connection.execute("""
                INSERT INTO runs (run_id, plan_id, status, state_json, created_at_utc, updated_at_utc)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (run_id, plan_id, "queued" if preview["steps"] else "succeeded", _encode(state), stamp, stamp))
            return self._public_run(connection, self._load_run(connection, run_id))

    def get_run(self, run_id: str) -> dict:
        with self._connection() as connection:
            return self._public_run(connection, self._load_run(connection, run_id))

    def active_run(self) -> dict | None:
        """Return only the safe projection, including recovery-blocked runs."""
        with self._connection() as connection:
            run_id = self._active_id(connection)
            return None if run_id is None else self._public_run(connection, self._load_run(connection, run_id))

    def get_private_run(self, run_id: str) -> dict:
        """Server-only execution scope and process identity; never send to HTTP."""
        with self._connection() as connection:
            row = self._load_run(connection, run_id)
            result = self._public_run(connection, row)
            state = json.loads(row["state_json"])
            result.update({key: state[key] for key in _PROCESS})
            result.update({
                "owner": row["owner"], "private_scope": json.loads(row["preview_json"])["private_scope"],
                "launch_reserved": bool(row["launch_reserved"]),
                "report_bindings": state.get("report_bindings", []),
            })
            return result

    def bind_report_ids(self, run_id: str, identities: list[dict]) -> None:
        """Persist independently verified first IDs, without changing the plan.

        This server-only, append-only operation requires the original complete
        logical identity and creation permit. A bound ID can never be replaced.
        """
        with self._connection(write=True) as connection:
            row = self._load_run(connection, run_id)
            _require(row["status"] in {"running", "needs_review"} and row["launch_reserved"],
                     "INVALID_REPORT_BINDING")
            preview = json.loads(row["preview_json"])
            try:
                task = task_for(row["task_key"], Path(__file__).resolve().parents[2], {})
                validated = validate_bridge_reply(
                    {**preview, "private_scope": {"identities": identities}}, task=task,
                )["private_scope"]["identities"]
            except ValueError:
                raise StoreError("INVALID_REPORT_BINDING") from None
            state = json.loads(row["state_json"])
            bindings = state.get("report_bindings", [])
            approved = preview["private_scope"]
            for identity in validated:
                logical = {key: value for key, value in identity.items() if key != "report_id"}
                _require("report_id" in identity and logical in approved.get("identities", [])
                         and identity.get("request_hash") in approved.get("creation_permissions", []),
                         "INVALID_REPORT_BINDING")
                existing = [item for item in bindings if
                            {key: value for key, value in item.items() if key != "report_id"} == logical]
                _require(not existing or existing[0] == identity, "INVALID_REPORT_BINDING")
                _require(not any(item["request_hash"] == identity["request_hash"] and item != identity
                                 for item in bindings), "INVALID_REPORT_BINDING")
                if not existing:
                    bindings.append(identity)
            state["report_bindings"] = bindings
            connection.execute(
                "UPDATE runs SET state_json = ?, updated_at_utc = ? WHERE run_id = ?",
                (_encode(state), _stamp(self._now()), run_id),
            )

    def reserve_launch(self, run_id: str) -> bool:
        """Atomically claim a queued run once, without launching any process."""
        with self._connection(write=True) as connection:
            row = self._load_run(connection, run_id)
            state = json.loads(row["state_json"])
            if (
                row["status"] != "queued" or row["launch_reserved"]
                or state["cancel_requested"] or state["recovery_required"]
            ):
                return False
            connection.execute(
                "UPDATE runs SET launch_reserved = 1, updated_at_utc = ? WHERE run_id = ?",
                (_stamp(self._now()), run_id),
            )
            return True

    @staticmethod
    def _validate_updates(updates: dict, preview: dict) -> None:
        _require(type(updates) is dict and updates.keys() <= set(_PROGRESS + _PROCESS), "INVALID_UPDATE")
        for key, value in updates.items():
            if key in {"cancel_requested", "recovery_required"}:
                valid = type(value) is bool
            elif key.endswith("_pid"):
                valid = value is None or type(value) is int and 0 < value < 2**63
            elif key.endswith("_created_at_utc"):
                valid = value is None or _timestamp(value)
            elif key == "counts":
                valid = _counts(value)
            elif key == "error_codes":
                valid = type(value) is list and len(value) <= 32 and all(_code(item) for item in value)
            elif key == "current_step":
                valid = value is None or type(value) is int and 0 <= value < len(preview["steps"])
            else:  # completed_dates must stay within the confirmed preview.
                dates = {day["date"] for day in preview["days"]}
                valid = (
                    type(value) is list and len(value) <= 31
                    and all(type(day) is str and day in dates for day in value)
                    and value == sorted(set(value))
                )
            _require(valid, "INVALID_UPDATE")

    def transition_run(
        self, run_id: str, *, expected_statuses: tuple[str, ...], status: str,
        updates: dict | None = None,
    ) -> bool:
        """Compare-and-swap status/progress; false means no change was made.

        Terminal results cannot reopen. Recovery is sticky and permits only
        needs_review or a reconciled terminal result, never execution/requeue.
        """
        _require(
            type(status) is str and status in _STATUSES
            and type(expected_statuses) is tuple and bool(expected_statuses)
            and all(type(item) is str and item in _STATUSES for item in expected_statuses),
            "INVALID_TRANSITION",
        )
        updates = {} if updates is None else updates
        with self._connection(write=True) as connection:
            row = self._load_run(connection, run_id)
            self._validate_updates(updates, json.loads(row["preview_json"]))
            if row["status"] not in expected_statuses:
                return False
            state = json.loads(row["state_json"])
            if row["status"] in _TERMINAL and status != row["status"]:
                return False
            if status == "queued" and row["status"] != "queued":
                return False
            if row["status"] == "needs_review" and status in {"running", "waiting"}:
                return False
            if any(state[key] and updates.get(key) is False for key in ("cancel_requested", "recovery_required")):
                return False
            state.update(updates)
            if state["recovery_required"] and status not in _TERMINAL | {"needs_review"}:
                return False
            connection.execute(
                "UPDATE runs SET status = ?, state_json = ?, updated_at_utc = ? WHERE run_id = ?",
                (status, _encode(state), _stamp(self._now()), run_id),
            )
            return True

    def cancel_after_current(self, run_id: str) -> dict:
        """Record intent only; the worker decides the eventual business result."""
        with self._connection(write=True) as connection:
            row = self._load_run(connection, run_id)
            state = json.loads(row["state_json"])
            if not state["cancel_requested"]:
                state["cancel_requested"] = True
                connection.execute(
                    "UPDATE runs SET state_json = ?, updated_at_utc = ? WHERE run_id = ?",
                    (_encode(state), _stamp(self._now()), run_id),
                )
            return self._public_run(connection, self._load_run(connection, run_id))

    def mark_recovery_required(self) -> None:
        """Block every unfinished run on restart, without relaunch or business writes."""
        with self._connection(write=True) as connection:
            rows = connection.execute(
                "SELECT run_id, state_json FROM runs WHERE status IN (?, ?, ?, ?)", _ACTIVE
            ).fetchall()
            for row in rows:
                state = json.loads(row["state_json"])
                state["recovery_required"] = True
                connection.execute(
                    "UPDATE runs SET status = ?, state_json = ?, updated_at_utc = ? WHERE run_id = ?",
                    ("needs_review", _encode(state), _stamp(self._now()), row["run_id"]),
                )

    def append_event(self, run_id: str, *, code: str, counts: dict | None = None) -> None:
        counts = {} if counts is None else counts
        _require(_code(code) and _counts(counts), "INVALID_EVENT")
        with self._connection(write=True) as connection:
            self._load_run(connection, run_id)
            stamp = _stamp(self._now())
            connection.execute(
                "INSERT INTO events (run_id, code, counts_json, created_at_utc) VALUES (?, ?, ?, ?)",
                (run_id, code, _encode(counts), stamp),
            )
            connection.execute("UPDATE runs SET updated_at_utc = ? WHERE run_id = ?", (stamp, run_id))
