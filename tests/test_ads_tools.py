import hashlib
import io
from pathlib import Path
from types import SimpleNamespace

import pytest

import portal
from ads_tools import AdsToolsService
from ads_tools.creative_assets import AssetJobs, AssetWorkflow, parse_asins
from ads_tools.gateway.errors import RecentChangesNeedAck


ASSET_ID = "amzn1.assetlibrary.asset1.video1"
ASIN_OLD = "B0BMQLMKG1"
ASIN_NEW = "B0FWJWJBMW"


class FakeCampaignsAPI:
    def __init__(self):
        self.created_rules = []
        self.updated_rules = []
        self.deleted_rules = []

    def list(self, state_filter=None, name_filter=None, campaign_ids=None, max_results=100, next_token=None):
        all_campaigns = [
            {
                "campaignId": "111",
                "name": "SL_1_slip lead_强相关_RS4.0",
                "state": "ENABLED",
                "dynamicBidding": {"strategy": "LEGACY_FOR_SALES"},
                "portfolioId": "9001",
            },
            {
                "campaignId": "222",
                "name": "DL_1_double leash_强相关",
                "state": "PAUSED",
                "dynamicBidding": {"strategy": "MANUAL"},
                "portfolioId": "9002",
            },
        ]
        items = all_campaigns
        if campaign_ids:
            wanted = {str(cid) for cid in campaign_ids}
            items = [c for c in items if c["campaignId"] in wanted]
        if name_filter:
            q = name_filter[0]
            items = [c for c in items if q in c["name"]]
        if state_filter:
            allowed = set(state_filter)
            items = [c for c in items if c["state"] in allowed]
        return {"campaigns": items}

    def get_optimization_state(self, campaign_ids):
        return {
            "campaignOptimizationNotifications": [
                {"campaignId": "222", "campaignOptimizationId": "rule-222", "ruleState": "ENABLED"}
            ]
            if "222" in campaign_ids
            else []
        }

    def get_optimization_eligibility(self, campaign_ids):
        return {
            "campaignOptimizationRecommendations": [{"campaignId": cid, "eligible": True} for cid in campaign_ids],
            "campaignOptimizationRecommendationsError": [],
        }

    def get_optimization_rule(self, rule_id):
        if rule_id == "rule-222":
            return {
                "campaignOptimizationRule": {
                    "campaignOptimizationId": "rule-222",
                    "ruleName": "RuleROAS4_222",
                    "ruleCondition": [{"metricName": "ROAS", "threshold": "4"}],
                }
            }
        return {}

    def create_optimization_rule(self, rule):
        self.created_rules.append(rule)
        return {"campaignOptimizationId": "rule-new-1"}

    def update_optimization_rule(self, rule):
        self.updated_rules.append(rule)
        return {"campaignOptimizationId": rule.get("campaignOptimizationId")}

    def delete_optimization_rule(self, rule_id):
        self.deleted_rules.append(rule_id)
        return {"deleted": rule_id}


class FakeAdGroupsAPI:
    def list(self, campaign_ids=None, max_results=100, **kwargs):
        return {
            "adGroups": [
                {"campaignId": "111", "adGroupId": "ag-1", "name": "Exact", "state": "ENABLED"},
            ]
        }


class FakeClient:
    def __init__(self, *, raise_recent_changes=False):
        self.last_request_body = None
        self.put_calls = []
        self.post_calls = []
        self.raise_recent_changes = raise_recent_changes
        self.asset_row = {
            "assetId": ASSET_ID,
            "name": "SL_Video1.mp4",
            "version": "version_v1",
            "assetType": "VIDEO",
            "tags": ["SL"],
            "status": "ACTIVE",
            "associatedContexts": {"ASIN": [{"id": ASIN_OLD}]},
            "fileMetadata": {"sizeInBytes": 1024},
        }
        self.asset_bytes = b"fake-video-payload"

    def put(self, path, body, content_type=None):
        self.last_request_body = body
        if self.raise_recent_changes:
            raise RecentChangesNeedAck([
                {
                    "entity_key": "SP:campaign:111",
                    "source": "gateway",
                    "caller_id": "SL/codex/other",
                    "purpose": "test",
                    "at": "2026-12-17T00:00:00",
                    "batch_id": 9,
                    "before_json": {"dynamicBidding": {"strategy": "MANUAL"}},
                    "after_json": {"dynamicBidding": {"strategy": "LEGACY_FOR_SALES"}},
                }
            ])
        self.put_calls.append((path, body))
        return {"campaigns": {"success": [{"campaignId": "222"}], "error": []}}

    def post(self, path, body, content_type=None):
        self.last_request_body = body
        self.post_calls.append((path, body))
        if path == "/adsApi/v1/query/ads":
            return {
                "ads": [
                    {
                        "adId": "ad-1",
                        "campaignId": "111",
                        "adGroupId": "ag-1",
                        "adType": "PRODUCT_AD",
                        "state": "ENABLED",
                        "creative": {
                            "productCreative": {
                                "productCreativeSettings": {
                                    "advertisedProduct": {
                                        "productId": "SKU-1",
                                        "resolvedProductId": ASIN_OLD,
                                    },
                                    "spotlightVideos": {
                                        "optimizeText": False,
                                        "videos": [
                                            {
                                                "assetId": "amzn1.assetlibrary.asset1.existing",
                                                "assetVersion": "version_v1",
                                                "headline": "Old Head",
                                                "description": "Old Desc",
                                            }
                                        ],
                                    },
                                }
                            }
                        },
                    }
                ]
            }
        if path == "/adsApi/v1/query/adExtensions":
            return {
                "adExtensions": [
                    {
                        "adId": "ad-1",
                        "adExtensionType": "VIDEO",
                        "status": {"deliveryStatus": "DELIVERING"},
                    }
                ]
            }
        if path == "/adsApi/v1/update/ads":
            return {"success": [{"ad": ad} for ad in body.get("ads", [])], "error": []}
        return {}

    def request(self, method, path, body=None, *, accept=None, params=None, timeout=None):
        self.last_request_body = body or params
        if path == "/brands":
            return [{"brandId": "brand1", "brandEntityId": "ENTITY1", "brandRegistryName": "HOWGO"}]
        if path == "/assets/search":
            return {"assetList": [self.asset_row], "totalRecords": 1}
        if path == "/assets":
            return {
                "assetGlobal": {"assetId": ASSET_ID, "assetType": "VIDEO", "accountIds": ["BRAND:brand1"]},
                "assetVersionList": [
                    {
                        "name": self.asset_row["name"],
                        "assetIdentifier": {"assetId": ASSET_ID, "version": "version_v1"},
                        "assetSubTypes": ["BACKGROUND_VIDEO"],
                        "assetStatus": "ACTIVE",
                        "creationTime": 100,
                        "fileMetadata": {
                            "contentHash": hashlib.md5(self.asset_bytes).hexdigest(),
                            "sizeInBytes": len(self.asset_bytes),
                        },
                        "assetFiles": {"defaultUrl": "https://m.media-amazon.com/original.mp4"},
                    }
                ],
            }
        return {}


