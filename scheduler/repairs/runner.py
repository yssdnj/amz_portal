"""Closed set of interpreters, working directories and business entry points."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

import psutil

from .catalog import ADS, SELLING, CATALOG, Problem, eligibility

NATIVE = Path(__file__).resolve().with_name("native.py")
PROCESS_MARKERS = {
    ADS: ("scheduled_ads_sync.py", "sp_morning_check.py", "sb_morning_check.py",
          "sp_local_sync.py", "sb_local_sync.py", "portal_backfill.py"),
    SELLING: ("sync_influencers.py", "sync_promotions.py", "sync_influencer_orders.py", "portal_backfill.py"),
    "ads": ("scripts.run_amazon_report_refresh", "run_amazon_report_refresh.py"),
    "tiktok": ("market.collect", "collect.py"),
    "selection": ("selection.cli",),
}


def project_busy(project, root):
    try:
        for proc in psutil.process_iter(["name"]):
            if (proc.info["name"] or "").lower() not in ("python.exe", "pythonw.exe", "python", "python3"):
                continue
            try:
                args = proc.cmdline()
                if not args:
                    return None
                names = {Path(a).name.casefold() for a in args[1:8]}
                if not names.intersection(PROCESS_MARKERS[project]) and "native.py" not in names:
                    continue
                if "native.py" in names and "--run-id" not in args:
                    continue
                if (Path(proc.cwd()).resolve() == root or
                        any(Path(a).is_absolute() and root in Path(a).parents for a in args[1:8])):
                    return True
            except psutil.NoSuchProcess:
                continue
    except (psutil.Error, OSError, ValueError):
        return None
    return False


class NativeRunner:
    def __init__(self, project_dir, fresh_snapshot):
        self.project_dir = project_dir
        self.fresh_snapshot = fresh_snapshot

    def _location(self, project):
        root = Path(self.project_dir(project)).resolve(strict=True)
        if project in (ADS, SELLING):
            exe = root / ".venv" / "Scripts" / "python.exe"
        elif project == "selection" and os.name == "nt":
            # Match the selection project's registered Windows interpreter.
            exe = Path.home() / "AppData" / "Local" / "Programs" / "Python" / "Python312" / "python.exe"
        else:
            exe = Path(sys.executable)
        if not exe.is_file() or not root.is_dir():
            raise Problem("项目目录或解释器不可用，请核对项目安装。", 503)
        return root, exe

    def guard(self, key, now):
        project = CATALOG[key].project
        root, _ = self._location(project)
        snap = self.fresh_snapshot()
        return eligibility(key, snap, now, busy=project_busy(project, root))

    def invoke(self, verb, selection, *, expected=None, run_id=None):
        spec = CATALOG[selection["key"]]
        root, exe = self._location(spec.project)
        cmd = [str(exe), "-I", "-B", "-X", "utf8", str(NATIVE)]
        request = dict(verb=verb, selection=selection)
        if verb == "execute" and re.fullmatch(r"[0-9a-f]{32}", run_id or ""):
            cmd += ["--run-id", run_id]
            request.update(expected=expected, confirmation="Confirm")
        elif verb != "preview":
            raise Problem("无法核验作业标识。")
        try:
            # Only read-only previews have a timeout. Never terminate a possible write.
            result = subprocess.run(
                cmd, cwd=root, input=json.dumps(request).encode("utf-8"), stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, check=True, shell=False, timeout=90 if verb == "preview" else None,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            if len(result.stdout) <= 256 * 1024:
                return json.loads(result.stdout)
        except (OSError, subprocess.SubprocessError, ValueError, RecursionError):
            pass
        raise Problem("项目执行器未返回有效结果，请核对安装和数据源。", 503)
