"""Amazon-only influencer repair, using the native MySQL lock and row-version checks."""

from collections import defaultdict
from time import monotonic, sleep

from backend.biz.influencers.contracts import AMAZON_US
from backend.biz.influencers.order_sync import extract_order_fields, needed_groups, valid_order_id
from backend.infrastructure.database.influencer_order_sync import OrderSyncRepository
from backend.infrastructure.influencers.order_times import VerifiedOrderTimes
from backend.shared.exceptions import ExternalApiError

from .selling import DISCLOSURE, digest, item, local_path, result


_CACHE = "outputs/influencer-20261007/verified_order_times.json"
_FIELDS = {"order_time": ("order_time_at_utc",), "logistics": ("carrier", "tracking_number")}


def _products(project):
    from backend.infrastructure.product_catalog import ProductCatalogReader
    from backend.shared.database import build_engine, build_session_factory

    engine = build_engine(project.settings.for_database("products_db"))
    project.stack.callback(engine.dispose)
    return ProductCatalogReader(build_session_factory(engine))


def _targets(rows, content, catalog):
    group = 0 if content == "order_time" else 1
    candidates = [row for row in rows if row["platform"] == AMAZON_US and row["deleted_at_utc"] is None
                  and needed_groups(row)[group]]
    valid = [row for row in candidates if valid_order_id(row["platform_order_id"])]
    products = catalog.lookup({r["asin"] for r in valid if r["asin"]}) if catalog and valid else {}
    grouped = defaultdict(list)
    identities = []
    for row in valid:
        sku = None
        if content == "logistics":
            product = products.get(row["asin"])
            if not product or not product.sku or not product.sku.strip():
                continue
            sku = product.sku
        order = row["platform_order_id"]
        grouped[order].append((row, sku))
        # A sibling step changes version and the unselected fields. Only bind eligible
        # targets, then pass the freshly read version to the native locked compare-and-set.
        identities.append((row["id"], order, row["asin"], sku))
    count = len(identities)
    label = "订单时间" if content == "order_time" else "成组物流"
    note = f"{label}可补 {count} 条，涉及 {len(grouped)} 个唯一订单。"
    if count < len(candidates):
        note += f"另有 {len(candidates) - count} 条单号或商品映射无效，已跳过。"
    return item("", content, "ready" if count else "skip", note), digest(sorted(identities)), grouped


def preview(project, contents):
    rows = OrderSyncRepository(project.engine).candidates()
    items, evidence = [], {}
    disclosure = [*DISCLOSURE,
        "只对未删除的 Amazon US 记录按有效 CONSUMER- 数字单号查询 getFulfillmentOrder。"
        "GET /fba/outbound/2020-07-01/fulfillmentOrders/{sellerFulfillmentOrderId}，"
        "无 query、无 body，不传 marketplace 参数。每项每个唯一单号最多一次，不重试。"
        "两项均选择时同一单号最多查询两次。单项持锁 20 分钟后不再发起新查询，已补记录会保留。",
        "可能返回订单、SKU、配送、金额、买家姓名、地址及电话等 PII。原始响应仅在内存处理，不落盘。"
        "不另查库存、财务、买家或送达接口，不改亚马逊订单，不调用 TikTok。",
        "仅补本地 amazon_center.influencer_records 选中的空字段，同时维护 version 和 updated_at_utc。"
        "门户仅记录范围、汇总计数和执行结果。"]
    for code in contents:
        if code == "order_time":
            local_path(project.root, _CACHE)
            disclosure.append("订单时间为空才用 receivedDate 填写 order_time_at_utc，"
                              "仅合并本次核实的订单时间到项目本地可信时间文件 verified_order_times.json。")
        else:
            disclosure.append("只读 products_db.products_info 核对 SKU。承运商和追踪单号都为空且包裹匹配明确，"
                              "才成组填写 carrier、tracking_number，已有任一值就跳过整组。")
        entry, evidence[code], _ = _targets(rows, code, _products(project) if code == "logistics" else None)
        items.append(entry)
    return {"items": items, "binding": evidence, "disclosure": disclosure}


