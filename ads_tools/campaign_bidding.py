"""Batch campaign bidding strategy workflow."""
from __future__ import annotations

from typing import Any


OTHER_BIDDING_STRATEGIES = {"MANUAL", "LEGACY_FOR_SALES", "AUTO_FOR_SALES"}
TARGET_STRATEGIES = {"RULE_BASED", "OTHER"}


def split_ids(value: Any) -> list[str]:
    if isinstance(value, list):
        raw = value
    else:
        raw = str(value or "").replace("\n", ",").replace(" ", ",").split(",")
    return [str(item).strip() for item in raw if str(item).strip()]


def _error_payload(error: Exception):
    if hasattr(error, "response") and error.response is not None:
        try:
            return error.response.json()
        except Exception:
            return error.response.text
    return str(error)


def _rule_roas(rule: dict | None):
    conditions = (rule or {}).get("ruleCondition") or []
    for condition in conditions:
        if condition.get("metricName") == "ROAS":
            return condition.get("threshold")
    return None


def _fetch_campaigns_by_ids(ads, campaign_ids: list[str]) -> dict[str, dict]:
    campaigns = {}
    for idx in range(0, len(campaign_ids), 100):
        chunk = campaign_ids[idx : idx + 100]
        result = ads.sp_campaigns.list(campaign_ids=chunk, max_results=max(len(chunk), 1))
        for campaign in result.get("campaigns", []):
            campaigns[str(campaign.get("campaignId"))] = campaign
    return campaigns


def _fetch_optimization_state(ads, campaign_ids: list[str]):
    state = ads.sp_campaigns.get_optimization_state(campaign_ids)
    by_campaign: dict[str, list[dict]] = {}
    for item in state.get("campaignOptimizationNotifications", []):
        by_campaign.setdefault(str(item.get("campaignId")), []).append(item)
    return by_campaign, state


def campaign_bidding_rows(ads, campaign_ids: list[str], include_eligibility: bool = False):
    campaigns = _fetch_campaigns_by_ids(ads, campaign_ids)
    state_by_campaign, state = _fetch_optimization_state(ads, campaign_ids)
    eligibility_by_campaign = {}

    if include_eligibility:
        eligibility = ads.sp_campaigns.get_optimization_eligibility(campaign_ids)
        for item in eligibility.get("campaignOptimizationRecommendations", []) or []:
            eligibility_by_campaign[str(item.get("campaignId"))] = item
        for item in eligibility.get("campaignOptimizationRecommendationsError", []) or []:
            eligibility_by_campaign[str(item.get("campaignId"))] = item

    rows = []
    for campaign_id in campaign_ids:
        campaign = campaigns.get(campaign_id)
        notifications = state_by_campaign.get(campaign_id, [])
        rule_id = notifications[0].get("campaignOptimizationId") if notifications else None
        rule = None
        if rule_id:
            try:
                rule = ads.sp_campaigns.get_optimization_rule(rule_id).get("campaignOptimizationRule")
            except Exception:
                rule = None

        rows.append({
            "campaignId": campaign_id,
            "found": bool(campaign),
            "name": campaign.get("name") if campaign else None,
            "state": campaign.get("state") if campaign else None,
            "currentStrategy": ((campaign or {}).get("dynamicBidding") or {}).get("strategy"),
            "campaignOptimizationId": rule_id,
            "ruleState": notifications[0].get("ruleState") if notifications else None,
            "ruleName": (rule or {}).get("ruleName"),
            "roas": _rule_roas(rule),
            "eligibility": eligibility_by_campaign.get(campaign_id),
        })
    return rows, state


def get_batch_status(ads, campaign_ids: list[str]):
    if not campaign_ids:
        raise ValueError("请至少填写一个广告活动 ID")
    rows, state = campaign_bidding_rows(ads, campaign_ids, include_eligibility=True)
    return {"rows": rows, "state": state}


def apply_batch_update(
    ads,
    campaign_ids: list[str],
    target_strategy: str,
    other_strategy: str | None,
    roas: str,
    rule_name_prefix: str = "RuleROAS",
):
    if not campaign_ids:
        raise ValueError("请至少填写一个广告活动 ID")
    if target_strategy not in TARGET_STRATEGIES:
        raise ValueError("目标竞价策略必须为 RULE_BASED（规则竞价）或 OTHER（其他策略）")
    if target_strategy == "RULE_BASED" and not roas:
        raise ValueError("选择基于规则的竞价时必须填写目标 ROAS")
    if target_strategy == "OTHER" and other_strategy not in OTHER_BIDDING_STRATEGIES:
        raise ValueError("其他竞价策略必须为 MANUAL、LEGACY_FOR_SALES 或 AUTO_FOR_SALES")

    rows, _ = campaign_bidding_rows(ads, campaign_ids)
    results = []
    for row in rows:
        campaign_id = row["campaignId"]
        if not row["found"]:
            results.append({**row, "status": "SKIPPED", "error": "未找到该广告活动"})
            continue

        actions = []
        try:
            rule_id = row.get("campaignOptimizationId")
            if target_strategy == "RULE_BASED":
                rule = {
                    "campaignIds": [campaign_id],
                    "recurrence": "DAILY",
                    "ruleAction": "ADOPT",
                    "ruleCondition": [{
                        "comparisonOperator": "GREATER_THAN",
                        "metricName": "ROAS",
                        "threshold": roas,
                    }],
                    "ruleName": row.get("ruleName") or f"{rule_name_prefix}{roas}_{campaign_id}",
                    "ruleType": "BID",
                }
                if rule_id:
                    rule["campaignOptimizationId"] = rule_id
                    response = ads.sp_campaigns.update_optimization_rule(rule)
                    actions.append({"action": "update_rule_roas", "response": response})
                else:
                    response = ads.sp_campaigns.create_optimization_rule(rule)
                    actions.append({"action": "create_rule_based_bidding", "response": response})
            else:
                if rule_id:
                    response = ads.sp_campaigns.delete_optimization_rule(rule_id)
                    actions.append({"action": "delete_rule_based_bidding", "response": response})
                campaign_update = {
                    "campaigns": [{
                        "campaignId": campaign_id,
                        "dynamicBidding": {"strategy": other_strategy},
                    }]
                }
                response = ads._client.put(
                    "/sp/campaigns",
                    campaign_update,
                    content_type="application/vnd.spCampaign.v3+json",
                )
                actions.append({"action": "update_other_bidding_strategy", "response": response})

            results.append({**row, "status": "OK", "actions": actions})
        except Exception as error:
            results.append({**row, "status": "ERROR", "error": _error_payload(error), "actions": actions})

    final_rows, final_state = campaign_bidding_rows(ads, campaign_ids)
    return {"results": results, "finalRows": final_rows, "finalState": final_state}
