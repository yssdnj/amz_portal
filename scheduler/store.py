"""Local scheduler ledger. No connection to the advertising database or the job store."""

import json
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timezone
from hashlib import sha256
from pathlib import Path

from .calendar import DAY
from .overview import BY_KEY

RUNTIME = Path(__file__).resolve().parents[1] / ".portal-runtime"
FRESH_SECONDS = 180


def stamp(dt):
    if dt.tzinfo is None:
        raise ValueError("Time must include its zone")
    return dt.astimezone(timezone.utc).isoformat(timespec="microseconds")


def encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True, allow_nan=False)


def digest(data):
    return sha256(encode(data).encode()).hexdigest()


@dataclass(frozen=True)
class Binding:
    key: str
    owner: str
    version: int
    fingerprint: str
    paused_by: str
    first_plan: str
    frozen: str
    change_id: str


class Store:
    def __init__(self, runtime=RUNTIME):
        self.root = Path(runtime)
        self.path = self.root / "scheduler.sqlite3"

    @contextmanager
    def db(self, *, write=False):
        mode = "rw" if write else "ro"
        conn = sqlite3.connect(
            self.path.absolute().as_uri() + "?mode=" + mode, uri=True, timeout=5, isolation_level=None
        )
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield conn
            conn.commit()
        finally:
            conn.close()  # also rolls back a failed transaction

    def initialize(self):
        self.root.mkdir(parents=True, exist_ok=True)
        if self.path.is_symlink() or self.root.resolve() != self.root.absolute():
            raise RuntimeError("Unexpected scheduler path")
        db = sqlite3.connect(self.path, timeout=5)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                BEGIN IMMEDIATE;
                CREATE TABLE IF NOT EXISTS bindings(
                    key TEXT PRIMARY KEY, owner TEXT NOT NULL DEFAULT 'windows', version INTEGER NOT NULL DEFAULT 1,
                    fingerprint TEXT NOT NULL DEFAULT '', paused_by TEXT NOT NULL DEFAULT '',
                    first_plan TEXT NOT NULL DEFAULT '', frozen TEXT NOT NULL DEFAULT '',
                    change_id TEXT NOT NULL DEFAULT '');
                CREATE TABLE IF NOT EXISTS worker(
                    id INTEGER PRIMARY KEY CHECK(id=1), heartbeat TEXT NOT NULL, mode TEXT NOT NULL,
                    policy TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS periods(
                    key TEXT NOT NULL, planned TEXT NOT NULL, owner TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    first REAL NOT NULL, last REAL NOT NULL, good INTEGER NOT NULL, triggered INTEGER NOT NULL,
                    verified INTEGER NOT NULL, PRIMARY KEY(key,planned));
                CREATE TABLE IF NOT EXISTS evidence(
                    key TEXT NOT NULL, planned TEXT NOT NULL, seen TEXT NOT NULL, digest TEXT NOT NULL,
                    payload TEXT NOT NULL, PRIMARY KEY(key,planned,digest));
                CREATE TABLE IF NOT EXISTS changes(
                    seq INTEGER PRIMARY KEY, key TEXT NOT NULL, planned TEXT NOT NULL,
                    seen TEXT NOT NULL, payload TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS changes_by_day ON changes(key,planned,seq);
                CREATE TABLE IF NOT EXISTS actions(
                    id TEXT PRIMARY KEY, key TEXT NOT NULL, action TEXT NOT NULL, actor TEXT NOT NULL,
                    reason TEXT NOT NULL, created_at TEXT NOT NULL, expires TEXT NOT NULL,
                    session_hash TEXT NOT NULL, token_hash TEXT NOT NULL, version INTEGER NOT NULL,
                    signature TEXT NOT NULL, status TEXT NOT NULL, message TEXT NOT NULL, updated TEXT NOT NULL);
                DROP INDEX IF EXISTS single_active;
                CREATE UNIQUE INDEX IF NOT EXISTS one_pending ON actions((1))
                    WHERE status IN ('queued','executing');
                CREATE TABLE IF NOT EXISTS events(
                    seq INTEGER PRIMARY KEY, id TEXT NOT NULL, at TEXT NOT NULL, event TEXT NOT NULL,
                    evidence TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS events_by_action ON events(id,seq);
                CREATE INDEX IF NOT EXISTS actions_by_date ON actions(created_at);
                CREATE TABLE IF NOT EXISTS dispatches(
                    key TEXT NOT NULL, planned TEXT NOT NULL, version INTEGER NOT NULL, id TEXT UNIQUE NOT NULL,
                    issued TEXT NOT NULL, status TEXT NOT NULL, PRIMARY KEY(key,planned));
                CREATE TABLE IF NOT EXISTS leases(
                    key TEXT PRIMARY KEY, version INTEGER NOT NULL, fingerprint TEXT NOT NULL, expires TEXT NOT NULL);
            """)
            db.executemany("INSERT OR IGNORE INTO bindings(key) VALUES (?)", [(key,) for key in BY_KEY])
            db.commit()
        finally:
            db.close()

    @staticmethod
    def binding(db, key):
        row = db.execute("SELECT * FROM bindings WHERE key=?", (key,)).fetchone()
        if not row or key not in BY_KEY:
            raise RuntimeError("Unknown task")
        return Binding(**dict(row))

    @staticmethod
    def pin(db, key, fingerprint):
        db.execute("UPDATE bindings SET fingerprint=? WHERE key=? AND fingerprint=''", (fingerprint, key))

    @staticmethod
    def lease(db, binding):
        row = db.execute(
            "SELECT expires FROM leases WHERE key=? AND version=? AND fingerprint=?",
            (binding.key, binding.version, binding.fingerprint),
        ).fetchone()
        return row["expires"] if row else ""

    @staticmethod
    def freeze(db, key, reason):
        db.execute("UPDATE bindings SET frozen=?,version=version+1 WHERE key=? AND frozen=''", (reason, key))

    @staticmethod
    def remember(db, key, planned, now, cycle):
        db.execute(
            "INSERT OR IGNORE INTO evidence VALUES(?,?,?,?,?)",
            (key, planned.isoformat(), stamp(now), digest(cycle), encode(cycle)),
        )

    @staticmethod
    def record_change(db, key, planned, now, row, control):
        # Keep A -> B -> A, but write nothing for unchanged minute-by-minute polls.
        day = planned.isoformat()
        value = encode(
            dict(
                owner=control["owner"],
                version=control["version"],
                state=row.state,
                code=row.result,
                last=stamp(row.last) if row.last else None,
                next=stamp(row.next) if row.next else None,
                comparison=control["comparison"],
                decision=control["last_decision"],
                blockers=control["blockers"],
            )
        )
        last = db.execute(
            "SELECT payload FROM changes WHERE key=? AND planned=? ORDER BY seq DESC LIMIT 1", (key, day)
        ).fetchone()
        if not last or last["payload"] != value:
            db.execute(
                "INSERT INTO changes(key,planned,seen,payload) VALUES(?,?,?,?)", (key, day, stamp(now), value)
            )

    @staticmethod
    def watch(db, now, mode, policy, payload):
        db.execute(
            "INSERT OR REPLACE INTO worker VALUES(1,?,?,?,?)",
            (stamp(now), mode, encode(policy), encode(payload)),
        )

    @staticmethod
    def observe(db, key, planned, now, owner, fingerprint, *, good, triggered, verified):
        due = BY_KEY[key].due(planned)
        initial = now.timestamp()
        if now < due or now >= due + DAY:
            raise ValueError("Observation outside the expected slot")
        if not db.execute(
            "SELECT 1 FROM periods WHERE key=? AND planned=?", (key, planned.isoformat())
        ).fetchone():
            previous = (planned - DAY).isoformat()
            gap = db.execute(
                "UPDATE periods SET good=0 WHERE key=? AND planned=? AND ?-last>?",
                (key, previous, initial, FRESH_SECONDS),
            )
            if gap.rowcount:
                good = False
        db.execute(
            """INSERT INTO periods VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(key,planned) DO UPDATE SET
                      last=max(last,excluded.last), good=good AND excluded.good AND owner=excluded.owner
                         AND fingerprint=excluded.fingerprint AND excluded.last-last BETWEEN 0 AND ?,
                      triggered=triggered OR excluded.triggered, verified=excluded.verified""",
            (
                key,
                planned.isoformat(),
                owner,
                fingerprint,
                initial,
                initial,
                int(good),
                int(triggered),
                int(verified),
                FRESH_SECONDS,
            ),
        )

    @staticmethod
    def streak(db, key, current, owner, fingerprint):
        rows = db.execute(
            """SELECT planned,first,last,good,triggered,verified FROM periods
                             WHERE key=? AND planned<? AND owner=? AND fingerprint=?
                             ORDER BY planned DESC LIMIT 90""",
            (key, current.isoformat(), owner, fingerprint),
        )
        total = 0
        for row in rows:
            planned = current - DAY * (1 + total)
            due = BY_KEY[key].due(planned).timestamp()
            if (
                row["planned"] != planned.isoformat()
                or not row["good"]
                or not row["triggered"]
                or not row["verified"]
                or row["first"] > due + FRESH_SECONDS
                or row["last"] < due + DAY.total_seconds() - FRESH_SECONDS
            ):
                break
            total += 1
        return total

    @staticmethod
    def reserve(db, key, planned, version, now, op_id):
        # No change of ownership or version can create another first start for the same slot.
        return (
            db.execute(
                """INSERT INTO dispatches VALUES(?,?,?,?,?,'reserved')
                            ON CONFLICT(key,planned) DO NOTHING""",
                (key, planned.isoformat(), version, op_id, stamp(now)),
            ).rowcount
            == 1
        )

    @staticmethod
    def event(db, op_id, now, status, evidence):
        db.execute(
            "INSERT INTO events(id,at,event,evidence) VALUES(?,?,?,?)",
            (op_id, stamp(now), status, encode(evidence)),
        )

    @staticmethod
    def prune(db, now):
        days = (now.date() - 90 * DAY).isoformat()
        old = stamp(now - 365 * DAY)
        db.execute(
            """DELETE FROM evidence WHERE planned<? AND key NOT IN
                   (SELECT key FROM bindings WHERE frozen!='')""",
            (days,),
        )
        db.execute("DELETE FROM periods WHERE planned<?", (days,))
        db.execute(
            """DELETE FROM changes WHERE planned<? AND key NOT IN
                  (SELECT key FROM bindings WHERE frozen!='')""",
            (days,),
        )
        db.execute(
            """DELETE FROM actions WHERE updated<? AND status IN ('preview','blocked','rejected','succeeded')
                    AND id NOT IN (SELECT paused_by FROM bindings UNION SELECT change_id FROM bindings)""",
            (old,),
        )
        db.execute("DELETE FROM dispatches WHERE issued<? AND status IN ('observed','skipped')", (old,))
        db.execute(
            """DELETE FROM events WHERE at<? AND id NOT IN
                      (SELECT id FROM actions UNION SELECT id FROM dispatches)""",
            (old,),
        )
