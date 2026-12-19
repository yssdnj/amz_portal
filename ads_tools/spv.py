"""Sponsored Products Video business workflows."""
from __future__ import annotations

import csv
import io
import re
import time
from collections import defaultdict
from typing import Any

from .campaign_lookup import split_campaign_names

PRODUCT_ADS_CT = "application/vnd.spproductAd.v3+json"
ASSET_ID_RE = re.compile(r"(amzn1\.assetlibrary\.asset1\.[A-Za-z0-9]+)")
ASSET_VERSION_RE = re.compile(r"/(version_[A-Za-z0-9_-]+)(?:[/?#]|$)")
FEATURE_NAME_MAX = 15
FEATURE_DESCRIPTION_MAX = 55
MAX_SPV_VIDEOS = 5
EXISTING_VIDEO_HANDLING_SKIP = "skip"
EXISTING_VIDEO_HANDLING_UPDATE_TEXT = "update_text"
EXISTING_VIDEO_HANDLING_VALUES = {
    EXISTING_VIDEO_HANDLING_SKIP,
    EXISTING_VIDEO_HANDLING_UPDATE_TEXT,
}


def split_lines(value: Any) -> list[str]:
    if isinstance(value, list):
        raw = value
    else:
        raw = re.split(r"[\n,;\s]+", str(value or ""))
    return [str(item).strip() for item in raw if str(item).strip()]


def parse_video_rows(value: Any) -> list[dict]:
    if isinstance(value, list):
        videos = []
        if len(value) > MAX_SPV_VIDEOS:
            raise ValueError(f"最多支持 {MAX_SPV_VIDEOS} 个视频")
        for index, row in enumerate(value, start=1):
            if row.get("asset_link") or row.get("assetLink"):
                try:
                    videos.append(
                        parse_single_video(
                            row.get("asset_link") or row.get("assetLink") or "",
                            row.get("headline") or row.get("feature_name") or row.get("featureName") or "",
                            row.get("description") or row.get("feature_description") or row.get("featureDescription") or "",
                            row.get("existing_video_handling") or row.get("existingVideoHandling"),
                        )
                    )
                except ValueError as error:
                    raise ValueError(f"第 {index} 个视频：{error}") from error
            else:
                videos.extend(_parse_legacy_video_rows([row], offset=index - 1))
        return videos

    text = str(value or "").strip()
    if not text:
        return []
    reader = csv.DictReader(io.StringIO(text))
    rows = list(reader)
    if len(rows) > MAX_SPV_VIDEOS:
        raise ValueError(f"最多支持 {MAX_SPV_VIDEOS} 个视频")
    return _parse_legacy_video_rows(rows)


def _parse_legacy_video_rows(rows: list[dict], offset: int = 0) -> list[dict]:
    videos = []
    for index, row in enumerate(rows, start=1 + offset):
        asset_id = str(row.get("assetId") or row.get("asset_id") or "").strip()
        asset_version = str(row.get("assetVersion") or row.get("asset_version") or "version_v1").strip()
        headline = str(row.get("headline") or "").strip()
        description = str(row.get("description") or "").strip()
        if not asset_id:
            raise ValueError(f"第 {index} 个视频：缺少 assetId")
        if not asset_version:
            raise ValueError(f"第 {index} 个视频：缺少 assetVersion")
        if not headline:
            raise ValueError(f"第 {index} 个视频：缺少卖点标题")
        if not description:
            raise ValueError(f"第 {index} 个视频：缺少卖点描述")
        videos.append({
            "assetId": asset_id,
            "assetVersion": asset_version,
            "headline": headline,
            "description": description,
        })
    return videos


def parse_asset_link(value: str) -> tuple[str, str]:
    text = str(value or "").strip()
    asset_match = ASSET_ID_RE.search(text)
    if not asset_match:
        raise ValueError("素材链接必须包含 amzn1.assetlibrary.asset1 格式的素材 ID")
    version_match = ASSET_VERSION_RE.search(text)
    return asset_match.group(1), (version_match.group(1) if version_match else "version_v1")


