"""Backward-compatibility shim for `catalog.launch`; implementation moved to `launch.workflow`."""
from launch.workflow import *  # noqa: F401, F403
from launch.workflow import (  # noqa: F401
    _launch_root,
    resolve_project_category_profile,
)
