"""Parsers for SP-API Inventory Planning TSV and Seller Central Storage Fee CSVs."""
from __future__ import annotations

import csv
import io
import json
import re
from typing import Any

AIS_FORECAST_TIERS: tuple[str, ...] = (
    "181-210",
    "211-240",
    "241-270",
    "271-300",
    "301-330",
    "331-365",
    "366-455",
    "456-plus",
)

UMSF_TIERS: tuple[str, ...] = (
    "0To180",
    "181To210",
    "211To240",
    "241To270",
    "271To300",
    "301To330",
    "331To365",
    "366To455",
    "456ToInfinity",
)


def decode_csv_bytes(raw: bytes) -> str:
    """Decode CSV/TSV bytes trying UTF-8-SIG, UTF-8, cp1252, and latin-1."""
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _to_float(val: Any) -> float | None:
    if val is None:
        return None
    s = str(val).strip().replace(",", "")
    if not s or s in ("--", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _to_int(val: Any) -> int:
    f = _to_float(val)
    if f is None:
        return 0
    return int(round(f))


def _to_opt_int(val: Any) -> int | None:
    f = _to_float(val)
    if f is None:
        return None
    return int(round(f))


def _pick(row: dict[str, Any], *keys: str) -> str:
    for k in keys:
        v = row.get(k)
        if v is not None and str(v).strip() != "":
            return str(v).strip()
    return ""


def _normalize_month(val: str, filename: str = "") -> str:
    s = (val or "").strip()
    m = re.match(r"^(\d{4})-(\d{2})", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    m2 = re.search(r"(20\d{2})(\d{2})", filename or "")
    if m2:
        return f"{m2.group(1)}-{m2.group(2)}"
    return s[:7] if len(s) >= 7 else s


def detect_storage_csv_kind(headers: list[str], filename: str = "") -> str | None:
    """Identify storage-fee CSV kind from header columns."""
    hset = {h.strip().lower() for h in headers if h}
    if "umsf_total" in hset and "current_total" in hset:
        return "umsf_comparison"
    if "estimated_monthly_storage_fee" in hset and "month_of_charge" in hset:
        return "msf"
    if "surcharge-age-tier" in hset and "amount-charged" in hset:
        return "ais"
    if "umsf_total" in hset:
        return "umsf_monthly"
    return None


def read_csv_headers(raw: bytes) -> list[str]:
    """Read the header row of a CSV file safely."""
    text = decode_csv_bytes(raw)
    reader = csv.reader(io.StringIO(text))
    try:
        return next(reader)
    except StopIteration:
        return []


def parse_inventory_planning_tsv(text: str, *, marketplace: str = "US") -> list[dict[str, Any]]:
    """Parse SP-API GET_FBA_INVENTORY_PLANNING_DATA tab-delimited report."""
    mkt = marketplace.upper()
    reader = csv.DictReader(io.StringIO(text), delimiter="\t")
    rows: list[dict[str, Any]] = []
    for raw in reader:
        msku = _pick(raw, "sku", "msku")
        if not msku or msku.lower().startswith("amzn.gr."):
            continue

        ais_breakdown: dict[str, dict[str, float | int]] = {}
        est_ais_total = 0.0
        for tier in AIS_FORECAST_TIERS:
            qty = _to_int(raw.get(f"quantity-to-be-charged-ais-{tier}-days"))
            amt = _to_float(raw.get(f"estimated-ais-{tier}-days")) or 0.0
            est_ais_total += amt
            if qty > 0 or amt > 0:
                ais_breakdown[tier] = {"qty": qty, "amount": round(amt, 2)}

        rows.append({
            "marketplace": mkt,
            "msku": msku,
            "fnsku": _pick(raw, "fnsku"),
            "asin": _pick(raw, "asin"),
            "product_name": _pick(raw, "product-name")[:512],
            "snapshot_date": _pick(raw, "snapshot-date")[:32],
            "currency": _pick(raw, "currency") or "USD",
            "available": _to_int(raw.get("available")),
            "fc_transfer": _to_int(raw.get("fc-transfer")),
            "inbound_quantity": _to_int(raw.get("inbound-quantity")),
            "inbound_working": _to_int(raw.get("inbound-working")),
            "inbound_shipped": _to_int(raw.get("inbound-shipped")),
            "inbound_received": _to_int(raw.get("inbound-received")),
            "reserved_total": _to_int(raw.get("Total Reserved Quantity")),
            "reserved_fc_processing": _to_int(raw.get("Reserved FC Processing")),
            "reserved_customer_order": _to_int(raw.get("Reserved Customer Order")),
            "reserved_staging": _to_int(raw.get("Reserved Staging")),
            "unfulfillable_quantity": _to_int(raw.get("unfulfillable-quantity")),
            "pending_removal_quantity": _to_int(raw.get("pending-removal-quantity")),
            "inventory_supply_at_fba": _to_int(raw.get("Inventory Supply at FBA")),
            "age_0_30": _to_int(raw.get("inv-age-0-to-30-days")),
            "age_31_60": _to_int(raw.get("inv-age-31-to-60-days")),
            "age_61_90": _to_int(raw.get("inv-age-61-to-90-days")),
            "age_0_90": _to_int(raw.get("inv-age-0-to-90-days")),
            "age_91_180": _to_int(raw.get("inv-age-91-to-180-days")),
            "age_181_270": _to_int(raw.get("inv-age-181-to-270-days")),
            "age_271_365": _to_int(raw.get("inv-age-271-to-365-days")),
            "age_366_455": _to_int(raw.get("inv-age-366-to-455-days")),
            "age_456_plus": _to_int(raw.get("inv-age-456-plus-days")),
            "days_of_supply": _to_opt_int(raw.get("days-of-supply")),
            "total_days_of_supply": _to_opt_int(
                raw.get("Total Days of Supply (including units from open shipments)")
            ),
            "historical_days_of_supply": _to_float(raw.get("historical-days-of-supply")),
            "short_term_hist_dos": _to_float(raw.get("Short term historical days of supply")),
            "long_term_hist_dos": _to_float(raw.get("Long term historical days of supply")),
            "fba_min_inventory_level": _to_opt_int(raw.get("fba-minimum-inventory-level")),
            "health_status": _pick(raw, "fba-inventory-level-health-status")[:64],
            "low_inv_fee_exempt": _pick(raw, "Exempted from Low-Inventory-Level fee?")[:16],
            "low_inv_fee_applied": _pick(raw, "Low-Inventory-Level fee applied in current week?")[:16],
            "projected_low_stock_date": _pick(raw, "Projected low stock date")[:32],
            "projected_low_stock_cause": _pick(raw, "Projected low stock - Root cause")[:128],
            "sell_through": _to_float(raw.get("sell-through")),
            "item_volume": _to_float(raw.get("item-volume")),
            "storage_volume": _to_float(raw.get("storage-volume")),
            "estimated_excess_qty": _to_int(raw.get("estimated-excess-quantity")),
            "recommended_removal_qty": _to_int(raw.get("recommended-removal-quantity")),
            "recommended_action": _pick(raw, "recommended-action")[:64],
            "recommended_ship_in_qty": _to_opt_int(raw.get("Recommended ship-in quantity")),
            "recommended_ship_in_date": _pick(raw, "Recommended ship-in date")[:32],
            "no_sale_last_6m": _to_int(raw.get("no-sale-last-6-months")),
            "est_storage_cost_next_month": round(
                _to_float(raw.get("estimated-storage-cost-next-month")) or 0.0, 2
            ),
            "est_ais_total": round(est_ais_total, 2),
            "est_ais_breakdown_json": json.dumps(ais_breakdown, ensure_ascii=False),
            "units_shipped_t7": _to_int(raw.get("units-shipped-t7")),
            "units_shipped_t30": _to_int(raw.get("units-shipped-t30")),
            "units_shipped_t60": _to_int(raw.get("units-shipped-t60")),
            "units_shipped_t90": _to_int(raw.get("units-shipped-t90")),
        })
    return rows


def parse_msf_csv(raw: bytes, *, filename: str = "", marketplace: str = "US") -> list[dict[str, Any]]:
    """Parse Monthly Storage Fee CSV (FC x FNSKU x month) aggregated to (month, fnsku)."""
    mkt = marketplace.upper()
    text = decode_csv_bytes(raw)
    reader = csv.DictReader(io.StringIO(text))
    grouped: dict[tuple[str, str], dict[str, Any]] = {}

    for row in reader:
        fnsku = _pick(row, "fnsku")
        if not fnsku:
            continue
        month = _normalize_month(_pick(row, "month_of_charge"), filename)
        if not month:
            continue
        key = (month, fnsku)
        entry = grouped.get(key)
        if entry is None:
            entry = {
                "marketplace": mkt,
                "month_of_charge": month,
                "fnsku": fnsku,
                "asin": _pick(row, "asin"),
                "product_name": _pick(row, "product_name")[:512],
                "product_size_tier": _pick(row, "product_size_tier")[:32],
                "item_volume": _to_float(row.get("item_volume")),
                "currency": _pick(row, "currency") or "USD",
                "avg_qty_on_hand": 0.0,
                "avg_qty_pending_removal": 0.0,
                "est_total_volume": 0.0,
                "storage_utilization_ratio": _to_float(row.get("storage_utilization_ratio")),
                "base_rate": _to_float(row.get("base_rate")),
                "_fcs": set(),
                "est_base_msf": 0.0,
                "est_sus": 0.0,
                "_est_msf_total": 0.0,
            }
            grouped[key] = entry

        fc = _pick(row, "fulfillment_center").strip("'\" ")
        if fc:
            entry["_fcs"].add(fc)
        entry["avg_qty_on_hand"] += _to_float(row.get("average_quantity_on_hand")) or 0.0
        entry["avg_qty_pending_removal"] += _to_float(row.get("average_quantity_pending_removal")) or 0.0
        entry["est_total_volume"] += _to_float(row.get("estimated_total_item_volume")) or 0.0
        base_msf = _to_float(row.get("est_base_msf"))
        sus = _to_float(row.get("est_sus")) or 0.0
        tot_msf = _to_float(row.get("estimated_monthly_storage_fee")) or 0.0
        if base_msf is None:
            base_msf = max(0.0, tot_msf - sus)
        entry["est_base_msf"] += base_msf
        entry["est_sus"] += sus
        entry["_est_msf_total"] += tot_msf
        if not entry["asin"]:
            entry["asin"] = _pick(row, "asin")
        if entry["item_volume"] is None:
            entry["item_volume"] = _to_float(row.get("item_volume"))

    out: list[dict[str, Any]] = []
    for entry in grouped.values():
        fcs = entry.pop("_fcs")
        est_msf_total = entry.pop("_est_msf_total")
        if entry["est_base_msf"] == 0.0 and entry["est_sus"] == 0.0 and est_msf_total > 0:
            entry["est_base_msf"] = est_msf_total
        entry["fc_count"] = len(fcs)
        entry["avg_qty_on_hand"] = round(entry["avg_qty_on_hand"], 2)
        entry["avg_qty_pending_removal"] = round(entry["avg_qty_pending_removal"], 2)
        entry["est_total_volume"] = round(entry["est_total_volume"], 4)
        entry["est_base_msf"] = round(entry["est_base_msf"], 2)
        entry["est_sus"] = round(entry["est_sus"], 2)
        out.append(entry)
    return out


def parse_ais_csv(raw: bytes, *, filename: str = "", marketplace: str = "US") -> list[dict[str, Any]]:
    """Parse Aged Inventory Surcharge CSV aggregated to (month, fnsku)."""
    mkt = marketplace.upper()
    text = decode_csv_bytes(raw)
    reader = csv.DictReader(io.StringIO(text))
    grouped: dict[tuple[str, str], dict[str, Any]] = {}

    for row in reader:
        fnsku = _pick(row, "fnsku")
        if not fnsku:
            continue
        month = _normalize_month(_pick(row, "snapshot-date"), filename)
        if not month:
            continue
        key = (month, fnsku)
        entry = grouped.get(key)
        if entry is None:
            entry = {
                "marketplace": mkt,
                "month_of_charge": month,
                "fnsku": fnsku,
                "msku": _pick(row, "sku"),
                "asin": _pick(row, "asin"),
                "product_name": _pick(row, "product-name")[:512],
                "item_volume": _to_float(row.get("per-unit-volume")),
                "currency": _pick(row, "currency") or "USD",
                "ais_qty": 0,
                "ais_amount": 0.0,
                "_tiers": {},
            }
            grouped[key] = entry

        tier = _pick(row, "surcharge-age-tier") or "unknown"
        qty = _to_int(row.get("qty-charged"))
        amt = _to_float(row.get("amount-charged")) or 0.0
        rate = _to_float(row.get("rate-surcharge"))
        entry["ais_qty"] += qty
        entry["ais_amount"] += amt
        t_obj = entry["_tiers"].setdefault(tier, {"qty": 0, "amount": 0.0, "rate": rate})
        t_obj["qty"] += qty
        t_obj["amount"] = round(t_obj["amount"] + amt, 2)
        if rate is not None:
            t_obj["rate"] = rate

    out: list[dict[str, Any]] = []
    for entry in grouped.values():
        tiers = entry.pop("_tiers")
        entry["ais_amount"] = round(entry["ais_amount"], 2)
        entry["age_breakdown_json"] = json.dumps(tiers, ensure_ascii=False)
        out.append(entry)
    return out


def parse_umsf_comparison_csv(raw: bytes, *, filename: str = "", marketplace: str = "US") -> list[dict[str, Any]]:
    """Parse UMSF comparison preview report (usf-comparison-report.csv)."""
    mkt = marketplace.upper()
    text = decode_csv_bytes(raw)
    reader = csv.DictReader(io.StringIO(text))
    rows: list[dict[str, Any]] = []

    for row in reader:
        fnsku = _pick(row, "fnsku")
        if not fnsku:
            continue
        month = _normalize_month(_pick(row, "month_of_charge"), filename)
        if not month:
            continue

        ais_total = 0.0
        for k, v in row.items():
            if k and k.startswith("ais_amount_charged_"):
                ais_total += _to_float(v) or 0.0

        umsf_breakdown: dict[str, dict[str, float]] = {}
        aged_181 = 0.0
        for tier in UMSF_TIERS:
            qty = _to_float(row.get(f"umsf_qty_{tier}")) or 0.0
            rate = _to_float(row.get(f"umsf_rate_{tier}")) or 0.0
            amt = _to_float(row.get(f"umsf_amount_{tier}")) or 0.0
            if tier != "0To180":
                aged_181 += qty
            if qty > 0 or amt > 0:
                umsf_breakdown[tier] = {
                    "qty": round(qty, 2),
                    "rate": round(rate, 4),
                    "amount": round(amt, 2),
                }

        rows.append({
            "marketplace": mkt,
            "month_of_charge": month,
            "fnsku": fnsku,
            "msku": _pick(row, "msku"),
            "asin": _pick(row, "asin"),
            "product_name": _pick(row, "product_name")[:512],
            "product_size_tier": _pick(row, "product_size_tier")[:32],
            "item_volume": _to_float(row.get("item_volume")),
            "avg_qty_on_hand": round(_to_float(row.get("average_quantity_on_hand")) or 0.0, 2),
            "aged_qty_181_plus": round(aged_181, 2),
            "est_base_msf": round(_to_float(row.get("est_base_msf")) or 0.0, 2),
            "est_sus": round(_to_float(row.get("est_sus")) or 0.0, 2),
            "ais_total": round(ais_total, 2),
            "current_total": round(_to_float(row.get("current_total")) or 0.0, 2),
            "umsf_total": round(_to_float(row.get("umsf_total")) or 0.0, 2),
            "delta_total": round(_to_float(row.get("delta_total")) or 0.0, 2),
            "delta_total_pct": _to_float(row.get("delta_total_pct")),
            "current_per_unit": _to_float(row.get("current_per_unit")),
            "umsf_per_unit": _to_float(row.get("umsf_per_unit")),
            "delta_per_unit": _to_float(row.get("delta_per_unit")),
            "fc_count": _to_int(row.get("fulfillment_center_count")),
            "umsf_breakdown_json": json.dumps(umsf_breakdown, ensure_ascii=False),
        })
    return rows