class FakeAccountsAPI:
    def __init__(self):
        self.calls = 0

    def list_profiles(self):
        self.calls += 1
        return [
            {"profileId": 411773750468707, "countryCode": "US"},
            {"profileId": 1933207301971003, "countryCode": "UK"},
        ]


def make_fake_ads(raise_recent_changes=False):
    client = FakeClient(raise_recent_changes=raise_recent_changes)
    accounts = FakeAccountsAPI()
    campaigns = FakeCampaignsAPI()
    ad_groups = FakeAdGroupsAPI()
    return SimpleNamespace(
        _client=client,
        accounts=accounts,
        sp_campaigns=campaigns,
        sp_ad_groups=ad_groups,
    )


def test_console_html_and_static_assets_include_ads_tools(authenticated_client):
    res = authenticated_client.get("/console/")
    assert res.status_code == 200
    html = res.text
    assert 'data-branch="ads_tools"' in html
    assert 'data-view="ads_tools"' in html
    assert 'id="submenu-ads-tools"' in html
    assert "广告工具" in html
    for subtab, label in [
        ("campaign_lookup", "广告活动 ID 查询"),
        ("campaign_bidding", "广告活动竞价策略"),
        ("spv_status", "SPV 状态查询"),
        ("spv_batch_add", "SPV 批量添加"),
        ("creative_assets", "创意素材管理"),
    ]:
        assert f'data-subtab="{subtab}"' in html
        assert label in html
    assert "static/ads_tools.css?v=" in html
    assert "static/ads_tools.js?v=" in html

    css_res = authenticated_client.get("/console/static/ads_tools.css")
    assert css_res.status_code == 200
    assert ".ads-tools-shell" in css_res.text

    js_res = authenticated_client.get("/console/static/ads_tools.js")
    assert js_res.status_code == 200
    assert "window.AdsToolsView" in js_res.text
    assert "onMarketplaceChange" in js_res.text
    assert "RECENT_CHANGES_NEED_ACK" in js_res.text


def test_ads_tools_routes_require_full_access(client, monkeypatch):
    monkeypatch.setattr(portal, "LIMITED_PASSWORD", "test-limited")

    assert client.get("/api/ads-tools/profiles").status_code == 401
    assert client.post("/api/ads-tools/campaign-lookup", json={}).status_code == 401
    assert client.post("/api/ads-tools/spv/metrics", json={}).status_code == 401
    assert client.post("/api/ads-tools/creative-assets/search", json={}).status_code == 401

    assert client.post(
        "/api/auth/login",
        json={"username": "howgo05", "password": "test-limited"},
    ).status_code == 200
    assert client.get("/api/ads-tools/profiles").status_code == 403
    assert client.post("/api/ads-tools/campaign-lookup", json={}).status_code == 403
    assert client.post("/api/ads-tools/bidding-strategy/status", json={}).status_code == 403
    assert client.post("/api/ads-tools/spv/status", json={}).status_code == 403
    assert client.post("/api/ads-tools/creative-assets/search", json={}).status_code == 403


def test_profiles_cache_and_refresh(authenticated_client, monkeypatch, tmp_path):
    fake_ads = make_fake_ads()
    svc = AdsToolsService(
        profiles_cache_path=tmp_path / "profiles.json",
        creative_assets_dir=tmp_path / "ca",
        ads_factory=lambda *a, **kw: fake_ads,
    )
    monkeypatch.setattr(portal.app.state, "ads_tools_service", svc)

    res1 = authenticated_client.get("/api/ads-tools/profiles")
    assert res1.status_code == 200
    assert len(res1.json()["data"]) == 2
    first_calls = fake_ads.accounts.calls

    # Second call uses cache
    res2 = authenticated_client.get("/api/ads-tools/profiles")
    assert res2.status_code == 200
    assert fake_ads.accounts.calls == first_calls

    # Refresh forces upstream lookup
    res3 = authenticated_client.get("/api/ads-tools/profiles?refresh=1")
    assert res3.status_code == 200
    assert fake_ads.accounts.calls > first_calls


