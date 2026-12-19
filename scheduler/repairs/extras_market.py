"""Fill only one missing US market-wide daily ranking. Never replay current leads."""
from contextlib import contextmanager
from pathlib import Path
import sqlite3

import config
from market import collect, store

from .extras import Check, fingerprint, require

KEY = "board = ? AND snapshot_date = ? AND time_slot = ? AND category_id = ?"


@contextmanager
def _database(*, write=False):
    # Store.open() also runs migrations. These adapters require an existing database.
    backend = store.backend_name()
    if backend == "mysql":
        import pymysql
        params = store.read_mysql_config()
        target = [params[k] for k in ("host", "port", "database")]
        connection = pymysql.connect(**params, charset="utf8mb4", autocommit=False, connect_timeout=10)
    else:
        require(backend == "sqlite")
        filename = store.sqlite_path()
        require(filename == filename.resolve(strict=True) and filename.is_file())
        target = str(filename)
        uri = filename.as_uri() + ("?mode=rw" if write else "?mode=ro")
        connection = sqlite3.connect(uri, uri=True, timeout=3)
    with store.Store(connection, backend, "") as db:
        if backend == "mysql":
            if write:
                db.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
                db.execute("START TRANSACTION")
            else:
                db.execute("START TRANSACTION READ ONLY")
        elif write:
            db.execute("BEGIN IMMEDIATE")
        else:
            db.execute("PRAGMA query_only=ON")
            db.execute("BEGIN")
        yield db, fingerprint(backend, target)


def _shop(scope, *, confirmed=None):
    import auth_record
    path = config.auth_record_path()
    require(path and path == path.resolve(strict=True) and path.is_file())
    def version():
        info = path.stat()
        return info.st_ino, info.st_mtime_ns, info.st_size
    revision = version()
    require(revision[-1] <= 1024 * 1024)
    data = auth_record._read_record(path)
    require(version() == revision)
    # Currency is not proof of market. No token decryption or token refresh at preview.
    shops = data.get("shops")
    if (not shops or not all(s.get("region") == scope.country and s.get("id") for s in shops)
            or not data.get("app_key")):
        return None, "无法核实授权店铺为美国站，已阻止补拉。"
    expires = data.get("token_metadata", {}).get("access_token_expire_in")
    if type(expires) is not int or expires <= scope.now.timestamp() + 300:
        return None, "店铺授权已过期或即将到期，请先在原项目更新授权。"
    identity = fingerprint(str(path), data["app_key"], sorted(str(s["id"]) for s in shops),
                           data.get("saved_at_utc"), revision)
    if confirmed is None:
        return identity, None
    require(confirmed == identity)
    # The generic loader reads the file again and may refresh credentials. Only
    # decrypt the exact, unexpired record we just compared, without refreshing.
    fields, _ = auth_record._read_secrets(path, data)
    require(version() == revision)
    credentials = auth_record.SellerCredentials(
        data["app_key"], fields["app_secret"], fields["access_token"], fields["shop_cipher"])
    return identity, credentials


def _read(scope, db, *, lock=False):
    args = (scope.content, scope.date, "1D", "")
    clause = " FOR UPDATE" if lock and db.dialect == "mysql" else ""
    runs = db.rows("SELECT currency,status,item_count,collected_at FROM board_runs WHERE " + KEY + clause, args)
    items = db.rows("SELECT item_id,item_rank FROM board_items WHERE " + KEY +
                    " ORDER BY item_rank LIMIT 10001" + clause, args)
    require(len(runs) <= 1 and len(items) <= 10000)
    return runs[0] if runs else None, items


