"""Manual backfills are finite, immutable plans. Windows remains the scheduler."""
from hashlib import sha256
import json
import re
import threading
import time

from ..overview import now_bj
from .catalog import ADS, CATALOG, Problem, validate
from .native import _pairs, _text, outcome, single
from .store import BUSY, unfinished


def _dispatch(work):
    threading.Thread(target=work, name="operator-repair", daemon=True).start()


def _owner(user, session):
    if not user or not session:
        raise Problem("请重新登录。", 403)
    return sha256(json.dumps([user, session]).encode()).hexdigest()


def _id(value):
    if type(value) is not str or not re.fullmatch("[a-f0-9]{32}", value):
        raise Problem("请核对预览或作业编号。", 422)
    return value


def _checked(selection, reply):
    """Reject missing, duplicate, extra or unbound work, even from an old child."""
    if not isinstance(reply["items"], list) or not isinstance(reply["disclosure"], list):
        raise ValueError()
    if len(reply["disclosure"]) > 48:
        raise ValueError()
    lines = [_text(line, 640) for line in reply["disclosure"]]
    items = []
    for row in reply["items"]:
        if row["state"] not in ("ready", "skip", "blocked"):
            raise ValueError()
        item = dict(date=row["date"], content=row["content"], state=row["state"], note=_text(row["note"]))
        if item["state"] == "ready":
            if not lines or not re.fullmatch("[0-9a-f]{64}", row["digest"]):
                raise ValueError()
            item["digest"] = row["digest"]
        items.append(item)
    if [(i["date"], i["content"]) for i in items] != _pairs(selection):
        raise ValueError()
    return items, lines


class Repairs:
    def __init__(self, ledger, invoke, guard, *, clock=now_bj, dispatch=_dispatch, pause=time.sleep):
        self.ledger, self.invoke, self.guard = ledger, invoke, guard
        self.clock, self.dispatch, self.pause = clock, dispatch, pause

    def history(self, user=None, session=None):
        self.ledger.recover(self.clock())
        return self.ledger.history(_owner(user, session) if user and session else None)

    def preview(self, user, session, selection):
        owner, now = _owner(user, session), self.clock()
        selection = validate(selection, now)
        self.ledger.recover(now)
        try:
            items, lines = _checked(selection, self.invoke("preview", selection))
        except Problem:
            raise
        except Exception:
            raise Problem("无法核验项目预览，请检查数据源和执行器。", 503) from None
        ready, skipped, blocked = [sum(row["state"] == s for row in items) for s in ("ready", "skip", "blocked")]
        plan_id = expires = None
        if blocked:
            reason = "含有无法核验的内容。请排除受阻项后重新预览。"
        elif not ready:
            reason = "所选范围没有可补内容。"
        else:
            reason = BUSY if self.ledger.busy() else self.guard(selection["key"], self.clock())
            if not reason:
                plan_id, expires = self.ledger.save(owner, selection, items, lines, self.clock())
        return dict(selection=selection, disclosure=lines, ready=ready, skipped=skipped, blocked=blocked,
                    can_execute=bool(plan_id), plan_id=plan_id, expires_at=expires, reason=reason or "",
                    items=[{k: v for k, v in item.items() if k != "digest"} for item in items])

    def confirm(self, user, session, plan_id, phrase):
        owner, plan_id = _owner(user, session), _id(plan_id)
        if phrase != "Confirm":
            raise Problem("请输入完整的 Confirm。", 422)
        selection, replay = self.ledger.inspect(plan_id, owner, self.clock())
        if replay:
            return replay
        validate(selection, self.clock())
        self.ledger.recover(self.clock())
        reason = self.guard(selection["key"], self.clock())
        if reason:
            # A second click may race the first job's process launch.
            _, replay = self.ledger.inspect(plan_id, owner, self.clock())
            if replay:
                return replay
            raise Problem(reason)
        record, created = self.ledger.confirm(plan_id, owner, self.clock())
        if created:
            run_id = record["run_id"]
            try:
                self.dispatch(lambda: self._worker(run_id))
            except Exception:
                self.ledger.interrupted(run_id, self.clock())
                raise Problem("作业未能正常启动，请查看记录。", 503) from None
        return record

    def cancel(self, user, session, run_id):
        return self.ledger.cancel(_id(run_id), _owner(user, session), self.clock())

    def _worker(self, run_id):
        try:
            self._steps(run_id)
        except Exception:
            self.ledger.interrupted(run_id, self.clock())

    def _steps(self, run_id):
        selection, items, _ = self.ledger.current(run_id)
        key = selection["key"]
        batch = set()

        def save(status, note, *, start=False):
            return self.ledger.progress(run_id, status, items, note, self.clock(), start=start)

        def stop(status, note):
            unfinished(items, note)
            save(status, note)

        def cancelled():
            return self.ledger.current(run_id)[2]

        for item in items:
            if item["state"] != "ready":
                continue
            day, content = item["date"], item["content"]
            if CATALOG[key].project == ADS and day not in batch and len(batch) >= 2:
                save("waiting", "已执行两个广告业务日，间隔 5 分钟后继续。")
                for _ in range(60):
                    if cancelled():
                        break
                    self.pause(5)
                batch.clear()
            if cancelled():
                return stop("cancelled", "已取消剩余内容，已执行的操作保留。")
            step = single(selection, day, content)
            validate(step, self.clock())
            reason = self.guard(key, self.clock())
            if reason:
                return stop("needs_review", reason)
            old_note = item["note"]
            item.update(state="running", note="正在复核可补范围并执行。")
            if not save("running", "正在按确认范围逐项处理。", start=True):
                item.update(state="ready", note=old_note)
                return stop("cancelled", "已取消剩余内容，已执行的操作保留。")
            result = outcome(self.invoke("execute", step, expected=item["digest"], run_id=run_id))
            item.update(result)
            if result["state"] in ("needs_review", "failed"):
                partial = result["state"] == "failed" and any(i["state"] == "succeeded" for i in items)
                return stop("partial" if partial else result["state"], result["note"])
            batch.add(day)
            save("running", "已完成当前项核验。")
        save("succeeded", "所选内容已核验，完整项已跳过。")
