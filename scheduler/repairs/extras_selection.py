"""Run one bounded, missing-only weekly collection. No issue, model or sourcing step."""
from contextlib import contextmanager
from datetime import timezone, timedelta
import json
from time import monotonic

import requests
from sqlalchemy import select

from .catalog import selection_protected

from selection import config, db
from selection.sources import mcp_client
from selection.weekly import fetch, schema, week
from selection.weekly.parse import parse_products
from selection.weekly.scope import DOGS_ID, dogs_leaf_scope

from .extras import Check, fingerprint, require

BJ = timezone(timedelta(hours=8))
PRICE = 10


@contextmanager
def _project(scope):
    require(config.PROJECT_ROOT == scope.root)
    settings = config.load_settings()
    require(settings.root == scope.root and fetch.SITE == "US" and fetch.NODE_COST == PRICE
            and fetch.PRODUCT_TOOL == "category_products" and settings.mcp_amazon_url.startswith("https://")
            and type(settings.credit_floor) is int and settings.credit_floor >= 0
            and (settings.weekly_budget is None or type(settings.weekly_budget) is int and settings.weekly_budget >= 0))
    engine = db.make_engine(settings)
    try:
        yield engine, settings, week.iso_week(scope.now.astimezone(BJ).date())
    finally:
        engine.dispose()


def _check(scope, engine, settings, period):
    with engine.connect() as conn:
        # The project would mark a prior running weekly batch as interrupted.
        # Do not let a manual repair perform recovery on behalf of Windows.
        running = conn.scalar(select(db.fetch_batch.c.id).where(
            db.fetch_batch.c.scope.like("weekly:%"), db.fetch_batch.c.status == "running").limit(1))
        if running is not None:
            return Check("blocked", "已有周抓取进行中或未正常结束，请先核对原批次。"), []
        nodes = dogs_leaf_scope(conn, settings.dogs_exclude)
        require(nodes and DOGS_ID not in nodes and all(n.isascii() and n.isdigit() for n in nodes))
        completed = fetch.completed_nodes(conn, period)
        missing = [node for node in nodes if node not in completed]
        if not missing:
            return Check("skip", f"{period} 共 {len(nodes)} 个类目，均有有效结果或已记录无数据。"), []
        snapshots = conn.scalar(select(schema.product_snapshot.c.node_id).where(
            schema.product_snapshot.c.week == period, schema.product_snapshot.c.node_id.in_(missing)).limit(1))
        old_ok = conn.scalar(select(db.fetch_item.c.node_id).join(
            db.fetch_batch, db.fetch_item.c.batch_id == db.fetch_batch.c.id).where(
            db.fetch_batch.c.scope == f"weekly:{period}", db.fetch_item.c.node_id.in_(missing),
            db.fetch_item.c.tool == fetch.PRODUCT_TOOL, db.fetch_item.c.status == "ok").limit(1))
        if snapshots or old_ok:
            return Check("blocked", "存在快照与原成功记录不一致的类目，请核实后再补拉。"), []
        previous = conn.scalar(select(db.fetch_batch.c.credits_end).where(
            db.fetch_batch.c.scope.like("weekly:%"), db.fetch_batch.c.credits_end.is_not(None)
        ).order_by(db.fetch_batch.c.id.desc()).limit(1))

    estimate = len(missing) * PRICE
    limit = scope.budget if settings.weekly_budget is None else min(scope.budget, settings.weekly_budget)
    if estimate > limit:
        return Check("blocked", f"{period} 缺 {len(missing)} 个类目，预计 {estimate} 点，超过有效上限 {limit} 点。"), []
    target = [settings.db[k] for k in ("host", "port", "database")]
    digest = fingerprint(period, nodes, missing, scope.budget, target, settings.credit_floor,
                         settings.weekly_budget, settings.mcp_amazon_url)
    last = f"上次周抓取记录余额为 {previous} 点。" if type(previous) is int else "暂无已记录的周抓取余额。"
    return Check("ready", f"{period} 美国站 Dogs 共 {len(nodes)} 个类目，补 {len(missing)} 个，预计 {estimate} 点。",
                 digest, (
                     f"仅请求 Sorftime category_products，amz_site=US，限本周缺失的 Dogs 底层类目，每个 {PRICE} 点，"
                     f"每个至多调用一次，有效上限 {limit} 点。",
                     f"{last}确认后用免费 common_usage_query 检查实时余额，保留至少 {settings.credit_floor} 点。"
                     "若首轮余额不足覆盖全部缺失项，不开始付费抓取。",
                     "只写入选品库内商品、周快照与抓取记录。不会生成或替换期刊，也不会调用推荐模型或 1688 搜货。",
                     "付费请求中断时可能已扣点。发现异常立即停止，已提交的快照保留，需核实后再操作。",
                 )), missing


def inspect(scope):
    with _project(scope) as (engine, settings, period):
        return _check(scope, engine, settings, period)[0]


