"""Which Amazon Ads API calls change live state, and how to read/parse the objects they touch."""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class CallKind(Enum):
    READ = "READ"
    WRITE = "WRITE"
    REPORT_CREATE = "REPORT_CREATE"


_READ_POST_SUFFIXES = ("/list", "/export", "/search", "/budget/usage")
_READ_POST_PREFIXES = ("/adsApi/v1/query/",)
_READ_POST_EXACT = {"/history", "/v2/profiles", "/adsApi/v1/retrieve/reports"}
_REPORT_CREATE_EXACT = {"/reporting/reports", "/adsApi/v1/create/reports"}


def classify(method: str, path: str) -> CallKind:
    method = method.upper()
    path = path.split("?", 1)[0].rstrip("/")
    if method == "GET":
        return CallKind.READ
    if method == "POST" and path in _REPORT_CREATE_EXACT:
        return CallKind.REPORT_CREATE
    if method == "POST" and (
        path in _READ_POST_EXACT
        or path.startswith(_READ_POST_PREFIXES)
        or path.endswith(_READ_POST_SUFFIXES)
        or "recommendations" in path.lower()
    ):
        return CallKind.READ
    return CallKind.WRITE


@dataclass(frozen=True)
class EntitySpec:
    ad_product: str
    entity_type: str
    operation: str
    body_key: str | None
    id_field: str
    list_method: str
    list_path: str
    list_content_type: str | None
    list_accept: str | None
    list_id_filter: str | None
    list_key: str | None
    max_batch: int = 100
    delete_filter: str | None = None


def _sp(base: str, entity_type: str, body_key: str, id_field: str, ct: str, id_filter: str) -> dict:
    common = dict(
        ad_product="SP",
        entity_type=entity_type,
        body_key=body_key,
        id_field=id_field,
        list_method="POST",
        list_path=f"{base}/list",
        list_content_type=ct,
        list_accept=ct,
        list_id_filter=id_filter,
        list_key=body_key,
    )
    return {
        ("PUT", base): EntitySpec(operation="UPDATE", **common),
        ("POST", base): EntitySpec(operation="CREATE", **common),
        ("POST", f"{base}/delete"): EntitySpec(operation="DELETE", delete_filter=id_filter, **common),
    }


_V3 = "application/vnd.{}.v3+json"
_SPECS: dict[tuple[str, str], EntitySpec] = {}
for _base, _etype, _key, _id, _ct, _filter in [
    ("/sp/campaigns", "campaign", "campaigns", "campaignId", "spCampaign", "campaignIdFilter"),
    ("/sp/adGroups", "adGroup", "adGroups", "adGroupId", "spadGroup", "adGroupIdFilter"),
    ("/sp/keywords", "keyword", "keywords", "keywordId", "spKeyword", "keywordIdFilter"),
    ("/sp/targets", "target", "targetingClauses", "targetId", "spTargetingClause", "targetIdFilter"),
    ("/sp/productAds", "productAd", "productAds", "adId", "spProductAd", "adIdFilter"),
    ("/sp/negativeKeywords", "negativeKeyword", "negativeKeywords", "negativeKeywordId", "spNegativeKeyword", "negativeKeywordIdFilter"),
    ("/sp/campaignNegativeKeywords", "campaignNegativeKeyword", "campaignNegativeKeywords", "campaignNegativeKeywordId", "spCampaignNegativeKeyword", "campaignNegativeKeywordIdFilter"),
    ("/sp/negativeTargets", "negativeTarget", "negativeTargetingClauses", "targetId", "spNegativeTargetingClause", "negativeTargetIdFilter"),
    ("/sp/campaignNegativeTargets", "campaignNegativeTarget", "campaignNegativeTargetingClauses", "targetId", "spCampaignNegativeTargetingClause", "campaignNegativeTargetIdFilter"),
]:
    _SPECS.update(_sp(_base, _etype, _key, _id, _V3.format(_ct), _filter))


def write_spec(method: str, path: str) -> EntitySpec | None:
    return _SPECS.get((method.upper(), path.split("?", 1)[0].rstrip("/")))


def body_items(spec: EntitySpec, body) -> list[dict]:
    if spec.delete_filter:
        return [{spec.id_field: i} for i in (body or {}).get(spec.delete_filter, {}).get("include", [])]
    if spec.body_key is None:
        return list(body or [])
    return list((body or {}).get(spec.body_key, []))


def with_items(spec: EntitySpec, body, items: list[dict]):
    if spec.delete_filter:
        return {spec.delete_filter: {"include": [i[spec.id_field] for i in items]}}
    if spec.body_key is None:
        return list(items)
    return {**body, spec.body_key: list(items)}


def merge_responses(spec: EntitySpec | None, responses: list):
    if len(responses) == 1 or spec is None:
        return responses[0] if responses else None
    if all(isinstance(r, list) for r in responses):
        return [x for r in responses for x in r]
    merged = {"success": [], "error": []}
    for n, r in enumerate(responses):
        section = (r or {}).get(spec.body_key, {}) if isinstance(r, dict) else {}
        for part in ("success", "error"):
            for x in section.get(part, []) or []:
                merged[part].append({**x, "index": x.get("index", 0) + n * spec.max_batch})
    return {spec.body_key: merged}


def entity_key(spec: EntitySpec, entity_id) -> str:
    return f"{spec.ad_product}:{spec.entity_type}:{entity_id}"


@dataclass(frozen=True)
class ItemResult:
    index: int
    entity_id: str | None
    ok: bool
    error: str | None
    created_id: str | None


def parse_item_results(spec: EntitySpec, body, response) -> list[ItemResult]:
    items = body_items(spec, body)
    requested = [None if it.get(spec.id_field) is None else str(it.get(spec.id_field)) for it in items]
    if isinstance(response, list):
        out = []
        for i, r in enumerate(response):
            rid = r.get(spec.id_field)
            ok = str(r.get("code", "")).upper() == "SUCCESS"
            eid = str(rid) if rid is not None else (requested[i] if i < len(requested) else None)
            created = eid if ok and spec.operation == "CREATE" else None
            out.append(ItemResult(i, eid, ok, None if ok else str(r.get("description") or r), created))
        return out
    section = (response or {}).get(spec.body_key or "", response or {}) if isinstance(response, dict) else {}
    out = []
    for s in section.get("success", []) or []:
        i = s.get("index", 0)
        rid = s.get(spec.id_field)
        eid = str(rid) if rid is not None else (requested[i] if i < len(requested) else None)
        created = eid if spec.operation == "CREATE" else None
        out.append(ItemResult(i, eid, True, None, created))
    for e in section.get("error", []) or []:
        i = e.get("index", 0)
        out.append(ItemResult(i, requested[i] if i < len(requested) else None, False, str(e.get("errors", e)), None))
    return sorted(out, key=lambda r: r.index)
