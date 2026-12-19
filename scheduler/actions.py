"""Short-lived control plans. Only the independent, explicitly armed worker can apply one."""

import json
import re
import secrets
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from hmac import compare_digest

from .calendar import DAY, ORDER, compare, in_change_window, recent, slot
from .overview import BJ, BY_KEY, TASKS, now_bj
from .store import FRESH_SECONDS, digest, stamp

OPERATIONS = ("pause", "resume", "takeover", "rollback")
PUBLIC = ("id", "key", "action", "actor", "reason", "created_at", "status", "message")


class Conflict(Exception):
    """Never expose a private validation detail to the client."""


@dataclass(frozen=True)
class Policy:
    # No policy file is loaded at all by a normal shadow process.
    target: str = ""
    pins: dict = field(default_factory=dict)
    operations: tuple = ()
    until: str = ""
    resume_verified: bool = False
    retry_verified: bool = False

    def __post_init__(self):
        if not self.target:
            if self.pins or self.operations or self.until or self.resume_verified or self.retry_verified:
                raise ValueError("Incomplete approval")
            return
        if (
            self.target not in ORDER
            or self.target not in self.pins
            or not self.operations
            or not isinstance(self.operations, (list, tuple))
            or set(self.operations) - set(OPERATIONS)
            or datetime.fromisoformat(self.until).tzinfo is None
            or type(self.resume_verified) is not bool
            or type(self.retry_verified) is not bool
            or any(k not in ORDER or not re.fullmatch("[a-f0-9]{64}", v) for k, v in self.pins.items())
        ):
            raise ValueError("Invalid approval")

    @property
    def mode(self):
        return "managed" if self.target else "shadow"


def fresh(worker, now):
    if not worker or worker["mode"] not in ("shadow", "managed"):
        return False
    age = (now - datetime.fromisoformat(worker["heartbeat"])).total_seconds()
    return 0 <= age <= FRESH_SECONDS


def registered_day(row):
    return datetime.fromisoformat(row["created_at"]).astimezone(BJ).date().isoformat()


def public(tx, row):
    result = {name: row[name] for name in PUBLIC}
    result.update(
        planned=registered_day(row),
        confirmed_at=None,
        updated_at=row["updated"],
        version=row["version"],
        after_version=None,
        before_enabled=None,
        after_enabled=None,
        before_owner=None,
        after_owner=None,
    )
    for item in tx.execute("SELECT event,at,evidence FROM events WHERE id=? ORDER BY seq", (row["id"],)):
        data = json.loads(item["evidence"])
        if item["event"] == "queued":
            result["confirmed_at"] = item["at"]
        if item["event"] == "succeeded":
            result["after_version"] = data["version"]
        for name in ("before", "after"):
            if name in data:
                result[name + "_enabled"] = data[name][2]
                result[name + "_owner"] = "windows" if data[name][3] else "portal"
    return result


def channels(task, binding, row):
    if not row.valid or task.key not in ORDER or binding.frozen:
        return []
    if binding.owner == "portal":
        return ["rollback"]
    return ["pause", "takeover"] if row.enabled else ["resume"]


def describe(task, action):
    labels = {
        "pause": "只暂停后续触发，保留 Windows 定义、重试设置和已写数据。",
        "resume": "恢复原时间。Windows 配有错过后启动，须排除立即补跑风险。",
        "takeover": "只关闭这条 Windows 日历。首次触发交给中台，原生执行和重试保留。",
        "rollback": "先冻结中台派发，再恢复当前英文名称下的 Windows 日历和开关。",
    }
    return [
        labels[action],
        (
            "影响本组美国站和英国站的核验、自动补拉和飞书早报。"
            if task.morning
            else "影响本组该站后续两日数据、次日核验和飞书早报。"
        ),
        "不会修改另外五项，也不会补跑历史批次或重发消息。",
    ]


def identity(row):
    return [row.valid, row.fingerprint, row.enabled, row.calendar]


def scope_issues(store, tx, frame, task, *, observing=False):
    issues = list(frame.problems)
    if not frame.online:
        issues.append("未确认本机交互登录")
    if frame.backfill:
        issues.append("补数作业运行中或状态未知")
    for member in TASKS:
        if member.product != task.product:
            continue
        entry = store.binding(tx, member.key)
        row = frame.rows[member.key]
        expected_on = member.country != "UK" and not entry.paused_by
        if observing and member.country == "UK":
            # Observe the native calendar in both states without granting any control.
            expected_on = row.state != "Disabled"
        if (
            entry.frozen
            or not row.valid
            or not entry.fingerprint
            or entry.fingerprint != row.fingerprint
            or expected_on != row.enabled
            or (entry.owner == "windows") != row.calendar
            or row.state not in ("Ready", "Running", "Queued", "Disabled")
        ):
            issues.append("同组任务的定义、归属或开关待核实")
            break
        if row.last and row.last > frame.now:
            issues.append("执行时间晚于当前时间")
            break
    return issues


