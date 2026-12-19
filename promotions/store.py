"""Read and aggregate Brand Tailored Promotions Excel & ASIN CSV reports."""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta
import os
from pathlib import Path
import threading
from typing import Any

import openpyxl

DEFAULT_BTP_DIR = Path(
    os.environ.get("PORTAL_BTP_DIR", r"d:\Dropbox\Amazon\howgo\推广\站内\品牌定制促销")
)
EXCEL_FILENAME = "品牌定制促销.xlsx"
SUPPORTED_MARKETPLACES = ("US", "UK")


def _to_int(val: Any) -> int:
    if val is None or isinstance(val, bool):
        return 0
    if isinstance(val, (int, float)):
        return int(round(val))
    s = str(val).strip().replace(",", "")
    if not s or s.startswith("#"):
        return 0
    try:
        return int(round(float(s)))
    except ValueError:
        return 0


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip().replace(",", "").replace("$", "").replace("US", "").replace("%", "")
    if not s or s.startswith("#") or s.startswith("="):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _to_str(val: Any) -> str:
    if val is None:
        return ""
    return str(val).strip()


def _safe_div(num: float, den: float) -> float | None:
    if not den:
        return None
    return num / den


def _extract_months(date_range: str) -> list[str]:
    """Extract constituent YYYY-MM months (>=10 days each, or max-days month)."""
    if not date_range or "-" not in date_range:
        return []
    parts = [p.strip() for p in date_range.split("-")]
    if len(parts) != 2:
        return []

    def _parse_d(s: str) -> date | None:
        segs = [x for x in s.replace("-", "/").split("/") if x]
        if len(segs) != 3:
            return None
        return date(int(segs[0]), int(segs[1]), int(segs[2]))

    try:
        start_d = _parse_d(parts[0])
        end_d = _parse_d(parts[1])
    except ValueError:
        return []
    if start_d is None or end_d is None or end_d < start_d:
        return []

    counts: dict[str, int] = {}
    cur = start_d
    while cur <= end_d:
        ym = f"{cur.year:04d}-{cur.month:02d}"
        counts[ym] = counts.get(ym, 0) + 1
        cur += timedelta(days=1)
    kept = [ym for ym, cnt in sorted(counts.items()) if cnt >= 10]
    if not kept and counts:
        kept = [max(counts.items(), key=lambda kv: kv[1])[0]]
    return kept