def _check(scope, db, target, *, lock=False):
    current, items = _read(scope, db, lock=lock)
    if current and current["currency"] == "USD" and current["item_count"] == len(items):
        if current["status"] == "ok" and items:
            return Check("skip", f"全类目 1D 榜单已有 {len(items)} 条，保留原数据。"), None
    if items or (current and (current["status"] not in ("error", "empty")
                              or current["item_count"] != 0 or current["currency"] != "USD")):
        return Check("blocked", "榜单状态与明细不一致，请先核对原记录。"), None
    account, reason = _shop(scope)
    if reason:
        return Check("blocked", reason), None
    spec = collect.BOARDS[scope.content]
    extra = "，author_type=ALL" if scope.content == "creators" else ""
    return Check(
        "ready", "缺少美国站全类目 1D 榜单。",
        fingerprint(scope.country, scope.date, scope.content, target, account, current, spec),
        (f"TikTok Shop 美国站 GET {spec['path']}，date 为所选 UTC 日，time_slot=1D，currency=USD{extra}。",
         "使用原项目的已授权店铺签名。按项目规则短暂失败最多尝试 3 次，返回空榜可复查一次。",
         "只保存选中日期的全类目日榜与统计，不更新 7D、30D、分组榜或当前选品线索。"),
    ), account


def _scan(scope):
    require(Path(collect.__file__).resolve().parents[1] == config.ROOT == scope.root)
    config.load_env_files()
    with _database() as (db, target):
        return _check(scope, db, target)


def inspect(scope):
    return _scan(scope)[0]


def _fetch(scope, account):
    from reference.probe import send

    board = scope.content
    query = dict(date=scope.date, time_slot="1D", currency="USD")
    if board == "creators":
        query["author_type"] = "ALL"

    def guarded(creds, method, path, params, body):
        require(method == "GET" and path == f"/analytics/202511/{board}/bestselling"
                and params == query and body is None)
        reply = send(creds, method, path, params, body)
        if reply.get("http_status") != 200:
            return dict(http_status=reply.get("http_status"))
        payload = reply["response"]
        if payload.get("code") == 0:
            rows = payload["data"][board]
            require(type(payload["code"]) is int and isinstance(rows, list)
                    and all(isinstance(r, dict) for r in rows))
        return reply

    identity, credentials = _shop(scope, confirmed=account)
    require(identity and identity == account and credentials and _shop(scope)[0] == identity)
    client = collect.Client(credentials, sender=guarded)
    status, items, _, _ = collect.fetch_board(client, board, scope.date, "1D")
    if status != "ok":
        return []
    require(0 < len(items) <= 10000 and all(i["item_rank"] > 0 and i["item_id"] not in ("", "None")
                                           for i in items)
            and len({i["item_rank"] for i in items}) == len(items))
    return items


def run(scope, digest):
    check, account = _scan(scope)
    if check.state == "skip":
        return dict(state="skipped", note=check.note)
    if check.state != "ready" or check.digest != digest:
        return dict(state="needs_review", note="授权或榜单范围已变化，请重新预览。")
    items = _fetch(scope, account)
    if not items:
        return dict(state="failed", note="榜单尚未发布、返回为空或平台读取失败，未写入榜单。")
    # Do not hold a database lock during HTTP. Lock the exact key and its range before replacement.
    with _database(write=True) as (db, target):
        current, _ = _check(scope, db, target, lock=True)
        if current.state == "skip":
            return dict(state="skipped", note=current.note)
        if current.state != "ready" or current.digest != digest:
            return dict(state="needs_review", note="采集期间原有数据发生变化，未写入榜单。")
        require(db.save_board(scope.content, scope.date, "1D", "", "USD", "ok", items))
    with _database() as (db, same_target):
        require(same_target == target)
        saved, rows = _read(scope, db)
        require(saved and saved["currency"] == "USD" and saved["status"] == "ok"
                and saved["item_count"] == len(items) == len(rows)
                and {i["item_rank"]: i["item_id"] for i in rows} ==
                    {i["item_rank"]: i["item_id"] for i in items})
    return dict(state="succeeded", note=f"美国站全类目 1D 榜单已保存并核验 {len(rows)} 条。")
