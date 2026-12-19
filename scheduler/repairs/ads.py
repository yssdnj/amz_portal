"""Fixed Ads adapters, loaded only inside the Ads interpreter."""
from contextlib import nullcontext
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo


_ZONES = {"US": "America/Los_Angeles", "UK": "Europe/London"}
_TASKS = {f"ads-{p.lower()}-{c.lower()}": (p, c) for p in ("SP", "SB") for c in _ZONES}
_LAYERS = {
    "campaigns": "广告活动", "campaign_placements": "广告位", "ad_groups": "广告组",
    "advertised_products": "推广商品", "ads": "广告素材", "targeting": "投放",
    "search_terms": "搜索词", "purchased_products": "购买商品", "history": "变更历史",
}
_REASONS = {
    "CREATE_WINDOW_UNAVAILABLE": "超过可新建日报的日期范围",
    "HISTORY_WINDOW_UNAVAILABLE": "超过可查询变更历史的日期范围",
    "RECONCILE_JOB": "报告创建结果不明或任务失败，须先核对原报告",
    "STAGE_RUNNING": "同步阶段仍在运行",
    "COUNT_CONFLICT": "源行数、保存行数与实存行数不一致",
    "UNCOORDINATED_ROWS": "已有明细缺少对应的报告任务",
    "UNCOORDINATED_MANIFEST": "本地已有记录，无法证明可安全新建",
    "MANIFEST_IDENTITY_CONFLICT": "清单所列请求与预期身份、日期或报告规格冲突",
    "MANIFEST_SCOPE_INVALID": "清单的账户、日期或状态无法核实",
    "DUPLICATE_REPORT_ID": "不同日期或层级出现相同报告 ID",
    "ROW_IDENTITY_CONFLICT": "已存明细与报告身份不符",
    "REPORT_ID_CONFLICT": "原报告 ID 与本地记录不符",
    "ATTEMPT_CONFLICT": "报告任务与尝试记录不一致",
    "REQUEST_CONFLICT": "请求与账户、日期或报告规格不符",
    "HISTORY_IDENTITY_CONFLICT": "已存事件与变更历史核验凭据不符",
    "UNSAFE_QUERY_PLAN": "本地核验无法使用受限索引查询",
    "INSPECTION_UNAVAILABLE": "无法读取本地广告数据",
}
_UNKNOWN = "广告项目或本地核验证据不可用，请先复查"
_BUSY = "该广告同步正在运行或有报告正在创建，请稍后重新预览"


def _validate(selection, now, *, single=False):
    if not (type(selection) is dict and set(selection) == {"key", "country", "dates", "contents", "budget"}
            and type(selection["key"]) is str and selection["key"] in _TASKS
            and selection["country"] == _TASKS[selection["key"]][1]
            and type(selection["budget"]) is int and selection["budget"] == 0
            and isinstance(now, datetime) and now.utcoffset() is not None):
        raise ValueError("广告任务或站点无效")
    dates, contents = selection["dates"], selection["contents"]
    if not (type(dates) is list and 1 <= len(dates) <= 31 and all(type(d) is str for d in dates)
            and dates == sorted(set(dates)) and type(contents) is list
            and contents in (["reports"], ["history"], ["history", "reports"])
            and (not single or len(dates) == len(contents) == 1)):
        raise ValueError("广告日期或补拉内容无效")
    today = now.astimezone(ZoneInfo(_ZONES[selection["country"]])).date()
    try:
        days = [date.fromisoformat(day) for day in dates]
    except ValueError:
        raise ValueError("日期格式无效") from None
    if [d.isoformat() for d in days] != dates or days[-1] >= today or (days[-1] - days[0]).days >= 31:
        raise ValueError("仅限已结束的站点业务日，跨度最多 31 天")


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, allow_nan=False).encode()).hexdigest()