def parse_single_video(asset_link: str, headline: str, description: str, existing_video_handling: Any = None) -> dict:
    asset_id, asset_version = parse_asset_link(asset_link)
    headline = str(headline or "").strip()
    description = str(description or "").strip()
    if not headline:
        raise ValueError("卖点标题不能为空")
    if len(headline) > FEATURE_NAME_MAX:
        raise ValueError(f"卖点标题不能超过 {FEATURE_NAME_MAX} 个字符")
    if not description:
        raise ValueError("卖点描述不能为空")
    if len(description) > FEATURE_DESCRIPTION_MAX:
        raise ValueError(f"卖点描述不能超过 {FEATURE_DESCRIPTION_MAX} 个字符")
    video = {
        "assetId": asset_id,
        "assetVersion": asset_version,
        "headline": headline,
        "description": description,
    }
    if existing_video_handling:
        video["existingVideoHandling"] = normalize_existing_video_handling(existing_video_handling)
    return video


def parse_videos_from_request(data: dict) -> list[dict]:
    videos_value = data.get("videos")
    if isinstance(videos_value, list):
        return parse_video_rows(videos_value)
    asset_link = str(data.get("asset_link") or data.get("assetLink") or "").strip()
    if asset_link:
        return [
            parse_single_video(
                asset_link,
                data.get("headline") or data.get("feature_name") or data.get("featureName") or "",
                data.get("description") or data.get("feature_description") or data.get("featureDescription") or "",
                data.get("existing_video_handling") or data.get("existingVideoHandling"),
            )
        ]
    return parse_video_rows(videos_value or "")


def _error_payload(error: Exception):
    if hasattr(error, "response") and error.response is not None:
        try:
            return error.response.json()
        except Exception:
            return error.response.text
    return str(error)


def _chunked(items: list[str], size: int):
    for idx in range(0, len(items), size):
        yield items[idx : idx + size]


def _query_read(ads, path: str, body: dict) -> dict:
    for attempt in range(4):
        try:
            return ads._client.post(path, body)
        except Exception as error:
            response = getattr(error, "response", None)
            status = getattr(response, "status_code", None)
            if status == 429 and attempt < 3:
                retry_after = response.headers.get("Retry-After", "")
                delay = float(retry_after) if retry_after.isdigit() else 2 ** (attempt + 1)
                time.sleep(min(delay, 30))
                continue
            count = len((body.get("adIdFilter") or body.get("campaignIdFilter") or {}).get("include", []))
            raise RuntimeError(
                f"SPV 查询失败：接口={path}，状态码={status}，批次大小={count}，尝试次数={attempt + 1}；{_error_payload(error)}"
            ) from error


def _list_campaigns(ads, campaign_ids: list[str]) -> dict[str, dict]:
    campaigns = {}
    for chunk in _chunked(campaign_ids, 100):
        result = ads.sp_campaigns.list(campaign_ids=chunk, max_results=max(len(chunk), 1))
        for campaign in result.get("campaigns", []):
            campaigns[str(campaign.get("campaignId"))] = campaign
    return campaigns


def _list_all_campaign_ids(ads) -> list[str]:
    campaign_ids: list[str] = []
    next_token = None
    while True:
        result = ads.sp_campaigns.list(
            state_filter=["ENABLED", "PAUSED"],
            max_results=100,
            next_token=next_token,
        )
        for campaign in result.get("campaigns", []):
            campaign_id = str(campaign.get("campaignId") or "")
            if campaign_id:
                campaign_ids.append(campaign_id)
        next_token = result.get("nextToken")
        if not next_token:
            break
    return list(dict.fromkeys(campaign_ids))


def _query_ads_by_ids(ads, ad_ids: list[str]) -> dict[str, dict]:
    result = {}
    for chunk in _chunked(ad_ids, 100):
        body = {
            "adProductFilter": {"include": ["SPONSORED_PRODUCTS"]},
            "adIdFilter": {"include": chunk},
            "maxResults": 1000,
        }
        response = ads._client.post("/adsApi/v1/query/ads", body)
        for ad in response.get("ads", []):
            result[str(ad.get("adId"))] = ad
    return result


