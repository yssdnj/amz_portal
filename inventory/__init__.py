"""Inventory Management plugin package (FBA Planning + Monthly Storage Fees + UMSF)."""

from inventory.routes import InventoryService, install_inventory_routes
from inventory.store import InventoryStore, default_inventory_store

__all__ = [
    "InventoryService",
    "InventoryStore",
    "default_inventory_store",
    "install_inventory_routes",
]