def _disclosure(selection, items, creates):
    ready = [item for item in items if item["state"] == "ready"]
    if not ready:
        return []
    product, country = _TASKS[selection["key"]]
    regions = "北美、欧洲和远东" if product == "SB" else "北美" if country == "US" else "欧洲"
    notes = [
        f"确认后通过广告项目访问 Amazon Ads 生产接口，限 {country} 站 {product} 所选日期和可补阶段。"
        "不修改广告、广告组合或设置，不发送通知，不使用选品积分。",
        f"按需 POST /auth/o2/token 刷新授权，GET /v2/profiles 查询{regions}账户，核对预设账户和站点。"
        "凭证仅在广告项目使用。阶段状态、计数及核验凭据保存在本地广告库和项目清单中。",
    ]
    if any(i["content"] == "reports" for i in ready):
        if creates:
            notes.append("仅对下列日期明确标为新建的层级 POST /reporting/reports。"
                         "每层按固定报表规格、同一开始和结束日期申请一次，不重试创建。")
        notes.append("已有报告复用原 ID。按需 GET /reporting/reports/{reportId} 查询状态并下载报告，"
                     "在本地保存报告任务、尝试记录和首次导入的明细。已有明细不覆盖。")
    if any(i["content"] == "history" for i in ready):
        size = 200 if product == "SP" else 100
        notes.append(f"POST /history 按所选日期的 UTC 日界分页读取账户变更，每页最多 {size} 条，"
                     "最多 201 页和 10000 个事件。变更内容和操作者信息保存在本地广告变更表，"
                     "仅补缺失事件，归属不明或原事件有冲突时停止。")
    return notes


def _pack(selection, rows, *, creates=False):
    """Use only the selected stage's evidence, independent of the other stage's progress."""
    items, binding = [], []
    for day, op, state, note, entry in rows:
        item = dict(date=day, content=op, state=state, note=note)
        items.append(item)
        if not entry:
            # Non-executable rows cannot receive an Ads stage commitment.
            fingerprint = _digest([selection["key"], item])
            entry = dict(fingerprint=fingerprint, scope_fingerprint=fingerprint)
        binding.append(dict(date=day, content=op, fingerprint=entry["fingerprint"],
                            scope_fingerprint=entry["scope_fingerprint"]))
    return dict(items=items, disclosure=_disclosure(selection, items, creates), binding={"items": binding})


def _blocked(selection, note):
    return _pack(selection, [(day, op, "blocked", note, None)
                             for day in selection["dates"] for op in selection["contents"]])


def _reason(layers):
    for layer in layers:
        if layer["state"] not in ("partial", "complete", "missing") or layer.get("error_codes"):
            reason = next((_REASONS[c] for c in layer.get("error_codes", ()) if c in _REASONS), _UNKNOWN)
            return _LAYERS[layer["key"]] + "，" + reason
    return None


def _note(op, layers):
    if op == "history":
        layer, = layers
        if layer["state"] == "complete":
            return "变更历史的分页、事件身份和入库计数已核验"
        counts = layer["counts"]
        if layer["state"] == "partial" and counts["source"] == counts["saved"] == counts["durable"]:
            observed = "源记录、保存和实存均为 0 行" if counts["source"] == 0 else "已有记录的三项计数相符"
            return observed + "，仍缺完整分页和事件集合的核验凭据。确认后重新读取当日分页，仅补缺失事件。"
        return "重新核对当日完整事件分页，仅补缺失变更并核验入库结果"
    actions = {"complete": "完整", "partial": "复用原 ID", "missing": "新建"}
    return "，".join(_LAYERS[layer["key"]] + " " + actions[layer["state"]] for layer in layers)


def _readonly_config(ex, root):
    """Only this read-only input can have an exact mirror in another local checkout."""
    config = ex.safe_path(root / "config") / "database.json"
    if not config.is_file() or config.stat().st_nlink == 1:
        return ex.safe_path(config)
    ex.require(not config.is_symlink() and config.resolve() == config)
    shared = 1
    for index, folder in enumerate(ex.safe_path(root / ".worktrees").iterdir()):
        ex.require(index < 64)
        candidate = ex.safe_path(folder / "config") / config.name
        if candidate.is_file() and not candidate.is_symlink() and candidate.samefile(config):
            shared += 1
    ex.require(shared == config.stat().st_nlink)
    return config


