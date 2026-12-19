"""One cycle of the independent scheduler. Shadow runs cannot request a dispatch."""

from dataclasses import asdict
from datetime import datetime, timedelta

from .actions import Policy, channels, pending, scope_issues, set_status
from .calendar import DAY, compare, first_window, forecast, recent, retrying
from .capture import consistent_night
from .overview import BY_KEY, TASKS
from .store import FRESH_SECONDS, stamp


def verified_business(task, planned, frame):
    # A nightly summary cannot promote itself to audited status.
    morning = BY_KEY[f"ads-{task.product.lower()}-morning"]
    audit = frame.cycle(morning, planned)
    return (
        audit["delivery"] == "已送达"
        and audit["execution"] == "已结束"
        and audit["countries"].get("US") in ("完整", "已补齐")
        and audit["countries"].get("UK") == "已跳过"
        and {d["role"] for d in audit["days"] if d["country"] == "US"} == {"D-1", "D-8"}
    )


def _observed(task, frame, row, cycle, period):
    triggered = bool(row.last and period.due <= row.last <= frame.now)
    verified = False
    if triggered and cycle["attempts"]:
        started = datetime.fromisoformat(cycle["attempts"][0]["started"])
        verified = period.due <= started < period.first_end and row.state == "Ready"
        if task.morning:
            uk = frame.rows[f"ads-{task.product.lower()}-uk"]
            uk_status = cycle["countries"].get("UK")
            verified &= (
                cycle["delivery"] == "已送达"
                and cycle["execution"] == "已结束"
                and cycle["data"] in ("完整", "有缺口", "已补齐")
                and (uk_status in ("完整", "有缺口", "已补齐") if uk.enabled else uk_status == "已跳过")
                and cycle["countries"].get("US") in ("完整", "有缺口", "已补齐")
                and row.result == 0
            )
        else:
            verified &= consistent_night(row, cycle, frame.now)
    return triggered, verified


def _explain(task, frame, row, cycle, period, issues):
    if not row.valid:
        return row.reason or "Windows 任务状态未知"
    if not row.enabled:
        return "已暂停后续执行"
    if retrying(task, row, frame.now):
        return "等待 Windows 自身重试"
    live = task.product.lower() + ("-morning" if task.morning else "-sync") in frame.processes
    if live or row.state in ("Running", "Queued"):
        return "同组业务仍在运行，不重复启动"
    if row.last and row.last >= period.due:
        return "本轮已触发，不重复启动"
    if cycle["attempts"]:
        return "已见业务记录，未匹配本轮 Windows 触发"
    if issues:
        return issues[0]
    when = first_window(task, period.planned, frame.now)
    return "窗口内未见启动，仅观察" if when == "可首发" else when