def _query_ads_by_campaigns(ads, campaign_ids: list[str]) -> dict[str, dict]:
    result = {}
    for chunk in _chunked(campaign_ids, 20):
        body = {
            "adProductFilter": {"include": ["SPONSORED_PRODUCTS"]},
            "campaignIdFilter": {"include": chunk},
            "maxResults": 1000,
        }
        while True:
            response = _query_read(ads, "/adsApi/v1/query/ads", body)
            for ad in response.get("ads", []):
                result[str(ad.get("adId"))] = ad
            next_token = response.get("nextToken")
            if not next_token:
                break
            body["nextToken"] = next_token
    return result


def _query_video_extensions(ads, ad_ids: list[str] | None = None) -> list[dict]:
    if ad_ids == []:
        return []
    extensions = []
    chunks = list(_chunked(ad_ids, 20)) if ad_ids else [None]
    for chunk in chunks:
        body: dict[str, Any] = {
            "adProductFilter": {"include": ["SPONSORED_PRODUCTS"]},
            "adExtensionTypeFilter": {"include": ["VIDEO"]},
            "maxResults": 1000,
        }
        if chunk:
            body["adIdFilter"] = {"include": chunk}
        next_token = None
        while True:
            if next_token:
                body["nextToken"] = next_token
            response = _query_read(ads, "/adsApi/v1/query/adExtensions", body)
            extensions.extend(response.get("adExtensions", []))
            next_token = response.get("nextToken")
            if not next_token:
                break
    return extensions


def _campaign_ids_from_names_or_ids(ads, campaign_values: list[str]) -> list[str]:
    campaign_ids = [item for item in campaign_values if item.isdigit()]
    names = [item for item in campaign_values if not item.isdigit()]
    if not names:
        return campaign_ids

    from .campaign_lookup import lookup_campaign_ids

    lookup = lookup_campaign_ids(ads, names)
    for row in lookup.get("rows", []):
        if row.get("status") in {"MATCHED", "MULTIPLE"}:
            for match in row.get("matches", []):
                if match.get("campaignId"):
                    campaign_ids.append(str(match["campaignId"]))
    return list(dict.fromkeys(campaign_ids))


def _list_ad_groups_for_campaigns(ads, campaign_ids: list[str]) -> list[dict]:
    ad_groups = []
    for chunk in _chunked(campaign_ids, 100):
        result = ads.sp_ad_groups.list(campaign_ids=chunk, max_results=1000)
        ad_groups.extend(result.get("adGroups", []))
    return ad_groups


def _product_ad_row_from_ads_api(ad: dict) -> dict:
    settings = (((ad.get("creative") or {}).get("productCreative") or {}).get("productCreativeSettings")) or {}
    advertised = settings.get("advertisedProduct") or {}
    return {
        "campaignId": str(ad.get("campaignId") or ""),
        "adGroupId": str(ad.get("adGroupId") or ""),
        "adId": str(ad.get("adId") or ""),
        "asin": advertised.get("resolvedProductId"),
        "sku": advertised.get("productId"),
        "state": ad.get("state"),
    }


def _list_product_ads_from_ads_api(ads, campaign_ids: list[str], ad_group_ids: list[str]) -> tuple[list[dict], dict[str, dict]]:
    ad_group_set = set(ad_group_ids)
    current_ads = _query_ads_by_campaigns(ads, campaign_ids)
    product_ads = []
    filtered_ads = {}
    for ad_id, ad in current_ads.items():
        if str(ad.get("adGroupId")) not in ad_group_set:
            continue
        if ad.get("adType") and ad.get("adType") != "PRODUCT_AD":
            continue
        row = _product_ad_row_from_ads_api(ad)
        if not row.get("asin"):
            continue
        product_ads.append(row)
        filtered_ads[ad_id] = ad
    return product_ads, filtered_ads


def _current_videos(ad: dict) -> list[dict]:
    settings = (((ad.get("creative") or {}).get("productCreative") or {}).get("productCreativeSettings")) or {}
    return list((settings.get("spotlightVideos") or {}).get("videos") or [])


def _video_key(video: dict) -> tuple[str, str]:
    return (str(video.get("assetId") or ""), str(video.get("assetVersion") or ""))


def _video_payload(video: dict) -> dict:
    return {
        "assetId": video.get("assetId"),
        "assetVersion": video.get("assetVersion"),
        "headline": video.get("headline"),
        "description": video.get("description"),
    }