def test_campaign_lookup_exact_and_prefix(authenticated_client, monkeypatch, tmp_path):
    fake_ads = make_fake_ads()
    svc = AdsToolsService(
        profiles_cache_path=tmp_path / "profiles.json",
        creative_assets_dir=tmp_path / "ca",
        ads_factory=lambda *a, **kw: fake_ads,
    )
    monkeypatch.setattr(portal.app.state, "ads_tools_service", svc)

    res = authenticated_client.post(
        "/api/ads-tools/campaign-lookup",
        headers={"X-Country-Code": "US", "X-Profile-Id": "411773750468707"},
        json={
            "campaign_names": "SL_1_slip lead_强相关_RS4.0\nDL_1_double leash_强相关_extra\nMISSING_CAMP"
        },
    )
    assert res.status_code == 200
    rows = res.json()["data"]["rows"]
    assert rows[0]["matchType"] == "EXACT"
    assert rows[0]["status"] == "MATCHED"
    assert rows[0]["matches"][0]["campaignId"] == "111"
    assert rows[1]["matchType"] == "NORMALIZED_PREFIX"
    assert rows[1]["status"] == "MATCHED"
    assert rows[1]["matches"][0]["campaignId"] == "222"
    assert rows[2]["matchType"] == "NOT_FOUND"
    assert rows[2]["status"] == "NOT_FOUND"


def test_bidding_strategy_status_confirmation_and_update(authenticated_client, monkeypatch, tmp_path):
    fake_ads = make_fake_ads()
    svc = AdsToolsService(
        profiles_cache_path=tmp_path / "profiles.json",
        creative_assets_dir=tmp_path / "ca",
        ads_factory=lambda *a, **kw: fake_ads,
    )
    monkeypatch.setattr(portal.app.state, "ads_tools_service", svc)

    # Preview status
    status_res = authenticated_client.post(
        "/api/ads-tools/bidding-strategy/status",
        headers={"X-Country-Code": "US", "X-Profile-Id": "411773750468707"},
        json={"campaign_ids": "111, 222"},
    )
    assert status_res.status_code == 200
    rows = status_res.json()["data"]["rows"]
    assert rows[0]["currentStrategy"] == "LEGACY_FOR_SALES"
    assert rows[1]["roas"] == "4"

    # Missing confirmation is blocked
    blocked = authenticated_client.post(
        "/api/ads-tools/bidding-strategy/batch-update",
        json={"campaign_ids": "111", "target_strategy": "RULE_BASED", "roas": "4"},
    )
    assert blocked.status_code == 400
    assert blocked.json()["required_confirm_text"] == "确认"

    # Confirmed RULE_BASED update (accepts Chinese 确认)
    ok_rule = authenticated_client.post(
        "/api/ads-tools/bidding-strategy/batch-update",
        headers={"X-Country-Code": "US", "X-Profile-Id": "411773750468707"},
        json={
            "campaign_ids": "111",
            "target_strategy": "RULE_BASED",
            "roas": "4.5",
            "rule_name_prefix": "RuleROAS",
            "confirm_text": "确认",
        },
    )
    assert ok_rule.status_code == 200
    assert len(fake_ads.sp_campaigns.created_rules) == 1

    # Confirmed OTHER update deletes rule and calls PUT /sp/campaigns
    ok_other = authenticated_client.post(
        "/api/ads-tools/bidding-strategy/batch-update",
        headers={"X-Country-Code": "US", "X-Profile-Id": "411773750468707"},
        json={
            "campaign_ids": "222",
            "target_strategy": "OTHER",
            "other_strategy": "MANUAL",
            "confirm_text": "Confirm",
        },
    )
    assert ok_other.status_code == 200
    assert fake_ads.sp_campaigns.deleted_rules == ["rule-222"]
    assert len(fake_ads.sp_campaigns.deleted_rules) == 1
    assert fake_ads._client.put_calls[0][0] == "/sp/campaigns"

    recent = portal.app.state.audit_log.recent(10)
    assert any(item["action"] == "bidding_strategy_batch_update" for item in recent)


def test_bidding_strategy_recent_changes_returns_409(authenticated_client, monkeypatch, tmp_path):
    fake_ads = make_fake_ads(raise_recent_changes=True)
    svc = AdsToolsService(
        profiles_cache_path=tmp_path / "profiles.json",
        creative_assets_dir=tmp_path / "ca",
        ads_factory=lambda *a, **kw: fake_ads,
    )
    monkeypatch.setattr(portal.app.state, "ads_tools_service", svc)

    res = authenticated_client.post(
        "/api/ads-tools/bidding-strategy/batch-update",
        headers={"X-Country-Code": "US", "X-Profile-Id": "411773750468707"},
        json={
            "campaign_ids": "222",
            "target_strategy": "OTHER",
            "other_strategy": "MANUAL",
            "confirm_text": "确认",
        },
    )
    assert res.status_code == 200
    # Because FakeCampaignsAPI returns campaign 222 error row inside apply_batch_update's try/except,
    # also test direct RecentChangesNeedAck propagation through _call:
    monkeypatch.setattr(
        "ads_tools.routes.apply_batch_update",
        lambda **kw: (_ for _ in ()).throw(RecentChangesNeedAck([{"entity_key": "SP:campaign:222"}])),
    )
    res409 = authenticated_client.post(
        "/api/ads-tools/bidding-strategy/batch-update",
        headers={"X-Country-Code": "US", "X-Profile-Id": "411773750468707"},
        json={
            "campaign_ids": "222",
            "target_strategy": "OTHER",
            "other_strategy": "MANUAL",
            "confirm_text": "确认",
        },
    )
    assert res409.status_code == 409
    assert res409.json()["error_code"] == "RECENT_CHANGES_NEED_ACK"