class Engine:
    def __init__(self, store, adapter, capture, *, policy=None):
        self.store, self.capture = store, capture
        self.adapter = adapter
        self.policy = policy or Policy()
        self.dispatcher = None
        self.pruned = None
        if self.policy.mode == "managed":
            from .dispatch import Dispatcher

            self.dispatcher = Dispatcher(store, adapter, capture, self.policy)

    def recover(self):
        """Only the process holding the worker lock calls this on startup."""
        frame = self.capture()
        with self.store.db(write=True) as tx:
            action = pending(tx)
            if action and action["status"] == "executing":
                binding = self.store.binding(tx, action["key"])
                if self.dispatcher and binding.owner == "portal":
                    self.dispatcher.revoke(binding.key, binding.version + 1)
                self.store.freeze(tx, action["key"], "变更期间重启，等待人工核实")
                set_status(self.store, tx, action, frame.now, "uncertain", "操作中断，不会自动重试")
            elif action and action["status"] == "queued":
                set_status(self.store, tx, action, frame.now, "rejected", "进程已重启，请重新预览")
        # Existing evidence can repair the local ledger, never retroactively fill observation days.
        for task in TASKS:
            most_recent = recent(task, frame.now).planned
            for n in range(90):
                day = most_recent - n * DAY
                cycle = frame.cycle(task, day)
                if cycle["attempts"] or cycle.get("issues") or cycle.get("recovery"):
                    with self.store.db(write=True) as tx:
                        self.store.remember(tx, task.key, day, frame.now, cycle)

    def tick(self):
        if self.dispatcher:
            self.dispatcher.apply_next()
        frame = self.capture()
        now = frame.now
        decisions = {}
        if self.dispatcher:
            with self.store.db() as tx:
                managed = [t.key for t in TASKS if self.store.binding(tx, t.key).owner == "portal"]
            for key in managed:
                # No cached proof from an earlier dispatch can authorize another one.
                decisions[key] = self.dispatcher.service(key, self.capture())
        observations = {task.key: frame.cycle(task, recent(task, now).planned) for task in TASKS}
        result = {}
        with self.store.db(write=True) as tx:
            for key, row in frame.rows.items():
                if row.valid and row.calendar and (row.enabled == (BY_KEY[key].country != "UK")
                        or self.policy.mode == "shadow" and BY_KEY[key].country == "UK"):
                    self.store.pin(tx, key, row.fingerprint)
            for task in TASKS:
                key = task.key
                row, cycle, b = frame.rows[key], observations[key], self.store.binding(tx, key)
                period = recent(task, now)
                issues = scope_issues(self.store, tx, frame, task, observing=self.policy.mode == "shadow")
                ok, comparison = compare(task, row, now)
                retry_at = (
                    row.next.isoformat() if row.valid and row.enabled and retrying(task, row, now) else None
                )
                suspended = False
                if b.owner == "portal":
                    ok = bool(self.dispatcher and row.valid and row.enabled and not row.calendar)
                    comparison = "已接管，原日历已关闭" if ok else "接管状态待核实"
                    if not self.dispatcher or self.store.lease(tx, b) <= stamp(now):
                        suspended, ok = True, False
                        comparison = "接管授权已到期，停止派发" if self.dispatcher else "观察进程无权派发"
                elif b.paused_by and row.valid and not row.enabled:
                    comparison = "已通过中台暂停"
                if b.frozen:
                    issues.append(b.frozen)
                if not ok and not b.paused_by and not suspended:
                    issues.append(comparison)
                triggered, verified = _observed(task, frame, row, cycle, period)
                if not triggered and now - period.due > timedelta(seconds=FRESH_SECONDS) and row.enabled:
                    ok = False
                if b.owner == "portal" and not verified_business(task, period.planned, frame):
                    verified = False
                self.store.observe(
                    tx,
                    key,
                    period.planned,
                    now,
                    b.owner,
                    b.fingerprint,
                    good=ok and not issues,
                    triggered=triggered,
                    verified=verified,
                )
                self.store.remember(tx, key, period.planned, now, cycle)
                matches = self.store.streak(tx, key, period.planned, b.owner, b.fingerprint)
                choices = channels(task, b, row)
                if self.dispatcher:
                    choices = [
                        a for a in choices if key == self.policy.target and a in self.policy.operations
                    ]
                result[key] = dict(
                    owner="frozen" if b.frozen else b.owner,
                    retry_at=retry_at,
                    suspended=suspended,
                    version=b.version,
                    matched_days=matches,
                    required_days=3 if b.owner == "portal" else 7,
                    forecast=forecast(task, now),
                    comparison_planned=period.planned.isoformat(),
                    comparison=comparison,
                    blockers=issues,
                    actions=choices,
                    last_decision="等待 Windows 自身重试"
                    if retry_at
                    else (decisions.get(key) or _explain(task, frame, row, cycle, period, issues)),
                )
                self.store.record_change(tx, key, period.planned, now, row, result[key])
            self.store.watch(tx, now, self.policy.mode, asdict(self.policy), result)
            if self.pruned != now.date():
                self.store.prune(tx, now)
                self.pruned = now.date()
        return result