def normalize_existing_video_handling(value: Any) -> str:
    handling = str(value or EXISTING_VIDEO_HANDLING_SKIP).strip() or EXISTING_VIDEO_HANDLING_SKIP
    if handling not in EXISTING_VIDEO_HANDLING_VALUES:
        raise ValueError("已有相同素材处理方式必须为 skip 或 update_text")
    return handling


def _merge_videos(
    existing: list[dict],
    additions: list[dict],
    existing_video_handling: str = EXISTING_VIDEO_HANDLING_SKIP,
) -> tuple[list[dict], dict]:
    existing_video_handling = normalize_existing_video_handling(existing_video_handling)
    merged = [_video_payload(video) for video in existing]
    key_positions = {_video_key(video): index for index, video in enumerate(merged)}
    updated_text_count = 0
    skipped_duplicate_count = 0
    new_count = 0
    for video in additions:
        video_handling = normalize_existing_video_handling(
            video.get("existingVideoHandling") or video.get("existing_video_handling") or existing_video_handling
        )
        video_payload = _video_payload(video)
        key = _video_key(video)
        if key in key_positions:
            if video_handling == EXISTING_VIDEO_HANDLING_UPDATE_TEXT:
                merged[key_positions[key]] = {**merged[key_positions[key]], **video_payload}
                updated_text_count += 1
            else:
                skipped_duplicate_count += 1
            continue
        if len(merged) >= MAX_SPV_VIDEOS:
            skipped_duplicate_count += 1
            continue
        merged.append(video_payload)
        key_positions[key] = len(merged) - 1
        new_count += 1
    return merged[:MAX_SPV_VIDEOS], {
        "newVideoCount": new_count,
        "updatedTextCount": updated_text_count,
        "skippedDuplicateCount": skipped_duplicate_count,
    }


def _group_spv_rows(ads_by_id: dict[str, dict], extensions: list[dict], campaigns: dict[str, dict]) -> list[dict]:
    by_ad = defaultdict(list)
    for extension in extensions:
        by_ad[str(extension.get("adId"))].append(extension)

    grouped = {}
    for ad_id, ad in ads_by_id.items():
        campaign_id = str(ad.get("campaignId"))
        campaign = campaigns.get(campaign_id) or {}
        row = grouped.setdefault(
            campaign_id,
            {
                "campaignId": campaign_id,
                "campaignName": campaign.get("name"),
                "campaignState": campaign.get("state"),
                "spvAdCount": 0,
                "deliveryStatuses": set(),
            },
        )
        row["spvAdCount"] += 1
        for extension in by_ad.get(ad_id, []):
            status = (extension.get("status") or {}).get("deliveryStatus")
            if status:
                row["deliveryStatuses"].add(status)

    rows = []
    for row in grouped.values():
        rows.append({
            **row,
            "deliveryStatuses": sorted(row["deliveryStatuses"]),
        })
    return sorted(rows, key=lambda item: (item.get("campaignName") or "", item["campaignId"]))


def lookup_spv_campaigns(ads, campaign_values: list[str] | None = None) -> list[dict]:
    campaign_ids = _campaign_ids_from_names_or_ids(ads, campaign_values or []) if campaign_values else []
    if campaign_values and not campaign_ids:
        return []

    if not campaign_values:
        campaign_ids = _list_all_campaign_ids(ads)

    candidate_ads = _query_ads_by_campaigns(ads, campaign_ids)
    if not candidate_ads:
        return []
    ad_ids = sorted(candidate_ads)
    extensions = _query_video_extensions(ads, ad_ids)

    ad_ids = sorted({str(ext.get("adId")) for ext in extensions if ext.get("adId")})
    if not ad_ids:
        return []

    ads_by_id = {ad_id: candidate_ads[ad_id] for ad_id in ad_ids if ad_id in candidate_ads}
    campaign_ids = sorted({str(ad.get("campaignId")) for ad in ads_by_id.values() if ad.get("campaignId")})
    campaigns = _list_campaigns(ads, campaign_ids)
    return _group_spv_rows(ads_by_id, extensions, campaigns)


def _spv_candidate_ad_ids(candidate_ads: dict[str, dict]) -> list[str]:
    has_creative_field = any("creative" in ad for ad in candidate_ads.values())
    if has_creative_field:
        return sorted(ad_id for ad_id, ad in candidate_ads.items() if _current_videos(ad))
    return sorted(candidate_ads)