class _Ads:
    def __init__(self, selection, root, now):
        from amazon_ads_api.business.portal_backfill import execution, inventory, windows
        from scripts import sb_local_sync, sp_local_sync

        self.ex, self.inventory = execution, inventory
        self.product, self.country = _TASKS[selection["key"]]
        self.cli = sp_local_sync if self.product == "SP" else sb_local_sync
        self.profile = execution.PROFILES[self.country]
        self.task = dict(key=selection["key"], product=self.product, country=self.country, profile_id=self.profile)
        self.dates = tuple(selection["dates"])
        self.keys = execution.keys_for(self.product)
        execution.require(root == root.resolve() == execution.ROOT == self.cli.PROJECT_DIR
                          and len(set(self.keys)) == 6 and _ZONES == windows.ZONES)
        self.reports = execution.safe_path(root / "data" / "reports")
        self.base = self.reports / ("sp_local" if self.product == "SP" else "sb_daily")
        self.lock = (self.reports / ".sp_local_sync.lock" if self.product == "SP"
                     else self.base / ".sb_local_sync.lock")
        config = _readonly_config(execution, root)
        self.factory = (self.cli.local_connection_factory(config) if self.product == "SP" else
                        self.cli.local_connection_factory(config, guarded=True))
        self.options = dict(connection_factory=self.factory, reports_root=self.reports,
                            windows=windows.VERIFIED_WINDOWS, now_utc=now.astimezone(timezone.utc))

    def _busy(self):
        # The Windows locks deny reading byte zero. Do not acquire or create them during preview.
        try:
            with self.lock.open("rb") as handle:
                handle.read(1)
        except FileNotFoundError:
            pass
        except OSError:
            return True
        return self.inventory.profile_has_creating(self.task, connection_factory=self.factory) is not False

    def _check_artifacts(self):
        # Check only names the native reader or writer can use. A hard link may
        # resolve inside the project while actually sharing an unrelated file.
        safe = self.ex.safe_path
        for day in self.dates:
            directory = safe(self.base / self.country / self.profile / day)
            folders = [directory] if self.product == "SP" else [directory, safe(self.base / day)]
            names = (["manifest", "history_manifest", "reports_manifest"] if self.product == "SP" else
                     ["manifest", "capability-probe"])
            for folder in folders:
                if not folder.exists():
                    continue
                for name in names:
                    safe(folder / (name + ".json"))
                    self.ex.require(not safe(folder / (name + ".json.tmp")).exists())
            if not directory.exists():
                continue
            proof = safe(directory / "portal-evidence-v1")
            if proof.exists():
                for key in (*self.keys, "history"):
                    safe(proof / (key + ".json"))
            if self.product == "SP":
                parent = safe(directory / day.replace("-", "") / self.country / self.profile)
                if parent.exists():
                    for key in self.keys:
                        for name in ("rows.json", "status.json", "error.json"):
                            safe(parent / key / name)

    def _check_permissions(self, preview, plan):
        queued = {(d, step["operation"]) for step in preview["steps"] if step["state"] == "queued"
                  for d in step["dates"]}
        self.ex.require(queued == {(e["date"], e["operation"]) for e in plan["entries"]})
        if not queued:
            self.ex.require(not preview["private_scope"]["creation_permissions"])
            return
        rows, permits = self.ex.identities(preview["private_scope"], self.task, self.dates)
        self.ex.require(len(rows) == len(self.dates) * len(self.keys))
        states = {(d["date"], layer["key"]): layer["state"]
                  for d in preview["days"] for layer in d["evidence"]}
        for h, row in rows.items():
            missing = states[row["date"], row["report_key"]] == "missing"
            self.ex.require((h in permits) == missing == ("report_id" not in row))

    def _committed(self):
        self._check_artifacts()
        bundle = self.ex.inspect_committed_scope(self.task, self.dates, **self.options)
        preview, plan = bundle["preview"], bundle["stage_plan"]
        self.ex.require(self.ex.stage_plan_digest(self.task["key"], plan) == bundle["plan_digest"]
                        and plan["inventory_digest"] == preview["scope_digest"]
                        and preview["task_key"] == self.task["key"] and preview["protocol"] == 1
                        and tuple(d["date"] for d in preview["days"]) == self.dates)
        self._check_permissions(preview, plan)
        return bundle

    def _eligibility(self, day, op, layers, reader):
        # Native execution rejects failed imports and History checkpoints. Surface those
        # refusals now without constructing clients, entering a lock or opening a writer.
        directory = self.base / self.country / self.profile / day
        if self.product == "SB":
            if self.ex.safe_path(self.base / day / "manifest.json").exists():
                return "存在共用的 SB 日清单，请先复查站点归属"
            if op == "history" and any(self.ex.safe_path(folder / name).exists()
                    for folder in (directory, self.base / day)
                    for name in ("history-checkpoint.json", "history-checkpoint.json.tmp")):
                return "存在未处理的历史分页进度，请先复查"
        if all(layer["state"] == "missing" for layer in layers):
            return None
        if op == "history":
            counts = layers[0]["counts"]
            limit = self.ex.retry_policy(self.product, op)["max_event_ids"]
            if counts["source"] != counts["saved"] or max(counts["durable"], counts["source"] or 0) > limit:
                return "变更历史源行数与保存行数不符，或已超过事件核验上限"
            status = reader.stage(self.profile, day, op).get("status")
            if status == "FAILED":
                return "变更历史上次执行失败，广告项目禁止直接重跑该阶段，请先核对原任务记录。"
            if status == "RUNNING":
                return "变更历史仍在运行，请稍后重新预览。"
            return None
        for layer in layers:
            if layer["state"] != "partial":
                continue
            key = layer["key"]
            expected = self.ex.expected_report(self.product, self.profile, self.country, day, key)
            job, _, counts = reader.report(expected)
            if job and job["import_status"] == "IMPORTED":
                if (self.ex.count(job["source_row_count"]) and job["source_row_count"]
                        == job["saved_row_count"] == counts["durable"] == counts["matching"]):
                    continue
            elif job and job["import_status"] == "PENDING" and counts["durable"] == 0:
                continue
            return _LAYERS[key] + "导入状态或行数不符，不能覆盖已有明细"
        return None

    def inspect(self, selection):
        try:
            self.ex.safe_path(self.lock)
        except (OSError, ValueError):
            return _blocked(selection, "广告项目锁正在被同步或路径异常，请等待原任务结束后再核对。"), None
        if self._busy():
            return _blocked(selection, _BUSY), None
        bundle = self._committed()
        partial = any(v["state"] == "partial" for d in bundle["preview"]["days"] for v in d["evidence"])
        snapshot = self.inventory._snapshot(self.factory, self.product) if partial else nullcontext()
        with snapshot as reader:
            return self._plan(selection, bundle, reader), bundle

    def _plan(self, selection, bundle, reader):
        data = bundle["preview"]
        entries = {(v["date"], v["operation"]): v for v in bundle["stage_plan"]["entries"]}
        rows, creates = [], False
        for summary in data["days"]:
            day, evidence = summary["date"], summary["evidence"]
            self.ex.require(len(evidence) == 7 and {v["key"] for v in evidence} == {*self.keys, "history"})
            for op in selection["contents"]:
                layers = [v for v in evidence if (v["key"] == "history") == (op == "history")]
                reason = _reason(layers)
                if not reason and all(v["state"] == "complete" for v in layers) and not data["error_codes"]:
                    rows.append((day, op, "skip", _note(op, layers), None))
                    continue
                # The project revokes *all* creation permissions on a conflicting batch.
                entry = entries.get((day, op))
                if not reason and (conflict := _reason(evidence)):
                    other, selected = ("日报", "变更历史") if op == "history" else ("变更历史", "日报")
                    reason = f"同日{other}未通过核验，广告项目未授权单独补拉{selected}。{conflict}"
                if not reason and (not entry or data["error_codes"]):
                    reason = "本批存在冲突，未取得项目阶段授权，请先核对后重新预览"
                if not reason:
                    reason = self._eligibility(day, op, layers, reader)
                if reason:
                    rows.append((day, op, "blocked", reason, None))
                else:
                    rows.append((day, op, "ready", _note(op, layers), entry))
                    if op == "reports" and any(v["state"] == "missing" for v in layers):
                        creates = True
        return _pack(selection, rows, creates=creates)

    def run(self, op, bundle):
        self.ex.safe_path(self.lock)
        # The route has already verified the administrator's exact confirmation.
        # History never inherits an ID or a creation right from the report inventory.
        scope = bundle["preview"]["private_scope"] if op == "reports" else {
            "identities": [], "creation_permissions": [],
        }
        request = dict(protocol=1, task_key=self.task["key"], operation=op, dates=list(self.dates),
                       run_id=str(uuid4()), confirm="Confirm", private_scope=scope,
                       stage_plan=bundle["stage_plan"], expected_digest=bundle["plan_digest"])
        verified = None

        def inspect(task, dates, *, operation, now_utc):
            nonlocal verified
            self.ex.require(task == self.task and dates == self.dates and now_utc == self.options["now_utc"])
            if operation == "idle":
                # execute_plan owns the native lock at this point.
                return self.inventory.profile_has_creating(task, connection_factory=self.factory) is False
            if operation == "committed":
                return self._committed()
            self.ex.require(operation == op)
            verified = self.inventory.verify_stage(task, dates, operation=op, **self.options)
            return verified

        result = self.ex.execute_step(request, inspector=inspect, native_executor=self.cli.execute_plan,
                                      now_utc=self.options["now_utc"])
        self.ex.require(verified is not None and not result["error_codes"] and not verified["error_codes"]
                        and result["task_key"] == self.task["key"] and result["scope_digest"] == bundle["plan_digest"]
                        and result["steps"] == verified["steps"] == [
                            dict(operation=op, dates=list(self.dates), state="succeeded")]
                        and result["days"] == verified["days"]
                        and result["private_scope"] == verified["private_scope"])
        for layer in verified["days"][0]["evidence"]:
            counts = layer["counts"]
            self.ex.require(layer["state"] == "complete" and self.ex.count(counts["source"])
                            and counts["source"] == counts["saved"] == counts["durable"]
                            and (op == "history" or counts["matching"] == counts["source"]))


def preview(selection: dict, root: Path, now: datetime) -> dict:
    _validate(selection, now)
    try:
        return _Ads(selection, root, now).inspect(selection)[0]
    except Exception:
        return _blocked(selection, _UNKNOWN)


def execute(selection: dict, root: Path, now: datetime, binding: dict) -> dict:
    _validate(selection, now, single=True)
    try:
        ads = _Ads(selection, root, now)
        plan, bundle = ads.inspect(selection)
        item, = plan["items"]
        if item["state"] == "skip":
            return dict(state="skipped", note="本项已通过项目核验，已跳过")
        if item["state"] != "ready":
            return dict(state="failed", note=item["note"])
        if binding != plan["binding"]:
            return dict(state="failed", note="站点、日期、阶段或权限已变化，请重新预览")
    except Exception:
        return dict(state="failed", note=_UNKNOWN)
    op, = selection["contents"]
    try:
        ads.run(op, bundle)
    except Exception:
        return dict(state="needs_review", note="项目锁、执行范围或入库结果未通过核验，请先核实，勿重复创建报告")
    return dict(state="succeeded", note=("六层日报的报告身份、源行数、保存行数和实存行数均已核验" if op == "reports"
                                         else "变更历史的分页、事件身份和实存行数均已核验"))
