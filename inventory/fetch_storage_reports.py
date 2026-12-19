"""Fetch EU (UK/DE) Monthly Storage Fee & Aged Inventory Surcharge reports from SP-API."""
from __future__ import annotations

import calendar
import csv
import gzip
import io
import os
from pathlib import Path
import sys
import time
from typing import Any
import urllib.error
import urllib.request

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from catalog.sync_sp import MARKETPLACES, SpApiReportClient, load_sp_credentials  # noqa: E402

REPORT_TYPES = {
    "msf": "GET_FBA_STORAGE_FEE_CHARGES_DATA",
    "ais": "GET_FBA_FULFILLMENT_LONGTERM_STORAGE_FEE_CHARGES_DATA",
}

DEFAULT_UK_DIR = Path(
    os.environ.get("PORTAL_STORAGE_FEE_DIR_UK", r"D:\Dropbox\Amazon\howgo\店铺数据\英国\仓储费")
)
DEFAULT_DE_DIR = Path(
    os.environ.get("PORTAL_STORAGE_FEE_DIR_DE", r"D:\Dropbox\Amazon\howgo\店铺数据\德国\仓储费")
)

COUNTRY_TARGETS = {
    "GB": ("UK", DEFAULT_UK_DIR),
    "DE": ("DE", DEFAULT_DE_DIR),
}


def iter_months(start_ym: str, end_ym: str) -> list[str]:
    sy, sm = (int(x) for x in start_ym.split("-"))
    ey, em = (int(x) for x in end_ym.split("-"))
    out: list[str] = []
    y, m = sy, sm
    while (y, m) <= (ey, em):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return out


def month_iso_bounds(ym: str) -> tuple[str, str]:
    y, m = (int(x) for x in ym.split("-"))
    last_day = calendar.monthrange(y, m)[1]
    return (
        f"{y:04d}-{m:02d}-01T00:00:00+00:00",
        f"{y:04d}-{m:02d}-{last_day:02d}T23:59:59+00:00",
    )


def _api_call(
    client: SpApiReportClient,
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    *,
    retries_429: int = 4,
) -> dict[str, Any]:
    for attempt in range(retries_429 + 1):
        try:
            return client._api_json(method, path, body)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            if exc.code in {401, 403}:
                # Force LWA token refresh and retry once
                if hasattr(client, "_token"):
                    client._token = None
                if hasattr(client, "_token_exp"):
                    client._token_exp = 0.0
                if attempt == 0:
                    continue
                raise RuntimeError(f"http_{exc.code}: {err_body[:180]}") from exc
            if exc.code == 429 and attempt < retries_429:
                wait_s = 125.0
                print(f"  [429 QuotaExceeded] sleeping {wait_s:.0f}s (attempt {attempt + 1}/{retries_429})...", flush=True)
                time.sleep(wait_s)
                continue
            raise RuntimeError(f"http_{exc.code}: {err_body[:180]}") from exc
        except Exception as exc:
            if attempt < 2:
                time.sleep(5.0)
                continue
            raise RuntimeError(f"net_error: {exc}") from exc
    raise RuntimeError("unreachable")


def _download_document_text(client: SpApiReportClient, document_id: str) -> str:
    doc = _api_call(client, "GET", f"/reports/2021-06-30/documents/{document_id}")
    raw = urllib.request.urlopen(doc["url"], timeout=60).read()
    if doc.get("compressionAlgorithm") == "GZIP":
        raw = gzip.decompress(raw)
    return raw.decode("utf-8-sig", errors="replace")


