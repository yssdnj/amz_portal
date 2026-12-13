"""Fixed detached worker entry point; no user-selected command or directory."""

import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
from uuid import UUID

from .bridge import BridgeClient
from .catalog import task_for
from .runtime import BackfillRuntime, ProcessInspector
from .store import DEFAULT_STORE_PATH, PlanStore


def build_runtime(runtime_dir: Path) -> BackfillRuntime:
    from scheduled_tasks import ScheduledTaskMonitor

    clock = lambda: datetime.now(timezone.utc)
    store = PlanStore(runtime_dir / "jobs.sqlite3", clock=clock)
    root = Path(__file__).resolve().parents[2]
    catalog = lambda key: task_for(key, root, os.environ)
    active = store.active_run()
    projects = {}
    if active:
        task = catalog(active["task_key"])
        projects[task.project_id] = {"name": task.project_id, "root": str(task.project_dir)}
    return BackfillRuntime(store=store, catalog=catalog, bridge=BridgeClient(),
                           scheduler=ScheduledTaskMonitor(projects, ttl=0),
                           process_inspector=ProcessInspector(), clock=clock)


def main(argv=None, *, runtime_factory=build_runtime, trusted_runtime_dir=DEFAULT_STORE_PATH.parent) -> int:
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--runtime-dir", required=True)
    try:
        args = parser.parse_args(argv)
        if (str(UUID(args.run_id)) != args.run_id or len(args.run_id) != 36
                or not Path(args.runtime_dir).is_absolute()
                or Path(args.runtime_dir).resolve() != Path(trusted_runtime_dir).resolve()):
            return 2
    except (ValueError, OSError, RuntimeError, SystemExit):
        return 2
    try:
        runtime = runtime_factory(Path(trusted_runtime_dir).resolve())
        runtime.run_queue(args.run_id)
        return 0
    except Exception:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
