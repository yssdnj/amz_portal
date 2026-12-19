"""Ads management plugin mounting ads_dashboard/ads_funnel into the portal."""
from __future__ import annotations

from ads.routes import AdsSubappManager, install_ads_routes, resolve_ads_funnel_dir

__all__ = [
    "AdsSubappManager",
    "install_ads_routes",
    "resolve_ads_funnel_dir",
]
