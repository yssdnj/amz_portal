"""Full-Funnel Campaigns (FFC) read-only analytics module."""

from .routes import install_ffc_routes
from .store import FfcStore, default_ffc_store

__all__ = ["FfcStore", "default_ffc_store", "install_ffc_routes"]
