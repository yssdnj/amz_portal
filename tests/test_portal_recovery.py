import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import time

import pytest

from catalog import CatalogStore, LaunchWorkflowStore
from console.audit import AuditLog
from inventory import InventoryStore


@pytest.mark.parametrize("store_type", [CatalogStore, LaunchWorkflowStore, InventoryStore, AuditLog])
def test_request_connection_closes_on_commit_and_rollback(tmp_path, store_type):
    path = tmp_path / "test.sqlite3"
    store = store_type(path) if store_type is AuditLog else store_type(sqlite_path=path)
    with store._connect() as first:
        first.execute("CREATE TABLE example(value INTEGER)")
        first.execute("INSERT INTO example VALUES (1)")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        first.execute("SELECT 1")
    with pytest.raises(ValueError):
        with store._connect() as second:
            second.execute("INSERT INTO example VALUES (2)")
            raise ValueError("forced rollback")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        second.execute("SELECT 1")
    with store._connect() as third:
        assert [row["value"] for row in third.execute("SELECT value FROM example")] == [1]


@pytest.mark.skipif(os.name != "nt", reason="Windows login guard")
def test_login_guard_recovers_and_excludes_duplicates(tmp_path):
    # Only a disposable script is launched, never the real portal or another project.
    guard = tmp_path / "portal_guard.ps1"
    shutil.copyfile(Path(__file__).resolve().parents[1] / guard.name, guard)
    (tmp_path / ".env").touch()
    (tmp_path / "portal.py").write_text(
        """from pathlib import Path
import os, sys, time
assert sys._xoptions.get("faulthandler") and os.environ["PORTAL_RELOAD"] == "0"
starts = Path("starts")
if not starts.exists():
    starts.write_text("first")
    print("first crash", file=sys.stderr)
    sys.exit(7)
starts.write_text("recovered")
for _ in range(100):
    if Path(".portal-runtime/portal.maintenance").exists():
        break
    time.sleep(0.1)
""", encoding="utf-8")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = str(sock.getsockname()[1])
    args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(guard), "-PythonExe", sys.executable, "-Port", port]
    runtime = tmp_path / ".portal-runtime"
    log = runtime / "portal.guard.log"
    proc = subprocess.Popen(args, cwd=tmp_path, creationflags=subprocess.CREATE_NO_WINDOW)
    try:
        deadline = time.monotonic() + 18
        while time.monotonic() < deadline:
            assert proc.poll() is None
            if log.exists() and log.read_text(encoding="utf-8-sig").count("Started portal pid=") == 2:
                break
            time.sleep(0.1)
        subprocess.run(args, cwd=tmp_path, check=True, timeout=6, creationflags=subprocess.CREATE_NO_WINDOW)
        assert (tmp_path / "starts").read_text() == "recovered"
        assert "first crash" in (runtime / "portal.guard.err.log.previous").read_text(encoding="utf-8-sig")
    finally:
        runtime.mkdir(exist_ok=True)
        (runtime / "portal.maintenance").touch()
        proc.wait(timeout=15)
    events = log.read_text(encoding="utf-8-sig")
    assert events.count("Started portal pid=") == 2
    assert "Restart in 3 seconds" in events and "Maintenance flag present" in events
