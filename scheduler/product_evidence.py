"""Read only product refresh metadata, without importing the catalog or starting its scheduler."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import subprocess
import sys


BJ = timezone(timedelta(hours=8))
TOOLS = {"product_detail_dynamic": "动态信息", "product_trend": "趋势", "product_reviews": "评论"}
RESULTS = {"success": "成功", "fail": "失败", "skip": "已跳过"}


def query_product(cursor):
    cursor.execute("""SELECT COUNT(*), MAX(dynamic_last_fetched), MAX(trend_last_fetched),
        MAX(review_last_fetched) FROM listing_fetch_config WHERE enabled = 1""")
    count, *saved = cursor.fetchone()
    # Config dates use the application's local datetime.now(). called_at uses MySQL NOW().
    dates = [datetime.fromisoformat(str(v)).astimezone(BJ).isoformat() if v is not None else None for v in saved]
    cursor.execute("""SELECT tool_name, status, UNIX_TIMESTAMP(called_at) FROM listing_fetch_log
        WHERE trigger_type = 'scheduler'
          AND tool_name IN ('product_detail_dynamic','product_trend','product_reviews')
        ORDER BY called_at DESC, id DESC LIMIT 7""")
    events = cursor.fetchall()
    if any(tool not in TOOLS or status not in RESULTS for tool, status, _ in events):
        raise ValueError()
    return count, dates, events


def _main():
    cfg = json.loads(Path("config.json").read_text(encoding="utf-8-sig"))
    host = cfg["host"]
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise ValueError()
    import pymysql

    with pymysql.connect(host="127.0.0.1" if host == "localhost" else host, port=int(cfg["port"]),
                         database=cfg["database"], user=cfg["user"], password=cfg["password"],
                         connect_timeout=1, read_timeout=1, write_timeout=1) as db, db.cursor() as cursor:
        cursor.execute("START TRANSACTION READ ONLY")
        return query_product(cursor)


def _project_index(root):
    from .desk_sources import local_path

    if local_path(root, "config.json").stat().st_size > 65536:
        raise ValueError()
    reply = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve())],
        cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        check=True, timeout=3, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if len(reply.stdout) > 2048:
        raise ValueError()
    return json.loads(reply.stdout)


def _summary(data, now):
    count, dates, events = data
    if type(count) is not int or count < 0 or len(dates) != 3 or len(events) > 7:
        raise ValueError()
    latest, labels, logs = "", [], []
    for name, value in zip(TOOLS.values(), dates):
        day = ""
        if value is not None:
            saved = datetime.fromisoformat(value).astimezone(BJ)
            if not count or saved > now:
                raise ValueError()
            day = saved.date().isoformat()
            latest = max(latest, day)
        labels.append(name + " " + (day or "暂无"))
    for tool, status, seconds in events:
        if type(seconds) is not int or seconds <= 0 or seconds > now.timestamp():
            raise ValueError()
        logs.append(dict(at=datetime.fromtimestamp(seconds, BJ).isoformat(), source="商品目录",
                         result=RESULTS[status], note=TOOLS[tool] + "定时保存"))
    state = "有保存记录" if latest else "暂无保存记录"
    note = (f"启用 {count} 个商品，最近保存日期（含手动更新）：" + "、".join(labels) + "。"
            if count else "无启用商品。")
    note += "日志仅统计标记为定时的单项保存，不能据此确认服务在线或整轮检查成功。"
    return dict(data_state=state if count else "无启用商品", data_date=latest, data_note=note, logs=logs)


class ProductEvidence:
    def __init__(self, load=_project_index):
        from .project_index import ProjectIndex
        self.index = ProjectIndex(load)

    def attach(self, table, root, now):
        task = next((t for t in table["tasks"] if t["key"] == "product-refresh"), None)
        if task is None:
            return
        try:
            task.update(_summary(self.index.get(root), now))
        except (ValueError, KeyError, TypeError, OverflowError, OSError):
            note = "商品配置与保存日志暂不可用，保留已核对的任务定义。"
            available = False
        else:
            note = "只读本机启用商品配置和最近 7 条定时保存记录，最长缓存 60 秒。"
            available = True
        table["sources"].append(dict(name="商品目录记录", available=available, note=note))


if __name__ == "__main__":
    try:
        print(json.dumps(_main()))
    except Exception:
        raise SystemExit(2) from None