def lookup_spv_campaigns_page(
    ads,
    campaign_values: list[str] | None = None,
    *,
    batch_size: int = 20,
    next_token: str | None = None,
    campaign_ids: list[str] | None = None,
    offset: int = 0,
    state_filter: list[str] | None = None,
) -> dict:
    """Fetch a single batch of SPV campaign statuses for progressive pagination."""
    size = max(1, min(int(batch_size or 20), 100))
    start = max(0, int(offset or 0))
    effective_states = [s for s in (state_filter or ["ENABLED", "PAUSED"]) if s in {"ENABLED", "PAUSED"}] or ["ENABLED", "PAUSED"]

    if not campaign_values and campaign_ids is None:
        result = ads.sp_campaigns.list(
            state_filter=effective_states,
            max_results=size,
            next_token=next_token or None,
        )
        campaigns_by_id = {
            str(c.get("campaignId")): c
            for c in result.get("campaigns", [])
            if c.get("campaignId")
        }
        batch_ids = list(campaigns_by_id.keys())
        out_next_token = result.get("nextToken") or None
        if out_next_token == next_token:
            out_next_token = None
        if not batch_ids:
            return {
                "rows": [],
                "nextToken": out_next_token,
                "hasMore": bool(out_next_token),
                "scannedCampaigns": 0,
                "totalCampaigns": None,
            }
        candidate_ads = _query_ads_by_campaigns(ads, batch_ids)
        rows: list[dict] = []
        video_ad_ids = _spv_candidate_ad_ids(candidate_ads) if candidate_ads else []
        if video_ad_ids:
            extensions = _query_video_extensions(ads, video_ad_ids)
            matched_ad_ids = sorted({str(ext.get("adId")) for ext in extensions if ext.get("adId")})
            if matched_ad_ids:
                ads_by_id = {ad_id: candidate_ads[ad_id] for ad_id in matched_ad_ids if ad_id in candidate_ads}
                rows = _group_spv_rows(ads_by_id, extensions, campaigns_by_id)
        return {
            "rows": rows,
            "nextToken": out_next_token,
            "hasMore": bool(out_next_token),
            "scannedCampaigns": len(batch_ids),
            "totalCampaigns": None,
        }

    if isinstance(campaign_ids, list):
        all_ids = [str(item).strip() for item in campaign_ids if str(item).strip()]
    else:
        all_ids = _campaign_ids_from_names_or_ids(ads, campaign_values or [])

    if not all_ids:
        return {
            "rows": [],
            "nextOffset": None,
            "campaignIds": None,
            "hasMore": False,
            "scannedCampaigns": 0,
            "totalCampaigns": 0,
        }

    batch_ids = all_ids[start : start + size]
    rows = []
    if batch_ids:
        candidate_ads = _query_ads_by_campaigns(ads, batch_ids)
        video_ad_ids = _spv_candidate_ad_ids(candidate_ads) if candidate_ads else []
        if video_ad_ids:
            extensions = _query_video_extensions(ads, video_ad_ids)
            matched_ad_ids = sorted({str(ext.get("adId")) for ext in extensions if ext.get("adId")})
            if matched_ad_ids:
                ads_by_id = {ad_id: candidate_ads[ad_id] for ad_id in matched_ad_ids if ad_id in candidate_ads}
                matched_cids = sorted({str(ad.get("campaignId")) for ad in ads_by_id.values() if ad.get("campaignId")})
                campaigns = _list_campaigns(ads, matched_cids)
                rows = _group_spv_rows(ads_by_id, extensions, campaigns)

    next_offset = start + len(batch_ids)
    has_more = next_offset < len(all_ids)
    return {
        "rows": rows,
        "nextOffset": next_offset if has_more else None,
        "campaignIds": all_ids if has_more else None,
        "hasMore": has_more,
        "scannedCampaigns": len(batch_ids),
        "totalCampaigns": len(all_ids),
    }