def test_spv_status_preview_and_batch_update(authenticated_client, monkeypatch, tmp_path):
    fake_ads = make_fake_ads()
    svc = AdsToolsService(
        profiles_cache_path=tmp_path / "profiles.json",
        creative_assets_dir=tmp_path / "ca",
        ads_factory=lambda *a, **kw: fake_ads,
    )
    monkeypatch.setattr(portal.app.state, "ads_tools_service", svc)

    status_res = authenticated_client.post(
        "/api/ads-tools/spv/status",
        headers={"X-Country-Code": "US", "X-Profile-Id": "411773750468707"},
        json={"campaigns": ""},
    )
    assert status_res.status_code == 200
    assert status_res.json()["data"]["rows"][0]["campaignId"] == "111"
    assert status_res.json()["data"]["rows"][0]["spvAdCount"] == 1

    video_payload = [
        {
            "asset_link": "https://advertising.amazon.com/creative-assets/preview/amzn1.assetlibrary.asset1.newvid/version_v2",
            "headline": "Better Control",
            "description": "Two handles for flexible control",
            "existing_video_handling": "skip",
        }
    ]
    prev_res = authenticated_client.post(
        "/api/ads-tools/spv/preview",
        headers={"X-Country-Code": "US", "X-Profile-Id": "411773750468707"},
        json={"campaigns": "111", "asins": ASIN_OLD, "videos": video_payload},
    )
    assert prev_res.status_code == 200
    assert prev_res.json()["data"]["matchedProductAds"] == 1
    assert prev_res.json()["data"]["rows"][0]["finalVideoCount"] == 2

    blocked = authenticated_client.post(
        "/api/ads-tools/spv/batch-update",
        json={"campaigns": "111", "asins": ASIN_OLD, "videos": video_payload},
    )
    assert blocked.status_code == 400

    upd_res = authenticated_client.post(
        "/api/ads-tools/spv/batch-update",
        headers={"X-Country-Code": "US", "X-Profile-Id": "411773750468707"},
        json={"campaigns": "111", "asins": ASIN_OLD, "videos": video_payload, "confirm_text": "确认"},
    )
    assert upd_res.status_code == 200
    assert upd_res.json()["data"]["updatedProductAds"] == 1


def test_creative_assets_endpoints_and_jobs(authenticated_client, monkeypatch, tmp_path):
    fake_ads = make_fake_ads()
    svc = AdsToolsService(
        profiles_cache_path=tmp_path / "profiles.json",
        creative_assets_dir=tmp_path / "ca",
        ads_factory=lambda *a, **kw: fake_ads,
    )
    # Run job synchronously in test for deterministic verification
    svc.jobs = AssetJobs(tmp_path / "ca", launch=lambda work: work())
    monkeypatch.setattr(portal.app.state, "ads_tools_service", svc)

    # Missing scope rejected
    assert authenticated_client.post("/api/ads-tools/creative-assets/search", json={}).status_code == 400

    headers = {"X-Country-Code": "US", "X-Profile-Id": "411773750468707"}

    brands_res = authenticated_client.get("/api/ads-tools/creative-assets/brands", headers=headers)
    assert brands_res.status_code == 200
    assert brands_res.json()["data"][0]["brandEntityId"] == "ENTITY1"

    search_res = authenticated_client.post(
        "/api/ads-tools/creative-assets/search",
        headers=headers,
        json={"text": "SL_Video1", "tag": "SL", "asset_type": "VIDEO"},
    )
    assert search_res.status_code == 200
    assert search_res.json()["data"]["total"] == 1

    preview_res = authenticated_client.post(
        "/api/ads-tools/creative-assets/preview",
        headers=headers,
        json={"asset_ids": [ASSET_ID], "asins": ASIN_NEW, "tags": "SPV"},
    )
    assert preview_res.status_code == 200
    assert preview_res.json()["data"]["rows"][0]["addASINs"] == [ASIN_NEW]

    # File staging
    file_res = authenticated_client.post(
        "/api/ads-tools/creative-assets/files",
        headers=headers,
        files={"file": ("clip.mp4", io.BytesIO(b"abc123"), "video/mp4")},
    )
    assert file_res.status_code == 200
    assert file_res.json()["data"]["name"] == "clip.mp4"

    # Confirmation required for update/create
    assert authenticated_client.post("/api/ads-tools/creative-assets/update", headers=headers, json={}).status_code == 400

    # No-op update (already associated ASIN & tag) completes synchronously via fake launch
    nonce = "a" * 32
    submit_res = authenticated_client.post(
        "/api/ads-tools/creative-assets/update",
        headers=headers,
        json={
            "asset_ids": [ASSET_ID],
            "asins": ASIN_OLD,
            "tags": "SL",
            "request_id": nonce,
            "confirm_text": "确认",
        },
    )
    assert submit_res.status_code == 202
    assert submit_res.json()["data"]["status"] == "COMPLETED"

    job_res = authenticated_client.get(f"/api/ads-tools/creative-assets/jobs/{nonce}", headers=headers)
    assert job_res.status_code == 200
    assert job_res.json()["data"]["results"][0]["status"] == "SKIPPED"


