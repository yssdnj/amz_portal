"""Batch campaign-name to campaign-id lookup workflow."""
from __future__ import annotations

from .name_normalization import _normalize_camp_name


def split_campaign_names(value) -> list[str]:
    if isinstance(value, list):
        raw = value
    else:
        raw = str(value or "").splitlines()
    return [str(item).strip() for item in raw if str(item).strip()]


def _campaign_row(campaign: dict) -> dict:
    return {
        "campaignId": str(campaign.get("campaignId") or ""),
        "name": campaign.get("name") or "",
        "state": campaign.get("state") or "",
        "strategy": ((campaign.get("dynamicBidding") or {}).get("strategy") or ""),
        "portfolioId": str(campaign.get("portfolioId") or ""),
    }


def _search_campaigns(ads, query: str, match_type: str, max_results: int = 100) -> list[dict]:
    result = ads.sp_campaigns.list(
        name_filter=[query],
        max_results=max_results,
    )
    campaigns = result.get("campaigns", [])
    if match_type == "EXACT":
        return [campaign for campaign in campaigns if str(campaign.get("name") or "").strip() == query]
    return campaigns


def lookup_campaign_ids(ads, names: list[str]) -> dict:
    rows = []
    for raw_name in names:
        exact_matches = _search_campaigns(ads, raw_name, "EXACT")
        if exact_matches:
            rows.append({
                "inputName": raw_name,
                "normalizedName": _normalize_camp_name(raw_name),
                "matchType": "EXACT",
                "status": "MATCHED" if len(exact_matches) == 1 else "MULTIPLE",
                "matches": [_campaign_row(campaign) for campaign in exact_matches],
            })
            continue

        normalized = _normalize_camp_name(raw_name)
        candidates = _search_campaigns(ads, normalized, "PREFIX")
        prefix_matches = [
            campaign for campaign in candidates
            if str(campaign.get("name") or "").strip().startswith(normalized)
        ]
        rows.append({
            "inputName": raw_name,
            "normalizedName": normalized,
            "matchType": "NORMALIZED_PREFIX" if prefix_matches else "NOT_FOUND",
            "status": "MATCHED" if len(prefix_matches) == 1 else ("MULTIPLE" if prefix_matches else "NOT_FOUND"),
            "matches": [_campaign_row(campaign) for campaign in prefix_matches],
        })

    return {"rows": rows}
