"""New Product Launch (Step 1-8) workflow plugin."""
from launch.routes import install_launch_routes
from launch.workflow import LaunchWorkflowStore, default_launch_store

register = install_launch_routes

__all__ = [
    "LaunchWorkflowStore",
    "default_launch_store",
    "install_launch_routes",
    "register",
]