def test_parse_asins_validation():
    assert parse_asins(f"| {ASIN_OLD.lower()} |\n{ASIN_NEW}, {ASIN_OLD}") == [ASIN_OLD, ASIN_NEW]
    with pytest.raises(ValueError, match="ASIN"):
        parse_asins("bad-asin")


def test_spv_status_paginated_full_account_and_targeted(authenticated_client, monkeypatch, tmp_path):
    class PagedCampaignsAPI(FakeCampaignsAPI):
        def list(self, state_filter=None, name_filter=None, campaign_ids=None, max_results=100, next_token=None):
            if campaign_ids:
                return super().list(state_filter=state_filter, name_filter=name_filter, campaign_ids=campaign_ids, max_results=max_results)
            if next_token == "p2":
                return {
                    "campaigns": [
                        {"campaignId": "222", "name": "DL_1_double leash_强相关", "state": "PAUSED"},
                    ],
                }
            return {
                "campaigns": [
                    {"campaignId": "111", "name": "SL_1_slip lead_强相关_RS4.0", "state": "ENABLED"},
                ],
                "nextToken": "p2",
            }

    class PagedClient(FakeClient):
        def post(self, path, body, content_type=None):
            if path == "/adsApi/v1/query/ads":
                cids = set((body.get("campaignIdFilter") or {}).get("include") or [])
                ads = []
                if "111" in cids:
                    ads.append({"adId": "ad-1", "campaignId": "111", "adGroupId": "ag-1", "adType": "PRODUCT_AD", "state": "ENABLED"})
                if "222" in cids:
                    ads.append({"adId": "ad-2", "campaignId": "222", "adGroupId": "ag-2", "adType": "PRODUCT_AD", "state": "ENABLED"})
                return {"ads": ads}
            if path == "/adsApi/v1/query/adExtensions":
                aids = set((body.get("adIdFilter") or {}).get("include") or [])
                exts = []
                if "ad-1" in aids:
                    exts.append({"adId": "ad-1", "adExtensionType": "VIDEO", "status": {"deliveryStatus": "DELIVERING"}})
                if "ad-2" in aids:
                    exts.append({"adId": "ad-2", "adExtensionType": "VIDEO", "status": {"deliveryStatus": "NOT_DELIVERING"}})
                return {"adExtensions": exts}
            return super().post(path, body, content_type=content_type)

    fake_ads = SimpleNamespace(
        _client=PagedClient(),
        accounts=FakeAccountsAPI(),
        sp_campaigns=PagedCampaignsAPI(),
        sp_ad_groups=FakeAdGroupsAPI(),
    )
    svc = AdsToolsService(
        profiles_cache_path=tmp_path / "profiles.json",
        creative_assets_dir=tmp_path / "ca",
        ads_factory=lambda *a, **kw: fake_ads,
    )
    monkeypatch.setattr(portal.app.state, "ads_tools_service", svc)
    headers = {"X-Country-Code": "US", "X-Profile-Id": "411773750468707"}

    # Full-account scan page 1
    p1 = authenticated_client.post(
        "/api/ads-tools/spv/status",
        headers=headers,
        json={"campaigns": "", "paginated": True, "batch_size": 1},
    ).json()["data"]
    assert p1["hasMore"] is True
    assert p1["nextToken"] == "p2"
    assert p1["scannedCampaigns"] == 1
    assert [r["campaignId"] for r in p1["rows"]] == ["111"]

    # Full-account scan page 2
    p2 = authenticated_client.post(
        "/api/ads-tools/spv/status",
        headers=headers,
        json={"campaigns": "", "paginated": True, "batch_size": 1, "next_token": "p2"},
    ).json()["data"]
    assert p2["hasMore"] is False
    assert p2["nextToken"] is None
    assert p2["scannedCampaigns"] == 1
    assert [r["campaignId"] for r in p2["rows"]] == ["222"]

    # Targeted campaign scan with offset + batch_size=1
    t1 = authenticated_client.post(
        "/api/ads-tools/spv/status",
        headers=headers,
        json={"campaigns": "111\n222", "paginated": True, "batch_size": 1, "offset": 0},
    ).json()["data"]
    assert t1["hasMore"] is True
    assert t1["nextOffset"] == 1
    assert t1["totalCampaigns"] == 2
    assert t1["campaignIds"] == ["111", "222"]
    assert [r["campaignId"] for r in t1["rows"]] == ["111"]

    t2 = authenticated_client.post(
        "/api/ads-tools/spv/status",
        headers=headers,
        json={"campaigns": "111\n222", "paginated": True, "batch_size": 1, "offset": 1, "campaign_ids": t1["campaignIds"]},
    ).json()["data"]
    assert t2["hasMore"] is False
    assert t2["nextOffset"] is None
    assert t2["scannedCampaigns"] == 1
    assert [r["campaignId"] for r in t2["rows"]] == ["222"]