def expired_without_start(store, tx, frame, task):
    """Require independent evidence of a missed slot, never just an unknown Ads state."""
    planned = frame.now.date() - DAY
    b = store.binding(tx, task.key)
    native = frame.rows[task.key]
    if (
        b.frozen
        or not native.valid
        or not native.enabled
        or (native.last and native.last >= task.due(planned))
        or tx.execute(
            "SELECT 1 FROM dispatches WHERE key=? AND planned=?", (task.key, planned.isoformat())
        ).fetchone()
    ):
        return False
    if b.owner == "portal":
        expires = store.lease(tx, b)
        if not (
            expires
            and expires <= stamp(frame.now)
            and b.first_plan
            and b.first_plan <= planned.isoformat()
            and not native.calendar
            and native.next is None
        ):
            return False
    else:
        # A related item might already have been restored earlier in this
        # maintenance window. Its original missed day remains non-executable.
        previous = tx.execute(
            "SELECT evidence FROM events WHERE id=? AND event='succeeded'", (b.change_id,)
        ).fetchone()
        if not previous or json.loads(previous["evidence"]).get("missed_day") != planned.isoformat():
            return False
    record = frame.cycle(task, planned)
    return (
        record["execution"] == "未触发"
        and not record["attempts"]
        and not record["days"]
        and not record["issues"]
        and not record.get("recovery")
        and record["delivery"] in ("未生成", "—")
    )


def assessment(store, tx, frame, policy, key, action):
    task, now = BY_KEY[key], frame.now
    binding, row = store.binding(tx, key), frame.rows[key]
    issues = scope_issues(store, tx, frame, task)
    if policy.mode != "managed":
        issues.append("当前只做对照观察，未开放实际操作")
    elif (
        key != policy.target
        or action not in policy.operations
        or policy.pins.get(key) != row.fingerprint
        or datetime.fromisoformat(policy.until) <= now
    ):
        issues.append("本项操作未获有效的本机授权")
    if key not in ORDER:
        issues.append("英国站由 Windows 调度，仅供查看")
    if action not in channels(task, binding, row):
        issues.append("任务当前状态不允许此操作")
    if frame.busy(task.product):
        issues.append("同组任务、子进程或业务锁仍在使用")
    if frame.waiting(task.product):
        issues.append("同组存在 Windows 重试")
    if not in_change_window(task.product, now):
        issues.append("已接近下次计划或处在运行保护时段")
    # If an expired assignment provably made no launch, there is no morning
    # receipt to wait for. Apply the same safety window as a held morning.
    held = set()
    if action == "rollback" and binding.owner == "portal":
        held = {
            t.key
            for t in TASKS
            if t.product == task.product and t.key in ORDER and expired_without_start(store, tx, frame, t)
        }
    if not frame.finished(task.product, missed=held):
        issues.append("上轮核验、回执或重试尚未确认结束")
    if row.enabled and row.calendar and not compare(task, row, now)[0]:
        issues.append("下次触发时间待核实")
    if action == "resume" and not binding.paused_by:
        issues.append("只能恢复由本系统暂停且此后未变更的任务")
    if action in ("resume", "rollback") and not policy.resume_verified:
        issues.append("错过后补跑风险尚未演练通过")
    if action == "rollback" and row.next is not None:
        issues.append("尚有待核实的原生触发")
    if action in ("pause", "takeover"):
        count = store.streak(tx, key, recent(task, now).planned, "windows", row.fingerprint)
        required = 7 if action == "takeover" else 3
        if count < required:
            issues.append(f"还需 {required - count} 个完整对照日")
    if action == "takeover" and key in ORDER:
        following = slot(task, recent(task, now).planned + DAY)
        if policy.until and datetime.fromisoformat(policy.until) < following.expires:
            issues.append("授权未覆盖首次执行及重试时段")
        if not (policy.resume_verified and policy.retry_verified):
            issues.append("原生重试及回退演练未通过")
        for previous in ORDER[: ORDER.index(key)]:
            prior = store.binding(tx, previous)
            if (
                prior.owner != "portal"
                or prior.frozen
                or store.lease(tx, prior) <= stamp(now)
                or policy.pins.get(previous) != prior.fingerprint
                or store.streak(
                    tx, previous, recent(BY_KEY[previous], now).planned, "portal", prior.fingerprint
                )
                < 3
            ):
                issues.append("前序任务尚未完成三日接管验收")
                break
    signature = digest(
        dict(
            key=key,
            action=action,
            version=binding.version,
            owner=binding.owner,
            day=now.date().isoformat(),
            policy=asdict(policy),
            tasks={
                k: identity(item) + [item.state, str(item.last), str(item.next), item.result]
                for k, item in frame.rows.items()
                if BY_KEY[k].product == task.product
            },
        )
    )
    return list(dict.fromkeys(issues)), signature