def _verify(project, written, content):
    """Read back the actual committed fields, not just the native return count."""
    from sqlalchemy import select
    from backend.infrastructure.database.influencer_models import InfluencerRecordModel as Record

    if not written:
        return False
    fields = [getattr(Record, key) for key in _FIELDS[content]]
    query = select(Record.id, Record.platform_order_id, Record.asin, *fields).where(
        Record.id.in_(written), Record.platform == AMAZON_US, Record.deleted_at_utc.is_(None))
    with project.sessions() as session:
        actual = {key: tuple(values) for key, *values in session.execute(query)}
    return actual == written


def _consistent_time(project, order, stamp):
    # Mirror the native verified_times conflict check, scoped to this order only.
    from sqlalchemy import select
    from backend.infrastructure.database.influencer_models import InfluencerRecordModel as Record

    conflict = select(Record.id).where(Record.platform_order_id == order, Record.platform == AMAZON_US,
        Record.deleted_at_utc.is_(None), Record.order_time_at_utc != stamp).limit(1)
    with project.sessions() as session:
        return session.scalar(conflict) is None


def _fill(project, repository, catalog, content, grouped, deadline):
    import httpx
    from backend.infrastructure.amazon_sp_api.common.auth import LwaTokenProvider
    from backend.infrastructure.amazon_sp_api.fulfillment_outbound.client import FulfillmentOutboundClient

    cache = local_path(project.root, _CACHE) if content == "order_time" else None
    known = VerifiedOrderTimes.from_file(cache) if cache else None
    sp = project.remote_settings()
    http = project.stack.enter_context(httpx.Client(follow_redirects=False))
    client = FulfillmentOutboundClient(sp, LwaTokenProvider(sp, http), http)
    written = {}
    expected = sum(map(len, grouped.values()))
    protected = False
    for index, (order, rows) in enumerate(grouped.items()):
        if index:
            sleep(0.6)
        # A single response can take 90s. Leave room for it and verification
        # within the 30-minute reservation for the fixed Windows schedule.
        if monotonic() >= deadline:
            protected = True
            break
        project.started = True
        try:
            response = client.get_order(order)
            products = catalog.lookup({row["asin"] for row, _ in rows}) if catalog else {}
            for row, sku in rows:
                if catalog and getattr(products.get(row["asin"]), "sku", None) != sku:
                    continue
                fields = extract_order_fields(order, response, sku)
                wanted = {key: fields.get(key) for key in _FIELDS[content]}
                if not all(wanted.values()):
                    continue
                if known:
                    stamp = wanted["order_time_at_utc"]
                    if known.lookup(order) not in (None, stamp) or not _consistent_time(project, order, stamp):
                        continue
                if repository.apply(row, wanted) == wanted:
                    written[row["id"]] = (order, row["asin"], *wanted.values())
            del response
        except (ExternalApiError, ValueError):
            # Do not log an exception, the response, the order number or the record key.
            continue

    if protected and not written:
        return result("needs_review", "已到定时任务保护时限，未再查询后续订单，请稍后重新预览。")
    if not _verify(project, written, content):
        return result("needs_review", "未取得可写数据或未通过写入复核，请检查接口结果和并发更改。")
    if cache:
        from scripts.sync_influencer_orders import merge_verified_times

        times = {order: stamp.isoformat() for order, _, stamp in written.values()}
        merge_verified_times(local_path(project.root, _CACHE), times)
    note = f"已核实写入 {len(written)} 条，计划 {expected} 条。"
    if protected:
        return result("needs_review", note + "已到定时任务保护时限，停止后续查询，请稍后重新预览。")
    if len(written) != expected:
        return result("needs_review", note + "部分字段未返回、映射不明确或记录已改变。")
    return result("succeeded", note)


def execute(project, content, binding):
    deadline = monotonic() + 20 * 60
    repository = OrderSyncRepository(project.engine)
    with repository.locked():
        catalog = _products(project) if content == "logistics" else None
        entry, evidence, grouped = _targets(repository.candidates(), content, catalog)
        if binding != {content: evidence}:
            return result("failed", "锁内复核发现可补范围或商品映射已改变，请重新预览。")
        if entry["state"] == "skip":
            return result("skipped", "当前没有符合条件的空字段。")
        return _fill(project, repository, catalog, content, grouped, deadline)