def test_spv_status_skips_ad_extensions_when_no_spotlight_videos_and_supports_only_enabled(authenticated_client, monkeypatch, tmp_path):
    seen_state_filters = []
    extension_calls = []

    class FilterCampaignsAPI(FakeCampaignsAPI):
        def list(self, state_filter=None, name_filter=None, campaign_ids=None, max_results=100, next_token=None):
            seen_state_filters.append(state_filter)
            return {"campaigns": [{"campaignId": "111", "name": "SL_1", "state": "ENABLED"}]}

    class NoVideoClient(FakeClient):
        def post(self, path, body, content_type=None):
            if path == "/adsApi/v1/query/ads":
                return {
                    "ads": [
                        {
                            "adId": "ad-no-vid",
                            "campaignId": "111",
                            "adGroupId": "ag-1",
                            "adType": "PRODUCT_AD",
                            "state": "ENABLED",
                            "creative": {"productCreative": {"productCreativeSettings": {}}},
                        }
                    ]
                }
            if path == "/adsApi/v1/query/adExtensions":
                extension_calls.append(body)
                return {"adExtensions": []}
            return super().post(path, body, content_type=content_type)

    fake_ads = SimpleNamespace(
        _client=NoVideoClient(),
        accounts=FakeAccountsAPI(),
        sp_campaigns=FilterCampaignsAPI(),
        sp_ad_groups=FakeAdGroupsAPI(),
    )
    svc = AdsToolsService(
        profiles_cache_path=tmp_path / "profiles.json",
        creative_assets_dir=tmp_path / "ca",
        ads_factory=lambda *a, **kw: fake_ads,
    )
    monkeypatch.setattr(portal.app.state, "ads_tools_service", svc)

    res = authenticated_client.post(
        "/api/ads-tools/spv/status",
        headers={"X-Country-Code": "US", "X-Profile-Id": "411773750468707"},
        json={"campaigns": "", "paginated": True, "only_enabled": True, "batch_size": 40},
    )
    assert res.status_code == 200
    assert res.json()["data"]["rows"] == []
    assert seen_state_filters == [["ENABLED"]]
    assert extension_calls == []


def test_query_sp_campaign_metrics_aggregates_and_recomputes_ratios():
    from datetime import date
    from ads_tools.spv_metrics import query_sp_campaign_metrics

    class FakeCursor:
        def __init__(self):
            self.step = 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=()):
            self.step += 1

        def fetchone(self):
            return {"max_date": date(2026, 12, 16)}

        def fetchall(self):
            return [
                {
                    "campaign_id": "111",
                    "impressions": 1000,
                    "clicks": 50,
                    "cost": 25.0,
                    "sales7d": 100.0,
                    "purchases7d": 5,
                    "units_sold7d": 6,
                    "active_days": 14,
                },
                {
                    "campaign_id": "222",
                    "impressions": 500,
                    "clicks": 0,
                    "cost": 0.0,
                    "sales7d": 0.0,
                    "purchases7d": 0,
                    "units_sold7d": 0,
                    "active_days": 3,
                },
                {
                    "campaign_id": "999",
                    "impressions": 9999,
                    "clicks": 99,
                    "cost": 99.0,
                    "sales7d": 0.0,
                    "purchases7d": 0,
                    "units_sold7d": 0,
                    "active_days": 14,
                },
            ]

    class FakeConn:
        def __init__(self):
            self.closed = False

        def cursor(self):
            return FakeCursor()

        def close(self):
            self.closed = True

    conn = FakeConn()
    result = query_sp_campaign_metrics(
        "411773750468707",
        ["111", "222", "333"],
        days=14,
        connection_factory=lambda: conn,
    )
    assert conn.closed is True
    assert result["available"] is True
    assert result["dateRange"] == {"startDate": "2026-12-03", "endDate": "2026-12-16", "days": 14}
    assert result["matchedCampaigns"] == 2
    assert result["requestedCampaigns"] == 3

    m111 = result["metricsByCampaignId"]["111"]
    assert m111["ctr"] == 0.05
    assert m111["cpc"] == 0.5
    assert m111["cvr"] == 0.1
    assert m111["acos"] == 0.25
    assert m111["roas"] == 4.0

    m222 = result["metricsByCampaignId"]["222"]
    assert m222["ctr"] == 0.0
    assert m222["cpc"] is None
    assert m222["acos"] is None
    assert m222["roas"] is None

    assert result["summary"]["impressions"] == 1500
    assert result["summary"]["clicks"] == 50
    assert result["summary"]["cost"] == 25.0
    assert result["summary"]["sales7d"] == 100.0
    assert result["summary"]["ctr"] == round(50 / 1500, 6)
    assert result["summary"]["roas"] == 4.0


def test_query_sp_campaign_metrics_no_data():
    from ads_tools.spv_metrics import query_sp_campaign_metrics

    class EmptyCursor:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def execute(self, sql, params=()):
            pass

        def fetchone(self):
            return {"max_date": None}

    class EmptyConn:
        def cursor(self):
            return EmptyCursor()

        def close(self):
            pass

    result = query_sp_campaign_metrics(
        "411773750468707",
        ["111"],
        days=7,
        connection_factory=lambda: EmptyConn(),
    )
    assert result["available"] is False
    assert result["matchedCampaigns"] == 0
    assert result["metricsByCampaignId"] == {}


