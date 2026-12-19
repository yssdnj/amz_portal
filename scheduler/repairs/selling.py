"""SP-API provider for the fixed, isolated amazon_sp_api interpreter."""

from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import logging
from pathlib import Path


PROMOTIONS = "sp-api-promotions"
INFLUENCER = "sp-api-influencer-amazon"
BEIJING = timezone(timedelta(hours=8))
MARKET = "ATVPDKIKX0DER"
ACCOUNT = "primary-us-seller"
ENDPOINT = "https://sellingpartnerapi-na.amazon.com"
TOKEN_ENDPOINT = "https://api.amazon.com/auth/o2/token"
DISCLOSURE = (
    f"Amazon SP-API 生产环境，{ENDPOINT}，region NA，美国站 marketplace {MARKET}。"
    "仅本次管理员输入精确的 Confirm 后执行。",
    f"LWA 认证使用 POST {TOKEN_ENDPOINT}，无 query，表单 grant_type=refresh_token、"
    "refresh_token、client_id、client_secret。访问令牌仅保存在内存中，门户不接收凭据。",
)


def _validate(selection, now, *, single=False):
    if (not isinstance(selection, dict)
            or selection.keys() != {"key", "country", "dates", "contents", "budget"}
            or selection["country"] != "US"
            or type(selection["budget"]) is not int or selection["budget"] != 0
            or not isinstance(now, datetime) or now.utcoffset() is None):
        raise ValueError("补拉范围无效")
    contents = selection["contents"]
    if selection["key"] == PROMOTIONS:
        if contents == ["promotions"] and selection["dates"] == [now.astimezone(BEIJING).date().isoformat()]:
            return
    elif selection["key"] == INFLUENCER and selection["dates"] == []:
        if contents in (["order_time"], ["logistics"]) or not single and contents == ["logistics", "order_time"]:
            return
    raise ValueError("补拉范围无效")


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def result(state, note):
    return {"state": state, "note": note}


def item(day, content, state, note):
    return {"date": day, "content": content, "state": state, "note": note}


def local_path(root, relative):
    path = root / relative
    if path.resolve() != path.absolute():
        raise ValueError("项目路径无效")
    return path


class Project:
    """All business dependencies and credentials remain in the project process."""

    def __init__(self, root, now, stack):
        # A child handles just one operation. Prevent library loggers from publishing
        # SQL parameters, fulfillment URLs or temporary document signatures.
        stack.callback(logging.disable, logging.root.manager.disable)
        logging.disable(logging.CRITICAL)
        from backend.shared import config, database

        if root.resolve(strict=True) != config.PROJECT_ROOT or root.absolute() != root.resolve():
            raise ValueError("项目身份无效")
        local_path(root, "db_config.json")
        self.root = root
        self.now = now.astimezone(BEIJING)
        self.stack = stack
        self.settings = config.load_database_settings()
        self.engine = database.build_engine(self.settings)
        stack.callback(self.engine.dispose)
        self.sessions = database.build_session_factory(self.engine)
        self.started = False

    def remote_settings(self):
        from backend.shared import config

        local_path(self.root, "sp api info.txt")
        sp = config.load_sp_api_settings()
        if (sp.endpoint, sp.token_endpoint, sp.region, sp.marketplace_id, sp.seller_account_key) != (
                ENDPOINT, TOKEN_ENDPOINT, "NA", MARKET, ACCOUNT):
            raise ValueError("SP-API 账号或站点不符")
        return sp


def _provider(selection):
    if selection["key"] == PROMOTIONS:
        from . import selling_promotions
        return selling_promotions
    from . import selling_orders
    return selling_orders


def preview(selection: dict, root: Path, now: datetime) -> dict:
    _validate(selection, now)
    try:
        with ExitStack() as stack:
            project = Project(root, now, stack)
            return _provider(selection).preview(project, selection["contents"])
    except Exception:
        # Database and HTTP errors can embed credentials, query parameters or customer data.
        day = next(iter(selection["dates"]), "")
        return {"items": [item(day, code, "blocked", "无法只读核对项目、数据库或补拉范围，已阻止执行。")
                          for code in selection["contents"]], "disclosure": [], "binding": {}}


def execute(selection: dict, root: Path, now: datetime, binding: dict) -> dict:
    """Only the parent runner may call this after a bound, single-step Confirm."""
    _validate(selection, now, single=True)
    project = None
    try:
        with ExitStack() as stack:
            project = Project(root, now, stack)
            return _provider(selection).execute(project, selection["contents"][0], binding)
    except Exception:
        if project is not None and project.started:
            return result("needs_review", "同步中断或结果无法核实，请核对项目记录后再预览。")
        return result("failed", "无法核对项目、账号、运行锁或已确认范围，未发起远程查询。")