class PromotionsStore:
    """Thread-safe, mtime-cached reader for BTP Excel & ASIN report CSVs."""

    def __init__(self, base_dir: Path | str | None = None, catalog_store: Any | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir is not None else DEFAULT_BTP_DIR
        self.catalog_store = catalog_store
        self._lock = threading.Lock()
        self._excel_mtime: float | None = None
        self._records_by_mkt: dict[str, list[dict[str, Any]]] = {}
        self._csv_cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}

    @property
    def excel_path(self) -> Path:
        return self.base_dir / EXCEL_FILENAME

    def clear_cache(self) -> None:
        with self._lock:
            self._excel_mtime = None
            self._records_by_mkt.clear()
            self._csv_cache.clear()

    def _load_workbook_if_needed(self) -> tuple[bool, float | None]:
        xlsx = self.excel_path
        if not xlsx.is_file():
            return False, None
        mtime = xlsx.stat().st_mtime
        with self._lock:
            if self._excel_mtime == mtime and self._records_by_mkt:
                return True, mtime

        wb = openpyxl.load_workbook(xlsx, data_only=True, read_only=True)
        parsed: dict[str, list[dict[str, Any]]] = {}
        try:
            for mkt in SUPPORTED_MARKETPLACES:
                if mkt not in wb.sheetnames:
                    parsed[mkt] = []
                    continue
                ws = wb[mkt]
                rows_out: list[dict[str, Any]] = []
                for idx, row in enumerate(ws.iter_rows(min_row=2, max_col=20, values_only=True), start=2):
                    if not row or all(v is None for v in row):
                        continue
                    batch_raw = row[0]
                    name = _to_str(row[4])
                    if batch_raw is None and not name:
                        continue
                    batch = _to_int(batch_raw)
                    goal = _to_str(row[1])
                    product = _to_str(row[2])
                    audience = _to_str(row[3])
                    views = _to_int(row[5])
                    applies = _to_int(row[6])
                    redemptions = _to_int(row[7])
                    sales = round(_to_float(row[8]) or 0.0, 2)
                    spend = round(_to_float(row[9]) or 0.0, 2)
                    cvr_val = _to_float(row[10])
                    if cvr_val is None:
                        cvr_val = (redemptions / views) if views > 0 else 0.0
                    aov = round(sales / redemptions, 2) if redemptions > 0 else None
                    roi = round(sales / spend, 2) if spend > 0 else None
                    spend_rate = round(spend / sales, 4) if sales > 0 else None
                    apply_to_redeem = round(redemptions / applies, 4) if applies > 0 else None

                    tracking_id = _to_str(row[12]).lstrip(": ").strip()
                    discount = _to_float(row[13])
                    budget = _to_float(row[14])
                    date_range = _to_str(row[15])
                    audience_detail = _to_str(row[16]).replace("\n", " ")
                    folder = _to_str(row[18])
                    asin_report = _to_str(row[19]) or None

                    has_csv = False
                    if folder and asin_report:
                        has_csv = (
                            (self.base_dir / mkt / folder / f"{asin_report}.csv").is_file()
                            or (self.base_dir / folder / f"{asin_report}.csv").is_file()
                        )

                    rows_out.append(
                        {
                            "row_index": idx,
                            "marketplace": mkt,
                            "batch": batch,
                            "goal": goal,
                            "product": product,
                            "audience": audience,
                            "name": name,
                            "views": views,
                            "applies": applies,
                            "redemptions": redemptions,
                            "sales": sales,
                            "spend": spend,
                            "cvr": round(cvr_val, 5),
                            "aov": aov,
                            "roi": roi,
                            "spend_rate": spend_rate,
                            "apply_to_redeem": apply_to_redeem,
                            "tracking_id": tracking_id,
                            "discount": discount,
                            "budget": budget,
                            "date_range": date_range,
                            "audience_detail": audience_detail,
                            "folder": folder,
                            "asin_report": asin_report,
                            "has_csv": has_csv,
                        }
                    )
                parsed[mkt] = rows_out
        finally:
            wb.close()

        with self._lock:
            self._excel_mtime = mtime
            self._records_by_mkt = parsed
        return True, mtime

    def _filter_records(
        self,
        records: list[dict[str, Any]],
        *,
        batch: int | None = None,
        goal: str | None = None,
        product: str | None = None,
        audience: str | None = None,
        search: str | None = None,
    ) -> list[dict[str, Any]]:
        q = (search or "").strip().lower()
        goal_f = (goal or "").strip()
        prod_f = (product or "").strip()
        aud_f = (audience or "").strip()

        out: list[dict[str, Any]] = []
        for r in records:
            if batch is not None and r["batch"] != batch:
                continue
            if goal_f and r["goal"] != goal_f:
                continue
            if prod_f and r["product"] != prod_f:
                continue
            if aud_f and r["audience"] != aud_f:
                continue
            if q:
                hay = " ".join(
                    [
                        r["name"],
                        r["goal"],
                        r["product"],
                        r["audience"],
                        r["tracking_id"],
                        r["folder"],
                        r["date_range"],
                    ]
                ).lower()
                if q not in hay:
                    continue
            out.append(r)
        return out

    @staticmethod
    def _aggregate_group(rows: list[dict[str, Any]]) -> dict[str, Any]:
        views = sum(r["views"] for r in rows)
        applies = sum(r["applies"] for r in rows)
        redemptions = sum(r["redemptions"] for r in rows)
        sales = round(sum(r["sales"] for r in rows), 2)
        spend = round(sum(r["spend"] for r in rows), 2)
        cvr = round(redemptions / views, 5) if views > 0 else 0.0
        aov = round(sales / redemptions, 2) if redemptions > 0 else None
        roi = round(sales / spend, 2) if spend > 0 else None
        spend_rate = round(spend / sales, 4) if sales > 0 else None
        apply_to_redeem = round(redemptions / applies, 4) if applies > 0 else None
        return {
            "count": len(rows),
            "views": views,
            "applies": applies,
            "redemptions": redemptions,
            "sales": sales,
            "spend": spend,
            "cvr": cvr,
            "aov": aov,
            "roi": roi,
            "spend_rate": spend_rate,
            "apply_to_redeem": apply_to_redeem,
            "csv_count": sum(1 for r in rows if r["has_csv"]),
        }

    def get_overview(
        self,
        *,
        marketplace: str = "US",
        batch: int | None = None,
        goal: str | None = None,
        product: str | None = None,
        audience: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        mkt = (marketplace or "US").strip().upper()
        if mkt not in SUPPORTED_MARKETPLACES:
            mkt = "US"

        available, mtime = self._load_workbook_if_needed()
        if not available:
            return {
                "meta": {
                    "available": False,
                    "excel_path": str(self.excel_path),
                    "updated_at": None,
                    "marketplace": mkt,
                },
                "summary": self._aggregate_group([]),
                "filters": {
                    "marketplaces": list(SUPPORTED_MARKETPLACES),
                    "batches": [],
                    "goals": [],
                    "products": [],
                    "audiences": [],
                },
                "batch_trend": [],
                "monthly_trend": [],
                "by_goal": [],
                "by_audience": [],
                "rows": [],
            }

        with self._lock:
            all_mkt_rows = list(self._records_by_mkt.get(mkt, []))

        # Build filter options from all rows in the marketplace
        batch_meta: dict[int, dict[str, Any]] = {}
        goals_set: list[str] = []
        products_set: list[str] = []
        audiences_set: list[str] = []
        for r in all_mkt_rows:
            b = r["batch"]
            if b not in batch_meta:
                batch_meta[b] = {
                    "batch": b,
                    "folder": r["folder"],
                    "date_range": r["date_range"],
                    "count": 0,
                }
            batch_meta[b]["count"] += 1
            if r["goal"] and r["goal"] not in goals_set:
                goals_set.append(r["goal"])
            if r["product"] and r["product"] not in products_set:
                products_set.append(r["product"])
            if r["audience"] and r["audience"] not in audiences_set:
                audiences_set.append(r["audience"])

        filtered = self._filter_records(
            all_mkt_rows,
            batch=batch,
            goal=goal,
            product=product,
            audience=audience,
            search=search,
        )
        summary = self._aggregate_group(filtered)
        summary["batch_count"] = len({r["batch"] for r in filtered})
        total_sales = summary["sales"]

        # Batch trend (respecting goal/product/audience/search, ignoring batch filter so user sees full timeline)
        trend_rows = self._filter_records(
            all_mkt_rows,
            batch=None,
            goal=goal,
            product=product,
            audience=audience,
            search=search,
        )
        by_batch_map: dict[int, list[dict[str, Any]]] = {}
        for r in trend_rows:
            by_batch_map.setdefault(r["batch"], []).append(r)

        batch_trend: list[dict[str, Any]] = []
        for b in sorted(by_batch_map.keys()):
            agg = self._aggregate_group(by_batch_map[b])
            agg["batch"] = b
            agg["folder"] = batch_meta[b]["folder"]
            agg["date_range"] = batch_meta[b]["date_range"]
            batch_trend.append(agg)

        # Monthly even-split trend
        month_buckets: dict[str, dict[str, Any]] = {}
        for b_item in batch_trend:
            months = _extract_months(b_item["date_range"])
            if not months:
                months = [b_item["folder"] or f"B{b_item['batch']}"]
            n = len(months)
            for m in months:
                bucket = month_buckets.setdefault(
                    m,
                    {
                        "month": m,
                        "label": m[2:] if len(m) == 7 and m[4] == "-" else m,
                        "views": 0.0,
                        "applies": 0.0,
                        "redemptions": 0.0,
                        "sales": 0.0,
                        "spend": 0.0,
                        "source_batches": [],
                        "split_months": n,
                        "is_split": n > 1,
                        "date_range": b_item["date_range"],
                    },
                )
                bucket["views"] += b_item["views"] / n
                bucket["applies"] += b_item["applies"] / n
                bucket["redemptions"] += b_item["redemptions"] / n
                bucket["sales"] += b_item["sales"] / n
                bucket["spend"] += b_item["spend"] / n
                if b_item["batch"] not in bucket["source_batches"]:
                    bucket["source_batches"].append(b_item["batch"])
                if n > 1:
                    bucket["is_split"] = True
                    bucket["split_months"] = max(bucket["split_months"], n)

        monthly_trend: list[dict[str, Any]] = []
        for m in sorted(month_buckets.keys()):
            bk = month_buckets[m]
            v = round(bk["views"])
            ap = round(bk["applies"])
            red = round(bk["redemptions"])
            sal = round(bk["sales"], 2)
            sp = round(bk["spend"], 2)
            monthly_trend.append(
                {
                    "month": bk["month"],
                    "label": bk["label"],
                    "views": v,
                    "applies": ap,
                    "redemptions": red,
                    "sales": sal,
                    "spend": sp,
                    "cvr": round(bk["redemptions"] / bk["views"], 5) if bk["views"] > 0 else 0.0,
                    "aov": round(bk["sales"] / bk["redemptions"], 2) if bk["redemptions"] > 0 else None,
                    "roi": round(bk["sales"] / bk["spend"], 2) if bk["spend"] > 0 else None,
                    "source_batches": bk["source_batches"],
                    "is_split": bk["is_split"],
                    "split_months": bk["split_months"],
                    "date_range": bk["date_range"],
                }
            )

        # Group by goal
        goal_map: dict[str, list[dict[str, Any]]] = {}
        for r in filtered:
            goal_map.setdefault(r["goal"] or "未分类", []).append(r)
        by_goal: list[dict[str, Any]] = []
        for g_name, g_rows in goal_map.items():
            agg = self._aggregate_group(g_rows)
            agg["goal"] = g_name
            agg["sales_share"] = round(agg["sales"] / total_sales, 4) if total_sales > 0 else 0.0
            by_goal.append(agg)
        by_goal.sort(key=lambda x: x["sales"], reverse=True)

        # Group by audience
        aud_map: dict[str, list[dict[str, Any]]] = {}
        for r in filtered:
            aud_map.setdefault(r["audience"] or "未分类", []).append(r)
        by_audience: list[dict[str, Any]] = []
        for a_name, a_rows in aud_map.items():
            agg = self._aggregate_group(a_rows)
            agg["audience"] = a_name
            agg["goal"] = next((x["goal"] for x in a_rows if x["goal"]), "未分类")
            agg["sales_share"] = round(agg["sales"] / total_sales, 4) if total_sales > 0 else 0.0
            by_audience.append(agg)
        by_audience.sort(key=lambda x: (x["sales"], x["redemptions"]), reverse=True)

        rows_sorted = sorted(filtered, key=lambda r: (-r["batch"], -r["sales"], -r["views"]))
        updated_at = (
            datetime.fromtimestamp(mtime).astimezone().isoformat(timespec="seconds")
            if mtime is not None
            else None
        )

        return {
            "meta": {
                "available": True,
                "excel_path": str(self.excel_path),
                "updated_at": updated_at,
                "marketplace": mkt,
            },
            "summary": summary,
            "filters": {
                "marketplaces": list(SUPPORTED_MARKETPLACES),
                "batches": [batch_meta[b] for b in sorted(batch_meta.keys(), reverse=True)],
                "goals": goals_set,
                "products": products_set,
                "audiences": audiences_set,
            },
            "batch_trend": batch_trend,
            "monthly_trend": monthly_trend,
            "by_goal": by_goal,
            "by_audience": by_audience,
            "rows": rows_sorted,
        }

    def _resolve_csv_path(self, folder: str, report: str, marketplace: str = "US") -> Path:
        folder_clean = (folder or "").strip()
        report_clean = (report or "").strip()
        mkt_clean = (marketplace or "US").strip().upper()
        if mkt_clean not in SUPPORTED_MARKETPLACES:
            mkt_clean = "US"
        if not folder_clean or not report_clean:
            raise ValueError("缺少 folder 或 report 参数")
        if any(sep in folder_clean for sep in ("/", "\\", "..")) or any(
            sep in report_clean for sep in ("/", "\\", "..")
        ):
            raise ValueError("非法的路径参数")
        fname = report_clean if report_clean.endswith(".csv") else f"{report_clean}.csv"
        base_resolved = self.base_dir.resolve()
        mkt_target = (self.base_dir / mkt_clean / folder_clean / fname).resolve()
        if base_resolved in mkt_target.parents and mkt_target.is_file():
            return mkt_target
        legacy_target = (self.base_dir / folder_clean / fname).resolve()
        if base_resolved not in legacy_target.parents:
            raise ValueError("非法路径访问")
        return legacy_target

    def _read_csv_cached(self, folder: str, report: str, marketplace: str = "US") -> dict[str, Any]:
        target = self._resolve_csv_path(folder, report, marketplace=marketplace)
        if not target.is_file():
            raise FileNotFoundError(f"找不到 ASIN 报告文件: {marketplace}/{folder}/{target.name}")
        mtime = target.stat().st_mtime
        cache_key = (marketplace.upper(), folder, target.name)
        with self._lock:
            cached = self._csv_cache.get(cache_key)
            if cached and cached[0] == mtime:
                return cached[1]

        asins: list[dict[str, Any]] = []
        promo_name = ""
        with target.open("r", encoding="utf-8-sig", errors="replace", newline="") as fp:
            reader = csv.DictReader(fp)
            for row in reader:
                if not promo_name:
                    promo_name = _to_str(row.get("Promotion Name"))
                asin = _to_str(row.get("ASIN Number"))
                if not asin:
                    continue
                views = _to_int(row.get("Glance Views"))
                redemptions = _to_int(row.get("Redemptions"))
                sales = round(_to_float(row.get("Sales")) or 0.0, 2)
                spend = round(_to_float(row.get("Spend")) or 0.0, 2)
                cvr_pct = _to_float(row.get("Conversion Rate"))
                if cvr_pct is not None:
                    cvr = round(cvr_pct / 100.0, 5)
                else:
                    cvr = round(redemptions / views, 5) if views > 0 else 0.0
                aov = round(sales / redemptions, 2) if redemptions > 0 else None
                roi = round(sales / spend, 2) if spend > 0 else None
                asins.append(
                    {
                        "asin": asin,
                        "asin_name": _to_str(row.get("ASIN Name")),
                        "start_date": _to_str(row.get("Promotion Start Date")),
                        "end_date": _to_str(row.get("Promotion End Date")),
                        "views": views,
                        "redemptions": redemptions,
                        "sales": sales,
                        "spend": spend,
                        "cvr": cvr,
                        "aov": aov,
                        "roi": roi,
                    }
                )

        asins.sort(key=lambda x: (-x["sales"], -x["redemptions"], -x["views"], x["asin"]))
        tot_views = sum(x["views"] for x in asins)
        tot_red = sum(x["redemptions"] for x in asins)
        tot_sales = round(sum(x["sales"] for x in asins), 2)
        tot_spend = round(sum(x["spend"] for x in asins), 2)
        payload = {
            "promotion_name": promo_name,
            "folder": folder,
            "report": target.stem if target.suffix == ".csv" else target.name,
            "filename": target.name,
            "totals": {
                "asin_count": len(asins),
                "views": tot_views,
                "redemptions": tot_red,
                "sales": tot_sales,
                "spend": tot_spend,
                "cvr": round(tot_red / tot_views, 5) if tot_views > 0 else 0.0,
                "aov": round(tot_sales / tot_red, 2) if tot_red > 0 else None,
                "roi": round(tot_sales / tot_spend, 2) if tot_spend > 0 else None,
            },
            "asins": asins,
        }
        with self._lock:
            self._csv_cache[cache_key] = (mtime, payload)
        return payload

    def _get_asin_catalog_map(self, marketplace: str) -> dict[str, dict[str, str]]:
        if self.catalog_store is None:
            return {}
        try:
            res = self.catalog_store.query_skus(marketplace=marketplace, limit=5000)
        except Exception:
            return {}
        items = res.get("items", []) if isinstance(res, dict) else (res or [])
        mapping: dict[str, dict[str, str]] = {}
        for item in items:
            asin = _to_str(item.get("asin")).upper()
            if not asin:
                continue
            line = _to_str(item.get("product_line"))
            sku = _to_str(item.get("local_sku")) or _to_str(item.get("msku"))
            local_name = _to_str(item.get("local_name"))
            prev = mapping.get(asin)
            if prev is None:
                mapping[asin] = {"product_line": line, "sku": sku, "local_name": local_name}
            else:
                if not prev["product_line"] and line:
                    prev["product_line"] = line
                if not prev["sku"] and sku:
                    prev["sku"] = sku
                if not prev["local_name"] and local_name:
                    prev["local_name"] = local_name
        return mapping

    def get_asin_detail(self, folder: str, report: str, marketplace: str = "US") -> dict[str, Any]:
        detail = self._read_csv_cached(folder, report, marketplace=marketplace)
        mkt = (marketplace or "US").strip().upper()
        cat_map = self._get_asin_catalog_map(mkt)
        enriched_asins: list[dict[str, Any]] = []
        for item in detail.get("asins", []):
            meta = cat_map.get(item["asin"].upper(), {})
            enriched_asins.append(
                {
                    **item,
                    "product_line": meta.get("product_line") or "未归类",
                    "sku": meta.get("sku") or "",
                    "local_name": meta.get("local_name") or "",
                }
            )
        return {**detail, "asins": enriched_asins}

    def get_asin_ranking(
        self,
        *,
        marketplace: str = "US",
        batch: int | None = None,
        goal: str | None = None,
        product: str | None = None,
        audience: str | None = None,
        search: str | None = None,
        asin_search: str | None = None,
        limit: int = 120,
    ) -> dict[str, Any]:
        mkt = (marketplace or "US").strip().upper()
        if mkt not in SUPPORTED_MARKETPLACES:
            mkt = "US"

        available, _ = self._load_workbook_if_needed()
        if not available:
            return {"totals": {"asin_count": 0, "promo_csv_count": 0}, "asins": []}

        with self._lock:
            all_mkt_rows = list(self._records_by_mkt.get(mkt, []))

        matched = self._filter_records(
            all_mkt_rows,
            batch=batch,
            goal=goal,
            product=product,
            audience=audience,
            search=search,
        )
        cat_map = self._get_asin_catalog_map(mkt)

        agg: dict[str, dict[str, Any]] = {}
        csv_loaded = 0
        for r in matched:
            if not r["has_csv"] or not r["folder"] or not r["asin_report"]:
                continue
            try:
                detail = self._read_csv_cached(r["folder"], r["asin_report"], marketplace=mkt)
            except (FileNotFoundError, ValueError):
                continue
            csv_loaded += 1
            for item in detail["asins"]:
                asin = item["asin"]
                entry = agg.get(asin)
                if entry is None:
                    meta = cat_map.get(asin.upper(), {})
                    entry = {
                        "asin": asin,
                        "asin_name": item["asin_name"],
                        "product_line": meta.get("product_line") or "未归类",
                        "sku": meta.get("sku") or "",
                        "local_name": meta.get("local_name") or "",
                        "promo_count": 0,
                        "views": 0,
                        "redemptions": 0,
                        "sales": 0.0,
                        "spend": 0.0,
                    }
                    agg[asin] = entry
                elif not entry["asin_name"] and item["asin_name"]:
                    entry["asin_name"] = item["asin_name"]
                entry["promo_count"] += 1
                entry["views"] += item["views"]
                entry["redemptions"] += item["redemptions"]
                entry["sales"] += item["sales"]
                entry["spend"] += item["spend"]

        q_asin = (asin_search or "").strip().lower()
        rows_out: list[dict[str, Any]] = []
        for entry in agg.values():
            if q_asin and (
                q_asin not in entry["asin"].lower()
                and q_asin not in entry["sku"].lower()
                and q_asin not in entry["local_name"].lower()
                and q_asin not in entry["product_line"].lower()
            ):
                continue
            sales = round(entry["sales"], 2)
            spend = round(entry["spend"], 2)
            views = entry["views"]
            red = entry["redemptions"]
            rows_out.append(
                {
                    "asin": entry["asin"],
                    "asin_name": entry["asin_name"],
                    "product_line": entry["product_line"],
                    "sku": entry["sku"],
                    "local_name": entry["local_name"],
                    "promo_count": entry["promo_count"],
                    "views": views,
                    "redemptions": red,
                    "sales": sales,
                    "spend": spend,
                    "cvr": round(red / views, 5) if views > 0 else 0.0,
                    "aov": round(sales / red, 2) if red > 0 else None,
                    "roi": round(sales / spend, 2) if spend > 0 else None,
                }
            )

        rows_out.sort(key=lambda x: (-x["sales"], -x["redemptions"], -x["views"], x["asin"]))
        tot_views = sum(x["views"] for x in rows_out)
        tot_red = sum(x["redemptions"] for x in rows_out)
        tot_sales = round(sum(x["sales"] for x in rows_out), 2)
        tot_spend = round(sum(x["spend"] for x in rows_out), 2)

        return {
            "totals": {
                "asin_count": len(rows_out),
                "promo_csv_count": csv_loaded,
                "views": tot_views,
                "redemptions": tot_red,
                "sales": tot_sales,
                "spend": tot_spend,
                "cvr": round(tot_red / tot_views, 5) if tot_views > 0 else 0.0,
                "aov": round(tot_sales / tot_red, 2) if tot_red > 0 else None,
                "roi": round(tot_sales / tot_spend, 2) if tot_spend > 0 else None,
            },
            "asins": rows_out[: max(1, min(limit, 500))],
        }

    def get_product_summary(
        self,
        *,
        marketplace: str = "US",
        batch: int | None = None,
        goal: str | None = None,
        product: str | None = None,
        audience: str | None = None,
        search: str | None = None,
    ) -> dict[str, Any]:
        mkt = (marketplace or "US").strip().upper()
        if mkt not in SUPPORTED_MARKETPLACES:
            mkt = "US"

        available, _ = self._load_workbook_if_needed()
        if not available:
            return {"totals": {"product_count": 0, "promo_csv_count": 0}, "products": []}

        with self._lock:
            all_mkt_rows = list(self._records_by_mkt.get(mkt, []))

        matched = self._filter_records(
            all_mkt_rows,
            batch=batch,
            goal=goal,
            product=product,
            audience=audience,
            search=search,
        )
        cat_map = self._get_asin_catalog_map(mkt)

        agg: dict[str, dict[str, Any]] = {}
        csv_loaded = 0
        for r in matched:
            if not r["has_csv"] or not r["folder"] or not r["asin_report"]:
                continue
            try:
                detail = self._read_csv_cached(r["folder"], r["asin_report"], marketplace=mkt)
            except (FileNotFoundError, ValueError):
                continue
            csv_loaded += 1
            promo_key = r["tracking_id"] or r["name"]
            for item in detail["asins"]:
                asin = item["asin"].upper()
                meta = cat_map.get(asin, {})
                line = meta.get("product_line") or "未归类"
                entry = agg.get(line)
                if entry is None:
                    entry = {
                        "product_line": line,
                        "asins": set(),
                        "asin_map": {},
                        "promos": set(),
                        "views": 0,
                        "redemptions": 0,
                        "sales": 0.0,
                        "spend": 0.0,
                    }
                    agg[line] = entry
                entry["asins"].add(asin)
                entry["promos"].add(promo_key)
                entry["views"] += item["views"]
                entry["redemptions"] += item["redemptions"]
                entry["sales"] += item["sales"]
                entry["spend"] += item["spend"]

                a_entry = entry["asin_map"].get(asin)
                if a_entry is None:
                    a_entry = {
                        "asin": asin,
                        "asin_name": item["asin_name"],
                        "sku": meta.get("sku") or "",
                        "local_name": meta.get("local_name") or "",
                        "promos": set(),
                        "views": 0,
                        "redemptions": 0,
                        "sales": 0.0,
                        "spend": 0.0,
                    }
                    entry["asin_map"][asin] = a_entry
                elif not a_entry["asin_name"] and item["asin_name"]:
                    a_entry["asin_name"] = item["asin_name"]
                a_entry["promos"].add(promo_key)
                a_entry["views"] += item["views"]
                a_entry["redemptions"] += item["redemptions"]
                a_entry["sales"] += item["sales"]
                a_entry["spend"] += item["spend"]

        total_sales = round(sum(e["sales"] for e in agg.values()), 2)
        total_spend = round(sum(e["spend"] for e in agg.values()), 2)
        total_views = sum(e["views"] for e in agg.values())
        total_red = sum(e["redemptions"] for e in agg.values())

        products_out: list[dict[str, Any]] = []
        for entry in agg.values():
            sal = round(entry["sales"], 2)
            sp = round(entry["spend"], 2)
            vw = entry["views"]
            rd = entry["redemptions"]

            child_asins: list[dict[str, Any]] = []
            for ae in entry["asin_map"].values():
                a_sal = round(ae["sales"], 2)
                a_sp = round(ae["spend"], 2)
                a_vw = ae["views"]
                a_rd = ae["redemptions"]
                child_asins.append(
                    {
                        "asin": ae["asin"],
                        "asin_name": ae["asin_name"],
                        "sku": ae["sku"],
                        "local_name": ae["local_name"],
                        "promo_count": len(ae["promos"]),
                        "views": a_vw,
                        "redemptions": a_rd,
                        "sales": a_sal,
                        "spend": a_sp,
                        "sales_share": round(a_sal / sal, 4) if sal > 0 else 0.0,
                        "cvr": round(a_rd / a_vw, 5) if a_vw > 0 else 0.0,
                        "aov": round(a_sal / a_rd, 2) if a_rd > 0 else None,
                        "roi": round(a_sal / a_sp, 2) if a_sp > 0 else None,
                        "spend_rate": round(a_sp / a_sal, 4) if a_sal > 0 else None,
                    }
                )
            child_asins.sort(key=lambda x: (-x["sales"], -x["redemptions"], -x["views"], x["asin"]))

            products_out.append(
                {
                    "product_line": entry["product_line"],
                    "asin_count": len(entry["asins"]),
                    "promo_count": len(entry["promos"]),
                    "views": vw,
                    "redemptions": rd,
                    "sales": sal,
                    "spend": sp,
                    "sales_share": round(sal / total_sales, 4) if total_sales > 0 else 0.0,
                    "cvr": round(rd / vw, 5) if vw > 0 else 0.0,
                    "aov": round(sal / rd, 2) if rd > 0 else None,
                    "roi": round(sal / sp, 2) if sp > 0 else None,
                    "spend_rate": round(sp / sal, 4) if sal > 0 else None,
                    "asins": child_asins,
                }
            )

        products_out.sort(key=lambda x: (-x["sales"], -x["redemptions"], -x["views"], x["product_line"]))
        return {
            "totals": {
                "product_count": len(products_out),
                "promo_csv_count": csv_loaded,
                "views": total_views,
                "redemptions": total_red,
                "sales": total_sales,
                "spend": total_spend,
                "cvr": round(total_red / total_views, 5) if total_views > 0 else 0.0,
                "aov": round(total_sales / total_red, 2) if total_red > 0 else None,
                "roi": round(total_sales / total_spend, 2) if total_spend > 0 else None,
            },
            "products": products_out,
        }


_DEFAULT_STORE: PromotionsStore | None = None


def default_promotions_store() -> PromotionsStore:
    global _DEFAULT_STORE
    if _DEFAULT_STORE is None:
        _DEFAULT_STORE = PromotionsStore()
    return _DEFAULT_STORE