def test_spv_metrics_route(authenticated_client, monkeypatch, tmp_path):
    calls = []

    def fake_metrics(profile_id, campaign_ids, days=14):
        calls.append((profile_id, list(campaign_ids), days))
        return {
            "available": True,
            "dateRange": {"startDate": "2026-12-10", "endDate": "2026-12-16", "days": days},
            "matchedCampaigns": 1,
            "requestedCampaigns": len(campaign_ids),
            "summary": {"impressions": 100, "clicks": 5, "cost": 2.5, "sales7d": 20.0, "purchases7d": 1, "ctr": 0.05, "acos": 0.125, "roas": 8.0},
            "metricsByCampaignId": {"111": {"impressions": 100, "clicks": 5, "cost": 2.5, "sales7d": 20.0, "purchases7d": 1, "ctr": 0.05, "acos": 0.125, "roas": 8.0}},
        }

    svc = AdsToolsService(
        profiles_cache_path=tmp_path / "profiles.json",
        creative_assets_dir=tmp_path / "ca",
        ads_factory=lambda *a, **kw: make_fake_ads(),
        metrics_query_fn=fake_metrics,
    )
    monkeypatch.setattr(portal.app.state, "ads_tools_service", svc)

    missing_profile = authenticated_client.post(
        "/api/ads-tools/spv/metrics",
        json={"campaign_ids": ["111"], "days": 7},
    )
    assert missing_profile.status_code == 400

    ok_res = authenticated_client.post(
        "/api/ads-tools/spv/metrics",
        headers={"X-Country-Code": "US", "X-Profile-Id": "411773750468707"},
        json={"campaign_ids": ["111", "222"], "days": 30},
    )
    assert ok_res.status_code == 200
    assert ok_res.json()["data"]["matchedCampaigns"] == 1
    assert calls == [("411773750468707", ["111", "222"], 30)]


def test_public_asset_classification_and_media_fields():
    from ads_tools.creative_assets import public_asset

    spv_row = {
        "assetId": "amzn1.assetlibrary.asset1.spv1",
        "version": "version_v1",
        "name": "SL_Video.mp4",
        "assetType": "VIDEO",
        "status": "ACTIVE",
        "tags": ["SL"],
        "creationTime": 1700000000000,
        "associatedContexts": {
            "ASIN": [{"id": "B000000001"}],
            "PROGRAM": [{"id": "SPONSORED_PRODUCTS_VIDEO"}],
        },
        "fileMetadata": {"sizeInBytes": 1024000, "resolutionWidth": 1280, "resolutionHeight": 720, "durationInSeconds": 15.0},
        "storageLocationUrls": {
            "defaultUrl": "https://m.media-amazon.com/vid.mp4",
            "processedUrls": {
                "INTRO_SPLASH": "https://m.media-amazon.com/introSplash.mp4",
                "VIDEO_DEFAULT_OPTIMIZED": "https://m.media-amazon.com/opt.mp4",
            },
        },
    }
    pub_spv = public_asset(spv_row)
    assert pub_spv["category"] == "SPV"
    assert pub_spv["thumbnailUrl"] == ""
    assert pub_spv["videoThumbUrl"] == "https://m.media-amazon.com/vid.mp4"
    assert pub_spv["previewUrl"] == "https://m.media-amazon.com/vid.mp4"
    assert pub_spv["width"] == 1280
    assert pub_spv["height"] == 720
    assert pub_spv["durationSeconds"] == 15.0
    assert pub_spv["isAutoImported"] is False

    aplus_pub = public_asset({
        "assetId": "amzn1.assetlibrary.asset1.ap1",
        "name": "aplus_banner.jpg",
        "assetType": "IMAGE",
        "associatedContexts": {"PROGRAM": [{"id": "A_PLUS"}]},
        "fileMetadata": {"width": 970, "height": 600},
        "storageLocationUrls": {"defaultUrl": "https://m.media-amazon.com/full.jpg", "processedUrls": {"IMAGE_THUMBNAIL_500": "https://m.media-amazon.com/t500.jpg"}},
    })
    assert aplus_pub["category"] == "A_PLUS"
    assert aplus_pub["thumbnailUrl"] == "https://m.media-amazon.com/t500.jpg"
    assert aplus_pub["previewUrl"] == "https://m.media-amazon.com/full.jpg"

    ffc_pub = public_asset({"assetId": "amzn1.assetlibrary.asset1.ffc1", "name": "dsp.mp4", "assetType": "VIDEO", "associatedContexts": {"PROGRAM": [{"id": "AMAZON_DSP"}]}})
    assert ffc_pub["category"] == "FFC"

    sb_pub = public_asset({"assetId": "amzn1.assetlibrary.asset1.sb1", "name": "sb.jpg", "assetType": "IMAGE", "associatedContexts": {"PROGRAM": [{"id": "SB"}]}})
    assert sb_pub["category"] == "SB"

    listing_pub = public_asset({"assetId": "amzn1.assetlibrary.asset1.lst1", "name": "https://m.media-amazon.com/images/I/foo.jpg", "assetType": "IMAGE"})
    assert listing_pub["category"] == "LISTING"
    assert listing_pub["isAutoImported"] is True

    other_pub = public_asset({"assetId": "amzn1.assetlibrary.asset1.oth1", "name": "misc.png", "assetType": "IMAGE"})
    assert other_pub["category"] == "OTHER"