def _split_and_write_csv(
    text: str,
    kind: str,
    allowed_months: set[str],
    targets: dict[str, tuple[str, Path]],
    *,
    overwrite: bool = False,
) -> dict[tuple[str, str], tuple[Path, int]]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return {}
    delim = "\t" if "\t" in lines[0] else ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    try:
        headers = next(reader)
    except StopIteration:
        return {}
    h_lower = [h.strip().lower() for h in headers]
    country_col = "country_code" if kind == "msf" else "country"
    month_col = "month_of_charge" if kind == "msf" else "snapshot-date"
    if country_col not in h_lower or month_col not in h_lower:
        raise ValueError(f"Missing columns in {kind} report: {headers}")
    country_idx = h_lower.index(country_col)
    month_idx = h_lower.index(month_col)

    # (cc, ym) -> rows
    buckets: dict[tuple[str, str], list[list[str]]] = {}
    for row in reader:
        if not row or len(row) <= max(country_idx, month_idx):
            continue
        cc = row[country_idx].strip().upper()
        if cc not in targets:
            continue
        ym = row[month_idx].strip()[:7]
        if ym not in allowed_months:
            continue
        buckets.setdefault((cc, ym), []).append(row)

    prefix = "月仓储费报告" if kind == "msf" else "超龄库存附加费报告"
    written: dict[tuple[str, str], tuple[Path, int]] = {}
    for (cc, ym), rows in sorted(buckets.items()):
        mkt_code, out_dir = targets[cc]
        ym_compact = ym.replace("-", "")
        out_dir.mkdir(parents=True, exist_ok=True)
        out_path = out_dir / f"{prefix}-{ym_compact}.csv"
        if out_path.exists() and not overwrite:
            continue
        with out_path.open("w", encoding="utf-8", newline="") as fp:
            writer = csv.writer(fp, quoting=csv.QUOTE_ALL)
            writer.writerow(headers)
            writer.writerows(rows)
        written[(mkt_code, ym)] = (out_path, len(rows))
    return written


def _find_existing_done_report(
    existing: list[dict[str, Any]],
    report_type: str,
    ym: str,
) -> dict[str, Any] | None:
    target_prefix = f"{ym}-01"
    for r in existing:
        if r.get("reportType") != report_type or r.get("processingStatus") != "DONE":
            continue
        ds = str(r.get("dataStartTime") or "")
        de = str(r.get("dataEndTime") or "")
        mids = set(r.get("marketplaceIds") or [])
        if (
            ds.startswith(target_prefix)
            and de.startswith(ym)
            and MARKETPLACES["UK"].marketplace_id in mids
            and MARKETPLACES["DE"].marketplace_id in mids
        ):
            return r
    return None


def _find_existing_multi_month_report(
    existing: list[dict[str, Any]],
    report_type: str,
) -> dict[str, Any] | None:
    for r in existing:
        if r.get("reportType") != report_type or r.get("processingStatus") != "DONE":
            continue
        mids = set(r.get("marketplaceIds") or [])
        if MARKETPLACES["UK"].marketplace_id not in mids or MARKETPLACES["DE"].marketplace_id not in mids:
            continue
        ds = str(r.get("dataStartTime") or "")[:10]
        de = str(r.get("dataEndTime") or "")[:10]
        if ds and de and ds[:7] != de[:7]:
            return r
    return None


def _request_and_download_month(
    client: SpApiReportClient,
    report_type: str,
    ym: str,
    existing: list[dict[str, Any]],
    *,
    max_wait_sec: float = 180.0,
) -> tuple[str | None, str]:
    hit = _find_existing_done_report(existing, report_type, ym)
    if hit and hit.get("reportDocumentId"):
        return _download_document_text(client, hit["reportDocumentId"]), "reused"

    start_iso, end_iso = month_iso_bounds(ym)
    body = {
        "reportType": report_type,
        "marketplaceIds": [
            MARKETPLACES["UK"].marketplace_id,
            MARKETPLACES["DE"].marketplace_id,
        ],
        "dataStartTime": start_iso,
        "dataEndTime": end_iso,
    }
    try:
        created = _api_call(client, "POST", "/reports/2021-06-30/reports", body)
        report_id = created["reportId"]
    except Exception as exc:
        return None, str(exc)

    deadline = time.monotonic() + max_wait_sec
    delay = 3.0
    while time.monotonic() < deadline:
        info = _api_call(client, "GET", f"/reports/2021-06-30/reports/{report_id}")
        status = info.get("processingStatus")
        if status == "DONE":
            doc_id = info.get("reportDocumentId")
            if not doc_id:
                return None, "done_no_doc"
            return _download_document_text(client, doc_id), "created"
        if status == "DONE_NO_DATA":
            return None, "done_no_data"
        if status in {"CANCELLED", "FATAL"}:
            return None, f"status_{status}"
        time.sleep(delay)
        delay = min(delay * 1.5, 10.0)
    return None, "timeout"


