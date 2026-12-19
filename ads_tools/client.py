"""Amazon Ads API HTTP client and endpoint wrappers for ads_tools."""
from __future__ import annotations

import os
import threading
import time

import httpx

from . import config
from .gateway.endpoints import CallKind, classify, merge_responses, write_spec
from .gateway.errors import UnguardedWriteError

_TOKEN_LOCK = threading.Lock()
_TOKEN_CACHE: dict[tuple[str, str], tuple[str, float]] = {}
_HTTP_CLIENT = httpx.Client(
    trust_env=False,
    limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
)


class _BoundTransport:
    """Transport handed to the gateway Guard, carrying per-call headers/timeout."""

    def __init__(self, client, extra_headers, timeout, params):
        self.client = client
        self.extra_headers = extra_headers
        self.timeout = timeout
        self.params = params

    def raw_request(self, method, path, body=None, *, content_type=None, accept=None, params=None):
        return self.client.raw_request(
            method,
            path,
            body,
            content_type=content_type,
            accept=accept,
            params=params if params is not None else self.params,
            extra_headers=self.extra_headers,
            timeout=self.timeout,
        )


class AmazonAdsClient:
    """HTTP client that auto-refreshes LWA access tokens."""

    def __init__(
        self,
        profile_id: str | None = None,
        base_url: str | None = None,
        caller=None,
        store=None,
        gateway_mode: str | None = None,
    ):
        self._explicit_profile_id = profile_id
        self.profile_id = profile_id
        self.base_url = base_url or config.API_BASE_URL
        self._access_token: str = ""
        self._token_expires_at: float = 0
        self._creds: dict[str, str] | None = None
        self.last_request_body = None
        self.caller = caller
        self.store = store
        self.gateway_mode = gateway_mode

    def _get_creds(self) -> dict[str, str]:
        if self._creds is None:
            self._creds = config.load_ads_credentials()
            if not self.profile_id:
                self.profile_id = self._creds.get("default_profile_id") or ""
        return self._creds

    def _refresh_token(self) -> None:
        creds = self._get_creds()
        resp = _HTTP_CLIENT.post(
            creds["token_url"],
            data={
                "grant_type": "refresh_token",
                "refresh_token": creds["refresh_token"],
                "client_id": creds["client_id"],
                "client_secret": creds["client_secret"],
            },
            timeout=config.TOKEN_REFRESH_TIMEOUT_SECONDS,
        )
        resp.raise_for_status()
        data = resp.json()
        token = data["access_token"]
        expires_at = time.time() + data.get("expires_in", 3600) - 60
        self._access_token = token
        self._token_expires_at = expires_at
        _TOKEN_CACHE[(creds["token_url"], creds["client_id"])] = (token, expires_at)

    def _get_token(self) -> str:
        now = time.time()
        if now < self._token_expires_at and self._access_token:
            return self._access_token
        creds = self._get_creds()
        cache_key = (creds["token_url"], creds["client_id"])
        with _TOKEN_LOCK:
            cached = _TOKEN_CACHE.get(cache_key)
            if cached and time.time() < cached[1]:
                self._access_token, self._token_expires_at = cached
                return self._access_token
            self._refresh_token()
            return self._access_token

    def _headers(self) -> dict[str, str]:
        creds = self._get_creds()
        headers = {
            "Authorization": f"Bearer {self._get_token()}",
            "Amazon-Advertising-API-ClientId": creds["client_id"],
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.profile_id:
            headers["Amazon-Advertising-API-Scope"] = str(self.profile_id)
        return headers

    def raw_request(
        self,
        method: str,
        path: str,
        body=None,
        *,
        content_type: str | None = None,
        accept: str | None = None,
        params: dict | None = None,
        extra_headers: dict | None = None,
        timeout: float | None = None,
    ):
        method = method.upper()
        headers = self._headers()
        if content_type:
            headers["Content-Type"] = content_type
        if accept:
            headers["Accept"] = accept
        headers.update(extra_headers or {})
        url = f"{self.base_url}{path}"
        self.last_request_body = body if body is not None else (params or {})
        kwargs = dict(
            headers=headers,
            params=params,
            timeout=config.AMAZON_API_REQUEST_TIMEOUT_SECONDS if timeout is None else timeout,
        )
        if method != "GET":
            kwargs["json"] = body if body is not None else {}
        resp = _HTTP_CLIENT.request(method, url, **kwargs)
        resp.raise_for_status()
        if not resp.content:
            return None
        return resp.json()

    def _gateway_enforced(self) -> bool:
        return (self.gateway_mode or os.environ.get("ADS_API_GATEWAY", "off")).strip().lower() == "enforce"

    def request(
        self,
        method: str,
        path: str,
        body=None,
        *,
        content_type: str | None = None,
        accept: str | None = None,
        params: dict | None = None,
        extra_headers: dict | None = None,
        timeout: float | None = None,
        idempotency_key: str | None = None,
    ):
        kind = classify(method, path)
        if kind is CallKind.READ or not self._gateway_enforced():
            return self.raw_request(
                method,
                path,
                body,
                content_type=content_type,
                accept=accept,
                params=params,
                extra_headers=extra_headers,
                timeout=timeout,
            )
        if self.caller is None:
            raise UnguardedWriteError(f"{method.upper()} {path} 会变更 Amazon Ads 状态，必须提供 CallerContext")
        from .gateway.guard import Guard
        from .gateway.store import MySQLGatewayStore

        store = self.store if self.store is not None else MySQLGatewayStore.from_config()
        guard = Guard(
            _BoundTransport(self, extra_headers, timeout, params),
            store,
            self.caller,
            jsonl_dir=config.GATEWAY_JSONL_DIR,
            profile_id=self.profile_id,
            skip_conflicts=self.caller.caller_type == "scheduled",
        )
        try:
            result = guard.write(
                method,
                path,
                body,
                content_type=content_type,
                accept=accept,
                idempotency_key=idempotency_key,
            )
        finally:
            self.last_request_body = body
        if result.status == "REJECTED" and result.skipped_keys and result.responses == [None]:
            return {"skipped": result.skipped_keys}
        return merge_responses(write_spec(method, path), result.responses)

    def get(self, path: str, params: dict | None = None, accept_type: str | None = None):
        return self.raw_request("GET", path, params=params, accept=accept_type)

    def post(self, path: str, body: dict | None = None, content_type: str | None = None):
        return self.request("POST", path, body or {}, content_type=content_type, accept=content_type)

    def put(self, path: str, body: dict | None = None, content_type: str | None = None):
        return self.request("PUT", path, body if body is not None else {}, content_type=content_type, accept=content_type)

    def delete(self, path: str, body: dict | None = None):
        return self.request("DELETE", path, body or {})


class AccountsAPI:
    def __init__(self, client: AmazonAdsClient):
        self.client = client

    def list_profiles(self) -> list | dict:
        return self.client.get("/v2/profiles")


class SPCampaignsAPI:
    _CT = "application/vnd.spCampaign.v3+json"

    def __init__(self, client: AmazonAdsClient):
        self.client = client

    def list(
        self,
        state_filter: list[str] | None = None,
        name_filter: list[str] | None = None,
        campaign_ids: list[str] | None = None,
        max_results: int = 100,
        next_token: str | None = None,
    ) -> dict:
        body: dict = {"maxResults": max_results}
        if state_filter:
            body["stateFilter"] = {"include": state_filter}
        if name_filter:
            body["nameFilter"] = {"include": name_filter, "queryTermMatchType": "BROAD_MATCH"}
        if campaign_ids:
            body["campaignIdFilter"] = {"include": campaign_ids}
        if next_token:
            body["nextToken"] = next_token
        return self.client.post("/sp/campaigns/list", body, content_type=self._CT)

    def get_optimization_eligibility(self, campaign_ids: list[str]) -> dict:
        return self.client.post("/sp/rules/campaignOptimization/eligibility", {"campaignIds": campaign_ids})

    def get_optimization_state(self, campaign_ids: list[str]) -> dict:
        return self.client.post("/sp/rules/campaignOptimization/state", {"campaignIds": campaign_ids})

    def get_optimization_rule(self, campaign_optimization_id: str) -> dict:
        return self.client.get(f"/sp/rules/campaignOptimization/{campaign_optimization_id}")

    def create_optimization_rule(self, rule: dict) -> dict:
        return self.client.post("/sp/rules/campaignOptimization", rule)

    def update_optimization_rule(self, rule: dict) -> dict:
        return self.client.put("/sp/rules/campaignOptimization", rule)

    def delete_optimization_rule(self, campaign_optimization_id: str) -> dict:
        return self.client.delete(f"/sp/rules/campaignOptimization/{campaign_optimization_id}")


class SPAdGroupsAPI:
    _CT = "application/vnd.spadGroup.v3+json"

    def __init__(self, client: AmazonAdsClient):
        self.client = client

    def list(
        self,
        campaign_ids: list[str] | None = None,
        ad_group_ids: list[str] | None = None,
        state_filter: list[str] | None = None,
        name_filter: list[str] | None = None,
        max_results: int = 100,
        next_token: str | None = None,
    ) -> dict:
        body: dict = {"maxResults": max_results, "includeExtendedDataFields": True}
        if campaign_ids:
            body["campaignIdFilter"] = {"include": campaign_ids}
        if ad_group_ids:
            body["adGroupIdFilter"] = {"include": ad_group_ids}
        if state_filter:
            body["stateFilter"] = {"include": state_filter}
        if name_filter:
            body["nameFilter"] = {"include": name_filter, "queryTermMatchType": "BROAD_MATCH"}
        if next_token:
            body["nextToken"] = next_token
        return self.client.post("/sp/adGroups/list", body, content_type=self._CT)


class AmazonAds:
    """Unified facade for migrated Amazon Ads Tools."""

    def __init__(
        self,
        profile_id: str | None = None,
        base_url: str | None = None,
        caller=None,
        store=None,
        gateway_mode: str | None = None,
    ):
        self._client = AmazonAdsClient(profile_id, base_url, caller=caller, store=store, gateway_mode=gateway_mode)
        self.accounts = AccountsAPI(self._client)
        self.sp_campaigns = SPCampaignsAPI(self._client)
        self.sp_ad_groups = SPAdGroupsAPI(self._client)