def set_status(store, tx, item, now, status, message, **extra):
    tx.execute(
        "UPDATE actions SET status=?,message=?,updated=? WHERE id=?",
        (status, message, stamp(now), item["id"]),
    )
    store.event(tx, item["id"], now, status, {"message": message, **extra})


def policy_from(tx, now):
    worker = tx.execute("SELECT * FROM worker WHERE id=1").fetchone()
    if not fresh(worker, now) or worker["mode"] != "managed":
        return Policy()
    return Policy(**json.loads(worker["policy"]))


def pending(tx):
    # Uncertain outcomes freeze their binding, not the other product's schedule.
    return tx.execute("SELECT * FROM actions WHERE status IN ('queued','executing')").fetchone()


class Actions:
    def __init__(self, store, capture, clock=now_bj):
        self.store, self.capture, self.clock = store, capture, clock

    def preview(self, actor, session, key, action, reason):
        if key not in BY_KEY or action not in OPERATIONS:
            raise Conflict
        reason = reason.strip()
        if (
            len(reason) > 120
            or not reason.isprintable()
            and reason
            or re.search(
                r"https?://|[a-z]:[\\/]|[0-9]{10,}|[a-z0-9_-]{32,}|password|secret|token|密码|密钥",
                reason,
                re.I,
            )
        ):
            raise Conflict
        frame = self.capture()
        now = self.clock()
        op_id, token = secrets.token_hex(16), secrets.token_hex(32)
        expiry = now + timedelta(seconds=120)
        row, task = frame.rows[key], BY_KEY[key]
        with self.store.db(write=True) as tx:
            policy = policy_from(tx, now)
            if policy.mode == "managed" and len(reason) < 2:
                raise Conflict
            issues, signature = assessment(self.store, tx, frame, policy, key, action)
            if pending(tx):
                issues.append("已有操作在排队或执行中")
            binding = self.store.binding(tx, key)
            status = "blocked" if issues else "preview"
            message = "、".join(issues) if issues else "等待管理员确认"
            tx.execute(
                """INSERT INTO actions VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    op_id,
                    key,
                    action,
                    actor,
                    reason,
                    stamp(now),
                    stamp(expiry),
                    digest(session),
                    digest(token),
                    binding.version,
                    signature,
                    status,
                    message,
                    stamp(now),
                ),
            )
            self.store.event(
                tx,
                op_id,
                now,
                status,
                dict(
                    key=key,
                    action=action,
                    actor=actor,
                    before=identity(row),
                    signature=signature,
                    blockers=issues,
                ),
            )
        next_run = recent(task, now).due + DAY if action != "pause" and row.valid else None
        return dict(
            id=op_id,
            key=key,
            action=action,
            reason=reason,
            allowed=not issues,
            rollback_verified=action == "rollback" and not issues,
            blockers=issues,
            planned=now.astimezone(BJ).date().isoformat(),
            impacts=describe(task, action),
            expires_at=expiry.isoformat(),
            token=token if not issues else "",
            version=binding.version,
            before_enabled=row.enabled if row.valid else None,
            after_enabled=action != "pause",
            next_run=next_run.isoformat() if next_run else None,
        )

    @staticmethod
    def _authenticate(tx, actor, session, op_id, token, version):
        row = tx.execute("SELECT * FROM actions WHERE id=?", (op_id,)).fetchone()
        if (
            not row
            or row["actor"] != actor
            or row["version"] != version
            or not compare_digest(row["token_hash"], digest(token))
            or not compare_digest(row["session_hash"], digest(session))
        ):
            raise Conflict
        return row

    def confirm(self, actor, session, op_id, token, version):
        with self.store.db() as tx:
            row = self._authenticate(tx, actor, session, op_id, token, version)
            if row["status"] != "preview":
                return public(tx, row)
        frame = self.capture()
        now = self.clock()
        with self.store.db(write=True) as tx:
            row = self._authenticate(tx, actor, session, op_id, token, version)
            if row["status"] != "preview":
                return public(tx, row)
            issues, signature = assessment(
                self.store, tx, frame, policy_from(tx, now), row["key"], row["action"]
            )
            if (
                issues
                or signature != row["signature"]
                or not row["created_at"] <= stamp(now) < row["expires"]
                or pending(tx)
            ):
                set_status(self.store, tx, row, now, "rejected", "预览已失效或现场状态发生改变")
            else:
                set_status(self.store, tx, row, now, "queued", "已确认，等待本机复核")
                return dict(
                    public(tx, row), status="queued", message="已确认，等待本机复核", updated_at=stamp(now)
                )
        raise Conflict

    def result(self, actor, op_id):
        with self.store.db() as tx:
            row = tx.execute("SELECT * FROM actions WHERE id=? AND actor=?", (op_id, actor)).fetchone()
            return public(tx, row) if row else None