def preview_spv_batch_add(
    ads,
    campaign_values: list[str],
    asins: list[str],
    videos: list[dict],
    existing_video_handling: str = EXISTING_VIDEO_HANDLING_SKIP,
) -> dict:
    existing_video_handling = normalize_existing_video_handling(existing_video_handling)
    campaign_ids = _campaign_ids_from_names_or_ids(ads, campaign_values)
    if not campaign_ids:
        raise ValueError("请至少填写一个有效的广告活动")
    if not asins:
        raise ValueError("请至少填写一个 ASIN")
    if not videos:
        raise ValueError("请至少添加一个视频")

    asin_set = {asin.upper() for asin in asins}
    ad_groups = _list_ad_groups_for_campaigns(ads, campaign_ids)
    ad_group_ids = [str(item.get("adGroupId")) for item in ad_groups if item.get("adGroupId")]
    product_ads, current_ads = _list_product_ads_from_ads_api(ads, campaign_ids, ad_group_ids)
    matched = [ad for ad in product_ads if str(ad.get("asin") or "").upper() in asin_set]
    missing_ad_ids = [str(ad.get("adId")) for ad in matched if ad.get("adId") and str(ad.get("adId")) not in current_ads]
    current_ads.update(_query_ads_by_ids(ads, missing_ad_ids))

    rows = []
    for product_ad in matched:
        ad_id = str(product_ad.get("adId"))
        current = current_ads.get(ad_id, {})
        existing = _current_videos(current)
        merged, merge_stats = _merge_videos(existing, videos, existing_video_handling)
        rows.append({
            "campaignId": str(product_ad.get("campaignId")),
            "adGroupId": str(product_ad.get("adGroupId")),
            "adId": ad_id,
            "asin": product_ad.get("asin"),
            "sku": product_ad.get("sku"),
            "state": product_ad.get("state"),
            "existingVideoCount": len(existing),
            "newVideoCount": merge_stats["newVideoCount"],
            "updatedTextCount": merge_stats["updatedTextCount"],
            "finalVideoCount": len(merged),
            "skippedDuplicateCount": merge_stats["skippedDuplicateCount"],
        })

    return {
        "campaignIds": campaign_ids,
        "asinCount": len(asin_set),
        "videoCount": len(videos),
        "existingVideoHandling": existing_video_handling,
        "adGroupCount": len(ad_group_ids),
        "matchedProductAds": len(matched),
        "rows": rows,
    }


def apply_spv_batch_add(
    ads,
    campaign_values: list[str],
    asins: list[str],
    videos: list[dict],
    existing_video_handling: str = EXISTING_VIDEO_HANDLING_SKIP,
) -> dict:
    existing_video_handling = normalize_existing_video_handling(existing_video_handling)
    preview = preview_spv_batch_add(ads, campaign_values, asins, videos, existing_video_handling)
    if not preview["rows"]:
        return {**preview, "updatedProductAds": 0, "results": []}

    current_ads = _query_ads_by_ids(ads, [row["adId"] for row in preview["rows"]])
    updates = []
    results = []
    for row in preview["rows"]:
        current = current_ads.get(row["adId"])
        if not current:
            results.append({**row, "status": "SKIPPED", "error": "未找到该商品广告"})
            continue
        existing = _current_videos(current)
        merged, _merge_stats = _merge_videos(existing, videos, existing_video_handling)
        updates.append({
            "adId": row["adId"],
            "creative": {
                "productCreative": {
                    "productCreativeSettings": {
                        "spotlightVideos": {
                            "optimizeText": False,
                            "videos": merged,
                        }
                    }
                }
            },
        })
        results.append({**row, "status": "PENDING"})

    try:
        response = ads._client.post(
            "/adsApi/v1/update/ads",
            {"ads": updates},
            content_type="application/json",
        )
    except Exception as error:
        return {
            **preview,
            "updatedProductAds": 0,
            "results": [{**row, "status": "ERROR", "error": _error_payload(error)} for row in preview["rows"]],
        }

    success_ids = {
        str(((item.get("ad") or {}).get("adId")))
        for item in response.get("success", [])
        if (item.get("ad") or {}).get("adId")
    }
    final_results = []
    for result in results:
        if result["adId"] in success_ids:
            final_results.append({**result, "status": "OK"})
        else:
            final_results.append(result)

    return {
        **preview,
        "updatedProductAds": len(success_ids),
        "results": final_results,
        "response": response,
    }