def test_creative_assets_paginated_search(authenticated_client, monkeypatch, tmp_path):
    search_bodies = []

    class PagedClient(FakeClient):
        def request(self, method, path, body=None, *, accept=None, params=None, timeout=None):
            if path == "/assets/search":
                search_bodies.append(body)
                ident = (body.get("pageCriteria") or {}).get("identifier") or {}
                if ident.get("token") == "tok-2":
                    return {
                        "totalRecords": 2,
                        "token": None,
                        "assetList": [{"assetId": "amzn1.assetlibrary.asset1.p2", "version": "version_v1", "name": "Asset2.jpg", "assetType": "IMAGE"}],
                    }
                return {
                    "totalRecords": 2,
                    "token": "tok-2",
                    "assetList": [{"assetId": ASSET_ID, "version": "version_v1", "name": "Asset1.mp4", "assetType": "VIDEO"}],
                }
            return super().request(method, path, body=body, accept=accept, params=params, timeout=timeout)

    fake_ads = SimpleNamespace(
        _client=PagedClient(),
        accounts=FakeAccountsAPI(),
        sp_campaigns=FakeCampaignsAPI(),
        sp_ad_groups=FakeAdGroupsAPI(),
    )
    svc = AdsToolsService(
        profiles_cache_path=tmp_path / "profiles.json",
        creative_assets_dir=tmp_path / "ca",
        ads_factory=lambda *a, **kw: fake_ads,
    )
    monkeypatch.setattr(portal.app.state, "ads_tools_service", svc)

    headers = {"X-Country-Code": "US", "X-Profile-Id": "411773750468707"}
    p1 = authenticated_client.post(
        "/api/ads-tools/creative-assets/search",
        headers=headers,
        json={"paginated": True, "page_size": 100},
    )
    assert p1.status_code == 200
    d1 = p1.json()["data"]
    assert d1["total"] == 2
    assert d1["hasMore"] is True
    assert d1["nextToken"] == "tok-2"
    assert len(d1["rows"]) == 1

    p2 = authenticated_client.post(
        "/api/ads-tools/creative-assets/search",
        headers=headers,
        json={"paginated": True, "page_size": 100, "token": "tok-2", "page_number": 2},
    )
    assert p2.status_code == 200
    d2 = p2.json()["data"]
    assert d2["hasMore"] is False
    assert d2["nextToken"] is None
    assert [r["name"] for r in d2["rows"]] == ["Asset2.jpg"]
    assert len(search_bodies) == 2


def test_creative_assets_meta_store_sync_and_query(authenticated_client, monkeypatch, tmp_path):
    fake_ads = make_fake_ads()
    svc = AdsToolsService(
        profiles_cache_path=tmp_path / "profiles.json",
        creative_assets_dir=tmp_path / "ca",
        meta_store_path=tmp_path / "ca_meta.sqlite3",
        ads_factory=lambda *a, **kw: fake_ads,
    )
    monkeypatch.setattr(portal.app.state, "ads_tools_service", svc)
    headers = {"X-Country-Code": "US", "X-Profile-Id": "411773750468707"}

    st0 = authenticated_client.get("/api/ads-tools/creative-assets/meta/status", headers=headers)
    assert st0.status_code == 200
    assert st0.json()["data"]["hasLocalCache"] is False

    from ads_tools.creative_assets_api import CreativeAssetsAPI
    sync_state = svc.start_ca_meta_sync(("US", "411773750468707"), CreativeAssetsAPI(fake_ads._client), synchronous=True)
    assert sync_state["status"] == "COMPLETED"
    assert sync_state["cachedCount"] == 1
    assert sync_state["hasLocalCache"] is True

    q1 = authenticated_client.post(
        "/api/ads-tools/creative-assets/meta/query",
        headers=headers,
        json={"tag": "SL", "asset_type": "VIDEO"},
    )
    assert q1.status_code == 200
    d1 = q1.json()["data"]
    assert d1["source"] == "local_cache"
    assert d1["total"] == 1
    assert len(d1["rows"]) == 1
    assert d1["userTags"] == [{"tag": "SL", "count": 1}]

    q2 = authenticated_client.post(
        "/api/ads-tools/creative-assets/meta/query",
        headers=headers,
        json={"tag": "NON_EXISTENT"},
    )
    assert q2.status_code == 200
    assert q2.json()["data"]["rows"] == []


def test_creative_assets_download_allows_missing_content_hash_with_exact_size(monkeypatch, tmp_path):
    import httpx
    from ads_tools.creative_assets_api import CreativeAssetsAPI

    payload = b"\x89PNG\r\n\x1a\n1234567890"

    class FakeResp:
        is_redirect = False
        headers = {}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            pass

        def iter_bytes(self, chunk_size=1024):
            yield payload

    monkeypatch.setattr(httpx, "stream", lambda *a, **kw: FakeResp())
    api = CreativeAssetsAPI(None)
    out = api.download(
        {
            "name": "aplus.png",
            "isDownloadable": True,
            "fileMetadata": {"sizeInBytes": len(payload), "contentHash": None},
            "storageLocationUrls": {"defaultUrl": "https://m.media-amazon.com/images/S/test.png"},
        },
        tmp_path,
    )
    assert out.read_bytes() == payload