def fetch_eu_storage_reports(
    *,
    msf_start: str = "2025-10",
    msf_end: str = "2026-11",
    ais_start: str = "2025-11",
    ais_end: str = "2026-11",
    overwrite: bool = False,
) -> dict[str, Any]:
    client = SpApiReportClient(load_sp_credentials("UK"))
    existing_resp = _api_call(
        client,
        "GET",
        "/reports/2021-06-30/reports"
        "?reportTypes=GET_FBA_STORAGE_FEE_CHARGES_DATA,GET_FBA_FULFILLMENT_LONGTERM_STORAGE_FEE_CHARGES_DATA"
        "&processingStatuses=DONE&pageSize=100",
    )
    existing = existing_resp.get("reports", [])

    plan = [
        ("msf", iter_months(msf_start, msf_end)),
        ("ais", iter_months(ais_start, ais_end)),
    ]
    summary: dict[str, Any] = {"written": [], "skipped": [], "errors": []}

    # 1. Fast path: split any existing multi-month DONE report first (e.g. 2026-09 ~ 2026-11)
    for kind, months in plan:
        allowed = set(months)
        multi = _find_existing_multi_month_report(existing, REPORT_TYPES[kind])
        if multi and multi.get("reportDocumentId"):
            text = _download_document_text(client, multi["reportDocumentId"])
            written = _split_and_write_csv(text, kind, allowed, COUNTRY_TARGETS, overwrite=overwrite)
            for (mkt_code, ym), (out_path, cnt) in written.items():
                summary["written"].append({
                    "marketplace": mkt_code,
                    "kind": kind,
                    "month": ym,
                    "rows": cnt,
                    "path": str(out_path),
                    "source": "reused_multi",
                })
                print(f"[{kind.upper()} {ym}] (reused_multi) -> {mkt_code}: {cnt} rows", flush=True)

    # 2. Fetch remaining missing months in reverse chronological order (newest first)
    for kind, months in plan:
        report_type = REPORT_TYPES[kind]
        prefix = "月仓储费报告" if kind == "msf" else "超龄库存附加费报告"
        for ym in reversed(months):
            ym_compact = ym.replace("-", "")
            if not overwrite and all(
                (out_dir / f"{prefix}-{ym_compact}.csv").exists()
                for _, out_dir in COUNTRY_TARGETS.values()
            ):
                summary["skipped"].append({"kind": kind, "month": ym, "reason": "already_exists"})
                continue

            text, source_state = _request_and_download_month(client, report_type, ym, existing)
            if text is None:
                entry = {"kind": kind, "month": ym, "reason": source_state}
                if source_state in {"done_no_data", "status_CANCELLED", "status_FATAL"}:
                    summary["skipped"].append(entry)
                else:
                    summary["errors"].append(entry)
                print(f"[{kind.upper()} {ym}] no data / skipped: {source_state}", flush=True)
                time.sleep(65.0)
                continue

            written = _split_and_write_csv(text, kind, {ym}, COUNTRY_TARGETS, overwrite=overwrite)
            for (mkt_code, _ym), (out_path, cnt) in written.items():
                summary["written"].append({
                    "marketplace": mkt_code,
                    "kind": kind,
                    "month": ym,
                    "rows": cnt,
                    "path": str(out_path),
                    "source": source_state,
                })
            print(
                f"[{kind.upper()} {ym}] ({source_state}) -> "
                + (", ".join(f"{k[0]}: {v[1]} rows" for k, v in written.items()) or "0 UK/DE rows"),
                flush=True,
            )
            if source_state == "created":
                time.sleep(65.0)
    return summary


if __name__ == "__main__":
    res = fetch_eu_storage_reports()
    print("=== SUMMARY ===")
    print("written:", len(res["written"]), "skipped:", len(res["skipped"]), "errors:", len(res["errors"]))
    for err in res["errors"]:
        print("  ERR:", err)