class _Metered:
    """Constrain the original fetcher's client, including its usually retryable error paths."""

    def __init__(self, client, missing, floor, engine, period, started):
        self.started = started
        self.tick = monotonic()
        self.client = client
        self.allowed = list(missing)
        self.called = set()
        self.start = None
        self.floor = floor
        self.engine = engine
        self.period = period
        self.pending = None

    def _time_guard(self):
        now = self.started + timedelta(seconds=monotonic() - self.tick)
        if week.iso_week(now.date()) != self.period or selection_protected(now):
            raise _ReservedTime()

    def credits(self):
        if self.allowed:
            self._time_guard()
        # The project's next balance check is after its previous node's commit.
        # Verify the persisted ASIN set before allowing another paid request.
        if self.pending:
            node, expected = self.pending
            table = schema.product_snapshot.c
            with self.engine.connect() as conn:
                actual = set(conn.scalars(select(table.asin).where(
                    table.week == self.period, table.node_id == node)))
            require(actual == expected)
            self.pending = None
        try:
            balance = self.client.credits()
        except mcp_client.SorftimeCallError:
            raise RuntimeError("余额无法核实") from None
        require(type(balance) is int and balance >= 0)
        if self.start is None:
            self.start = balance
        require(self.start - balance == PRICE * len(self.called))
        return balance

    def call_tool(self, name, arguments):
        self._time_guard()
        node = arguments["node_id"]
        require(name == fetch.PRODUCT_TOOL and arguments == {"amz_site": "US", "node_id": node}
                and self.pending is None and self.allowed and self.allowed[0] == node and node not in self.called
                and self.start - (len(self.called) + 1) * PRICE >= self.floor)
        self.called.add(self.allowed.pop(0))
        try:
            raw = self.client.call_tool(name, arguments)
        except mcp_client.SorftimeCallError:
            # The default batch would continue to another paid node after this error.
            raise RuntimeError("本次查询是否扣费需核实") from None
        payload = json.loads(raw)
        rows = payload.get("data")
        products = parse_products(raw)
        require(isinstance(rows, list) and len(rows) == len(products)
                and not payload.get("error") and payload.get("success", True) is True
                and payload.get("code", 0) in (0, 200))
        self.pending = (node, {product.asin for product in products})
        return raw


def _verify(engine, period, batch_id, missing, start):
    with engine.connect() as conn:
        batch = conn.execute(select(db.fetch_batch).where(db.fetch_batch.c.id == batch_id)).one()
        require(batch.scope == f"weekly:{period}" and batch.mode == "missing" and batch.status == "done"
                and batch.nodes_total == batch.nodes_done == len(missing) and batch.nodes_failed == 0
                and batch.credits_start == start and batch.credits_end == start - len(missing) * PRICE)
        rows = conn.execute(select(db.fetch_item).where(db.fetch_item.c.batch_id == batch_id)).all()
        require(len(rows) == len(missing) and {r.node_id for r in rows} == set(missing)
                and all(r.tool == fetch.PRODUCT_TOOL and r.status in ("ok", "no_data") for r in rows))
        persisted = set(conn.scalars(select(schema.product_snapshot.c.node_id).where(
            schema.product_snapshot.c.week == period, schema.product_snapshot.c.batch_id == batch_id)))
        require(persisted == {r.node_id for r in rows if r.status == "ok"}
                and set(missing) <= fetch.completed_nodes(conn, period))


class _ReservedTime(RuntimeError):
    pass


def run(scope, digest):
    now = scope.now.astimezone(BJ)
    if selection_protected(now):
        return dict(state="failed", note="正处于换周或周刊定时任务保护期，未开始抓取。")
    try:
        with _project(scope) as (engine, settings, period), fetch.weekly_fetch_lock(engine):
            current, missing = _check(scope, engine, settings, period)
            if current.state == "skip":
                return dict(state="skipped", note=current.note)
            if current.state != "ready" or current.digest != digest:
                return dict(state="needs_review", note="周次、授权、预算或缺失范围已变化，未开始付费抓取。")
            total = len(missing) * PRICE
            with requests.Session() as session:
                session.max_redirects = 0
                client = mcp_client.McpClient(settings.mcp_amazon_url, session=session, retries=1)
                guarded = _Metered(client, missing, settings.credit_floor, engine, period, now)
                start = guarded.credits()
                if start - total < settings.credit_floor:
                    return dict(state="failed", note="实时余额不足以覆盖本次预算并保留积分下限，未开始付费抓取。")
                options = fetch.WeeklyFetchOptions(week=period, floor=settings.credit_floor, budget=total,
                                                   sleep_s=settings.fetch_sleep, mode="missing",
                                                   budget_start_balance=start)
                batch_id = fetch.run_locked_weekly_fetch(engine, guarded, missing, options, log=lambda _: None)
                _verify(engine, period, batch_id, missing, start)
                require(guarded.pending is None and not guarded.allowed and guarded.called == set(missing))
    except _ReservedTime:
        return dict(state="needs_review", note="已到换周保护期，未再请求后续节点。请先核对已完成项与积分。")
    except fetch.WeeklyFetchBusy:
        return dict(state="failed", note="原项目周抓取锁已占用，本次未开始抓取。")
    except Exception:
        return dict(state="needs_review", note="周抓取中断、计费或结果未通过核验。请先核对余额与批次，勿重复扣点。")
    return dict(state="succeeded", note=f"{period} 已核实 {len(missing)} 个类目，余额减少 {total} 点。未发布期刊。")
