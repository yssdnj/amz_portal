"""A bounded read of the dashboard's local report index. No initialization or report payloads."""
from datetime import date, timedelta
import json
from pathlib import Path
import re
import subprocess
import sys
from zoneinfo import ZoneInfo


ZONES = {"UK": "Europe/London", "US": "America/Los_Angeles"}


def query_latest(conn):
    from sqlalchemy import text

    statement = text("""SELECT week_key, week_start, week_end FROM reports
        WHERE data_source='amazon_ads_api' AND country=:site
        ORDER BY week_start DESC LIMIT 2""")
    data = {}
    for site in ZONES:
        rows = conn.execute(statement, dict(site=site)).all()
        if not rows:
            data[site] = []
        elif len(rows) == 2 and rows[0][1] == rows[1][1]:
            data[site] = None
        else:
            data[site] = [str(x) for x in rows[0]]
    return data


def _main():
    root = Path.cwd().resolve()
    sys.path.insert(0, str(root))
    from ads_funnel.api import db

    if Path(db.__file__).resolve().parents[2] != root:
        raise ValueError()
    engine = db.get_engine()
    if engine.url.host not in {"localhost", "127.0.0.1", "::1"} or engine.dialect.name != "mysql":
        raise ValueError()
    try:
        with engine.connect() as conn:
            conn.exec_driver_sql("START TRANSACTION READ ONLY")
            return query_latest(conn)
    finally:
        engine.dispose()


def _project_index(root):
    if not (root / "ads_funnel/api/db.py").is_file():
        raise ValueError()
    reply = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", str(Path(__file__).resolve())],
        cwd=root, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        check=True, timeout=6, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if len(reply.stdout) > 2048:
        raise ValueError()
    return json.loads(reply.stdout)


def _merge(task, site, record, now):
    old = task["data_date"]
    note = task["data_note"].replace("，未复核线上报告目录", "")
    if old and re.fullmatch(r"[0-9]{2}W[0-9]{1,2}", old):
        old = f"{old[:3]}{int(old[3:]):02d}"
        note = f"定时记录对应 {old}。" + note
    if record == []:
        if task["data_state"] == "已更新":
            task["data_state"] = "待核实"
        task.update(data_date="", data_note=f"报告目录暂无本站 Amazon API 周报。{note}")
        return
    key, start, end = record
    monday, sunday = date.fromisoformat(start), date.fromisoformat(end)
    year, week, weekday = monday.isocalendar()
    if (weekday != 1 or not 2000 <= year <= 2099 or sunday != monday + timedelta(days=6)
            or sunday >= now.astimezone(ZoneInfo(ZONES[site])).date()
            or key not in (f"{year % 100:02}W{week:02}", f"{year % 100:02}W{week}")):
        raise ValueError()
    canonical = f"{year % 100:02}W{week:02}"
    info = f"库中最新 Amazon API 周报 {canonical}，{monday} 至 {sunday}。"
    task["data_date"] = canonical
    task["data_note"] = info + note
    task["logs"].append(dict(at=None, source="周报目录", result="已有报告", note=info))
    if (task["data_state"] == "待生成" and not old) or old == canonical:
        task["data_state"] = "已更新"
    elif task["data_state"] == "已更新" and old and old > canonical:
        task["data_state"] = "待核实"


class ReportCatalog:
    """Both countries share one read, cached briefly and dropped after manual publication."""

    def __init__(self, load=_project_index):
        from .project_index import ProjectIndex
        self.index = ProjectIndex(load)

    def invalidate(self):
        self.index.invalidate()

    def attach(self, table, root, now):
        weekly = [t for t in table["tasks"] if t["key"] in ("weekly-us", "weekly-uk")]
        if not weekly:
            return
        data = self.index.get(root)
        missing = []
        for task in weekly:
            site = task["key"][-2:].upper()
            try:
                _merge(task, site, data[site], now)
            except (ValueError, KeyError, TypeError, OverflowError):
                missing.append(site)
        table["sources"].append(dict(
            name="Amazon 周报目录", available=not missing,
            note=("、".join(missing) + " 的目录未核实，保留定时任务日志。" if missing
                  else "只读本机已保存的 Amazon API 周报，最长缓存 60 秒。")))


if __name__ == "__main__":
    try:
        print(json.dumps(_main()))
    except Exception:
        raise SystemExit(2) from None
