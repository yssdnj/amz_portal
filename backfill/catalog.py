"""Fixed task identities and existence-only bridge configuration checks."""

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from .contracts import TaskSpec


_TASKS = {
    task.key: task for task in (
        TaskSpec("ads-sp-us", "amazon_official_ads", "\\AmazonAdsApiDailySpSync", "ads", "SP", "US", "411773750468707", "America/Los_Angeles"),
        TaskSpec("ads-sp-uk", "amazon_official_ads", "\\AmazonAdsApiDailyUkSpReports", "ads", "SP", "UK", "1933207301971003", "Europe/London"),
        TaskSpec("ads-sb-us", "amazon_official_ads", "\\AmazonAdsApiDailySbSync", "ads", "SB", "US", "411773750468707", "America/Los_Angeles"),
        TaskSpec("ads-sb-uk", "amazon_official_ads", "\\AmazonAdsApiDailySbSyncUK", "ads", "SB", "UK", "1933207301971003", "Europe/London"),
        TaskSpec("sp-api-promotions", "amazon_official_sp", "\\AmazonPromotionDailySync", "promotion", None, "US", None, "Asia/Shanghai"),
        TaskSpec("sp-api-influencer-amazon", "amazon_official_sp", "\\AmazonInfluencerOrderDailySync", "influencer", None, "US", None, "Asia/Shanghai"),
    )
}
_PROJECT_DIRS = {"amazon_official_ads": "amazon_ads_api", "amazon_official_sp": "amazon_sp_api"}


def task_keys() -> tuple[str, ...]:
    """Public registry order; callers cannot mutate the allowlist."""
    return tuple(_TASKS)


def task_for(key: str, projects_root: Path, overrides: Mapping[str, str]) -> TaskSpec:
    """Return a registered identity with resolved, possibly unavailable paths.

    Overrides are an injected environment mapping, using the same project-ID
    keys as ServiceController.project_dir. No process or credential is opened.
    """
    if type(key) is not str or key not in _TASKS:
        raise ValueError("Unknown backfill task")
    task = _TASKS[key]
    override = overrides.get(f"PORTAL_{task.project_id.upper()}_DIR")
    if override is not None and type(override) is not str:
        raise ValueError("Invalid backfill project directory")
    try:
        project = Path(override or Path(projects_root) / _PROJECT_DIRS[task.project_id]).resolve()
        python = (project / ".venv" / "Scripts" / "python.exe").resolve()
        script = (project / "scripts" / "portal_backfill.py").resolve()
        if not python.is_relative_to(project) or not script.is_relative_to(project):
            raise ValueError("Backfill bridge path escapes project directory")
    except (OSError, RuntimeError):
        raise ValueError("Backfill project configuration unavailable") from None
    return replace(task, project_dir=project, python_executable=python, bridge_script=script)
