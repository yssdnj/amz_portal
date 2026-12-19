"""Build one local decision snapshot. Do not take business locks or contact a business API."""

import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Callable

import psutil

from .calendar import DAY, recent, retrying
from .evidence import read_cycle
from .overview import BY_KEY, TASKS, now_bj


def backfill_active(runtime):
    path = runtime / "backfill" / "jobs.sqlite3"
    try:
        db = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=2)
        try:
            if not db.execute("""SELECT 1 FROM runs WHERE status IN
                    ('queued','running','waiting','needs_review') LIMIT 1""").fetchone():
                return False
            # Only the two known non-Ads jobs can be excluded. Missing plans
            # and unknown keys remain blocking, including old database layouts.
            return (
                db.execute("""SELECT 1 FROM runs r LEFT JOIN plans p ON p.plan_id=r.plan_id
                WHERE r.status IN ('queued','running','waiting','needs_review')
                AND COALESCE(p.task_key,'') NOT IN ('sp-api-promotions','sp-api-influencer-amazon')
                LIMIT 1""").fetchone()
                is not None
            )
        finally:
            db.close()
    except (sqlite3.Error, OSError):
        return True


def locked(path):
    """An OS byte-range lock blocks non-owner reads on Windows. Never create a lock file."""
    try:
        if path.resolve() != path.absolute():
            return True
        with path.open("rb", buffering=0) as stream:
            if os.name == "nt":
                stream.read(1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
        return False
    except FileNotFoundError:
        return False
    except OSError:
        return True


def interactive():
    if os.name != "nt":
        return False
    import ctypes

    dll = ctypes.WinDLL("wtsapi32")
    pointer, size = ctypes.c_void_p(), ctypes.c_ulong()
    # WTS_CURRENT_SESSION, WTSConnectState. Unattended services may only observe.
    if not dll.WTSQuerySessionInformationW(None, -1, 8, ctypes.byref(pointer), ctypes.byref(size)):
        return False
    try:
        return bool(pointer.value and size.value == 4 and ctypes.c_int.from_address(pointer.value).value == 0)
    finally:
        dll.WTSFreeMemory(pointer)


def running(root):
    busy, problems = set(), set()
    for product in ("sb", "sp"):
        reports = root / "data/reports"
        if product == "sb":
            reports = reports / "sb_daily"
        if locked(reports / f".{product}_local_sync.lock"):
            busy.add(product + "-sync")
        if locked(root / "logs" / f".{product}_morning_check.lock"):
            busy.add(product + "-morning")
    scripts = {
        "run_daily_sp_local_sync_windows.ps1": "sp-sync",
        "run_daily_sb_sync_windows.ps1": "sb-sync",
        "sp_local_sync.py": "sp-sync",
        "sb_local_sync.py": "sb-sync",
        "sp_morning_check.py": "sp-morning",
        "sb_morning_check.py": "sb-morning",
    }
    try:
        processes = list(psutil.process_iter(["name"]))
    except (psutil.Error, OSError):
        return busy, ["无法核实本机进程"]
    for p in processes:
        if (p.info["name"] or "").lower() not in ("python.exe", "pythonw.exe", "powershell.exe", "pwsh.exe"):
            continue
        try:
            args = p.cmdline()
            if not args or "--dry-run" in args or "-DryRun" in args:
                continue
            for arg in args[1:]:
                if arg.lower() in ("-command", "-encodedcommand", "-c", "-m"):
                    break
                if not arg.lower().endswith((".ps1", ".py")):
                    continue
                script = Path(arg)
                if not script.is_absolute():
                    script = Path(p.cwd()) / script
                if script.parent != root / "scripts":
                    break
                name = script.name.lower()
                if name in scripts:
                    busy.add(scripts[name])
                if name == "scheduled_ads_sync.py":
                    try:
                        product = args[args.index("--product") + 1].lower()
                        if product not in ("sp", "sb"):
                            raise ValueError
                        busy.add(product + "-sync")
                    except (ValueError, IndexError):
                        problems.add("同步进程身份待核实")
                break
        except psutil.NoSuchProcess:
            continue
        except (psutil.Error, OSError):
            problems.add("无法核实本机进程")
    return busy, sorted(problems)


def consistent_night(row, record, now):
    """Require one native invocation per completed attempt, including failed ones."""
    runs = record["attempts"]
    if (
        not row.last
        or row.result is None
        or not 1 <= len(runs) <= 3
        or record["execution"] != "已结束"
        or record["issues"]
        or {d["role"] for d in record["days"]} != {"D-1", "D-8"}
    ):
        return False
    end = previous_code = None
    for run in runs:
        if type(run["code"]) is not int or not run["finished"]:
            return False
        started = datetime.fromisoformat(run["started"])
        if end and (started < end + timedelta(minutes=55) or not previous_code):
            return False
        end = datetime.fromisoformat(run["finished"])
        previous_code = run["code"] & 0xFFFFFFFF
        if not started <= end <= now:
            return False
    return abs(row.last - started) <= timedelta(minutes=5) and previous_code == row.result


@dataclass
class Frame:
    now: datetime
    rows: dict
    cycle: Callable
    online: bool
    backfill: bool
    processes: set
    problems: list

    def busy(self, product):
        return any(p.startswith(product.lower() + "-") for p in self.processes) or any(
            self.rows[t.key].state in ("Running", "Queued") for t in TASKS if t.product == product
        )

    def waiting(self, product):
        for t in TASKS:
            row = self.rows[t.key]
            if t.product != product or not row.enabled:
                continue
            if retrying(t, row, self.now):
                return True
            if t.morning or not row.last or row.result in (0, 0x41303):
                continue
            # Mirror the Ads morning audit. Windows may still show the normal
            # calendar while its one-hour retry is being scheduled.
            record = self.cycle(t, recent(t, self.now).planned)
            runs = record["attempts"]
            if len(runs) == 3 and consistent_night(row, record, self.now):
                continue
            activity = max(
                [row.last] + [datetime.fromisoformat(a["finished"]) for a in runs if a["finished"]]
            )
            if self.now < activity + timedelta(minutes=65):
                return True
        return False

    def finished(self, product, *, missed=frozenset()):
        """A report can have gaps but still be a final, delivered result."""
        morning = BY_KEY[f"ads-{product.lower()}-morning"]
        row = self.rows[morning.key]
        plan = self.now.date() - DAY
        check = self.cycle(morning, plan)
        if (not row.enabled or morning.key in missed) and (not row.last or row.last < morning.due(plan)):
            # A deliberately held morning had no launch. Reserve the original 6h run
            # limit plus both 15-minute retry intervals; still require catch-up proof.
            if (
                self.now < morning.due(plan) + timedelta(hours=6, minutes=30)
                or check["execution"] != "未触发"
                or check["attempts"]
                or check["issues"]
                or check["delivery"] not in ("未生成", "—")
            ):
                return False
            for t in TASKS:
                if t.product == product and not t.morning and self.rows[t.key].enabled:
                    if t.key in missed:
                        continue
                    result = self.cycle(t, plan)
                    if not consistent_night(self.rows[t.key], result, self.now):
                        return False
            return True
        states = check["countries"]
        # A completed US audit remains valid if the operator paused US later
        # in this window. A skipped audit is conclusive only while US is off.
        us = states.get("US")
        if states.get("UK") != "已跳过" or self.rows[f"ads-{product.lower()}-uk"].enabled:
            return False
        skipped = us == "已跳过" and not self.rows[f"ads-{product.lower()}-us"].enabled
        absent = (
            f"ads-{product.lower()}-us" in missed
            and us in ("未触发", "待核实")
            and self.now >= morning.due(plan) + timedelta(hours=6, minutes=30)
            and not check["days"]
            and not check.get("recovery")
            and not set(check["issues"]) - {"US 待核实", "US 未触发"}
        )
        settled = ("完整", "已补齐", "有缺口")
        return bool(
            row.last
            and morning.due(plan) <= row.last <= self.now
            and row.result == 0
            and row.state in ("Ready", "Disabled")
            and check["execution"] == "已结束"
            and check["delivery"] == "已送达"
            and (skipped or absent or (us in settled and check["data"] in settled))
            and check["attempts"]
            and check["attempts"][-1]["finished"]
            and datetime.fromisoformat(check["attempts"][-1]["finished"]) <= self.now
        )


def capture(adapter, root, runtime):
    for _ in range(2):
        before = now_bj()
        rows = adapter.snapshot()
        if set(rows) != set(BY_KEY):
            raise RuntimeError("Incomplete task inventory")
        processes, problems = running(root)
        online, backfill = interactive(), backfill_active(runtime)
        now = now_bj()
        # A pre-trigger Windows snapshot cannot be paired with a post-trigger clock.
        if (
            before <= now
            and before.date() == now.date()
            and all(recent(t, before).planned == recent(t, now).planned for t in TASKS)
        ):
            break
    else:
        raise RuntimeError("Scheduler clock changed during collection")

    @lru_cache(maxsize=32)
    def fetch(task, planned):
        return read_cycle(root, task.key, planned, now=now)

    return Frame(now, rows, fetch, online, backfill, processes, problems)
