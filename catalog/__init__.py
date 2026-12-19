"""SKU master catalog plugin (Amazon SP-API + Lingxing ERP)."""
from catalog.routes import CatalogService, install_catalog_routes
from catalog.store import CatalogStore, default_catalog_store
from launch.workflow import LaunchWorkflowStore, default_launch_store

register = install_catalog_routes

__all__ = [
    "CatalogService",
    "CatalogStore",
    "LaunchWorkflowStore",
    "default_catalog_store",
    "default_launch_store",
    "install_catalog_routes",
    "register",
]
