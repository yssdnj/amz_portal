"""FastAPI routes and service coordinator for migrated Amazon Ads Tools."""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
import re
from threading import Lock, Thread
from typing import Any, Callable
import uuid

from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from . import config
from .campaign_bidding import apply_batch_update, get_batch_status, split_ids
from .campaign_lookup import lookup_campaign_ids, split_campaign_names
from .client import AmazonAds
from .creative_assets import AssetJobs, AssetWorkflow, _now, asset_ids, parse_asins, parse_tags, public_asset
from .creative_assets_api import CreativeAssetsAPI, MAX_FILE_BYTES, file_type, safe_error
from .creative_assets_store import CreativeAssetsMetaStore
from .gateway.callers import attach_caller, web_caller
from .gateway.errors import RecentChangesNeedAck
from .spv_metrics import query_sp_campaign_metrics
from .spv import (
    apply_spv_batch_add,
    lookup_spv_campaigns,
    lookup_spv_campaigns_page,
    parse_videos_from_request,
    preview_spv_batch_add,
    split_lines,
)

logger = logging.getLogger(__name__)

ACCEPTED_CONFIRM_TEXTS = ("确认", "Confirm")
REQUIRED_CONFIRM_TEXT = "确认"


def _err_payload(exc: Exception):
    response = getattr(exc, "response", None)
    if response is not None:
        try:
            return response.json()
        except Exception:
            return response.text
    return str(exc)


def _recent_changes_response(exc: RecentChangesNeedAck) -> JSONResponse:
    def iso(value):
        return value.isoformat() if hasattr(value, "isoformat") else value

    rows = [
        {
            "entity_key": c.get("entity_key"),
            "source": c.get("source"),
            "caller_id": c.get("caller_id"),
            "purpose": c.get("purpose"),
            "at": iso(c.get("at")),
            "batch_id": c.get("batch_id"),
            "before": c.get("before_json"),
            "after": c.get("after_json"),
            "changed_field": c.get("changed_field"),
            "old_value": c.get("old_value"),
            "new_value": c.get("new_value"),
        }
        for c in exc.changes
    ]
    return JSONResponse(
        {
            "error": "这些广告对象最近 7 天被其他调用方修改过，请核对明细后确认并填写原因再提交",
            "error_code": "RECENT_CHANGES_NEED_ACK",
            "recent_changes": rows,
        },
        status_code=409,
    )


class AdsToolsService:
    """Manages profile discovery/cache, Ads client construction, and Creative Assets jobs."""

    def __init__(
        self,
        *,
        profiles_cache_path: Path | str | None = None,
        creative_assets_dir: Path | str | None = None,
        meta_store_path: Path | str | None = None,
        ads_factory: Callable[..., Any] | None = None,
        metrics_query_fn: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self.profiles_cache_path = Path(profiles_cache_path or config.DEFAULT_PROFILES_CACHE_PATH)
        self.jobs = AssetJobs(creative_assets_dir or config.DEFAULT_CREATIVE_ASSETS_DIR)
        self.ca_meta_store = CreativeAssetsMetaStore(meta_store_path or config.DEFAULT_CREATIVE_ASSETS_META_PATH)
        self._ca_sync_lock = Lock()
        self._ca_sync_active: set[tuple[str, str]] = set()
        self._ads_factory = ads_factory or AmazonAds
        self._metrics_query_fn = metrics_query_fn or query_sp_campaign_metrics
        self._all_profiles_cache: list[dict] | None = None
        self._all_profiles_lock = Lock()
        self._country_profile_cache: dict[str, tuple[str, str]] = {}

    def start_ca_meta_sync(
        self,
        selected: tuple[str, str],
        api: CreativeAssetsAPI,
        *,
        synchronous: bool = False,
    ) -> dict[str, Any]:
        country, profile = selected
        with self._ca_sync_lock:
            if selected in self._ca_sync_active:
                return self.ca_meta_store.get_sync_state(country, profile)
            self._ca_sync_active.add(selected)
            state = self.ca_meta_store.set_sync_state(
                country,
                profile,
                status="RUNNING",
                fetched_count=0,
                started_at=_now(),
                finished_at=None,
                error=None,
            )

        def _worker() -> None:
            try:
                wf = AssetWorkflow(api)
                by_asset_id: dict[str, dict[str, Any]] = {}
                token: str | None = None
                page_num = 1
                total_remote: int | None = None
                for _ in range(1000):
                    page_res = wf.search_page(page_size=100, token=token, page_number=page_num)
                    if page_res.get("totalRecords") is not None:
                        total_remote = int(page_res["totalRecords"])
                    for raw in page_res["rows"]:
                        pub = public_asset(raw)
                        aid = pub["assetId"]
                        prev = by_asset_id.get(aid)
                        if prev is None or (pub.get("creationTime", 0), str(pub.get("version") or "")) >= (
                            prev.get("creationTime", 0),
                            str(prev.get("version") or ""),
                        ):
                            by_asset_id[aid] = pub
                    self.ca_meta_store.set_sync_state(
                        country,
                        profile,
                        status="RUNNING",
                        fetched_count=len(by_asset_id),
                        total_remote=total_remote,
                    )
                    token = page_res.get("nextToken")
                    if not token:
                        break
                    page_num += 1
                collected = list(by_asset_id.values())
                self.ca_meta_store.replace_scope(country, profile, collected)
                self.ca_meta_store.set_sync_state(
                    country,
                    profile,
                    status="COMPLETED",
                    fetched_count=len(collected),
                    total_remote=total_remote if total_remote is not None else len(collected),
                    finished_at=_now(),
                    error=None,
                )
            except Exception as exc:
                self.ca_meta_store.set_sync_state(
                    country,
                    profile,
                    status="FAILED",
                    finished_at=_now(),
                    error=safe_error(exc),
                )
            finally:
                with self._ca_sync_lock:
                    self._ca_sync_active.discard(selected)

        if synchronous:
            _worker()
            return self.ca_meta_store.get_sync_state(country, profile)
        Thread(target=_worker, daemon=True, name=f"ca-meta-sync-{country}-{profile}").start()
        return state

    def query_spv_metrics(self, profile_id: str, campaign_ids: list[str], days: int = 14) -> dict[str, Any]:
        return self._metrics_query_fn(profile_id, campaign_ids, days=days)

    def build_ads(self, profile_id: str | None, base_url: str | None, *, caller=None):
        return self._ads_factory(profile_id, base_url, caller=caller)

    def _load_profiles_from_disk(self) -> list[dict]:
        try:
            payload = json.loads(self.profiles_cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return []
        profiles = payload.get("profiles") if isinstance(payload, dict) else None
        if not isinstance(profiles, list):
            return []
        return [item for item in profiles if isinstance(item, dict) and item.get("profileId")]

    def _save_profiles_to_disk(self, profiles: list[dict]) -> None:
        self.profiles_cache_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.profiles_cache_path.with_suffix(".tmp")
        temp.write_text(json.dumps({"profiles": profiles}, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.profiles_cache_path)

    def _fetch_all_profiles(self) -> list[dict]:
        all_profiles: list[dict] = []
        seen: set[str] = set()
        successful_regions = 0
        for base_url in (config.API_BASE_URL, config.API_BASE_URL_EU, config.API_BASE_URL_FE):
            try:
                result = self.build_ads(None, base_url).accounts.list_profiles()
                successful_regions += 1
                items = result if isinstance(result, list) else result.get("profiles", [])
                for profile in items:
                    profile_id = str(profile.get("profileId", ""))
                    if profile_id and profile_id not in seen:
                        seen.add(profile_id)
                        all_profiles.append(profile)
            except Exception as exc:
                response = getattr(exc, "response", None)
                logger.warning(
                    "Profile lookup failed: endpoint=%s error=%s status=%s",
                    base_url,
                    type(exc).__name__,
                    getattr(response, "status_code", None),
                )
        if successful_regions < 3:
            for profile in self._load_profiles_from_disk():
                profile_id = str(profile["profileId"])
                if profile_id not in seen:
                    seen.add(profile_id)
                    all_profiles.append(profile)
        if all_profiles:
            try:
                self._save_profiles_to_disk(all_profiles)
            except OSError as exc:
                logger.warning("Unable to persist Profile cache: error=%s", type(exc).__name__)
        return all_profiles

    def get_all_profiles(self, *, refresh: bool = False) -> list[dict]:
        if self._all_profiles_cache is None or refresh:
            with self._all_profiles_lock:
                if self._all_profiles_cache is None and not refresh:
                    self._all_profiles_cache = self._load_profiles_from_disk() or None
                if self._all_profiles_cache is None or refresh:
                    self._all_profiles_cache = self._fetch_all_profiles() or self._all_profiles_cache
        return self._all_profiles_cache or []

    def resolve_profile(self, request: Request) -> tuple[str | None, str | None]:
        profile_id = (request.headers.get("X-Profile-Id") or "").strip()
        country_code = (request.headers.get("X-Country-Code") or "").strip().upper()
        if profile_id:
            base_url = config.COUNTRY_BASE_URL.get(country_code) if country_code else None
            return profile_id, base_url
        if not country_code:
            return None, None
        if country_code not in self._country_profile_cache:
            for base_url in (config.API_BASE_URL, config.API_BASE_URL_EU, config.API_BASE_URL_FE):
                try:
                    profiles = self.build_ads(None, base_url).accounts.list_profiles()
                    items = profiles if isinstance(profiles, list) else profiles.get("profiles", [])
                    for p in items:
                        cc = (p.get("countryCode") or "").upper()
                        pid = str(p.get("profileId", ""))
                        if cc and pid:
                            self._country_profile_cache[cc] = (pid, base_url)
                except Exception:
                    pass
        entry = self._country_profile_cache.get(country_code)
        return entry if entry else (None, None)

    def web_ads(self, request: Request, body: dict | None, *, purpose: str | None = None):
        profile_id, base_url = self.resolve_profile(request)
        confirmed = isinstance(body, dict) and body.get("confirm_text") in ACCEPTED_CONFIRM_TEXTS
        ack = confirmed and body.get("ack_recent_changes") is True
        reason = str(body.get("override_reason") or "") if ack else None
        caller = web_caller(
            request.url.path,
            confirmed,
            purpose,
            ack_recent_changes=ack,
            override_reason=reason,
        )
        return attach_caller(self.build_ads(profile_id, base_url, caller=caller), caller)


def _get_service(app: FastAPI) -> AdsToolsService:
    svc = getattr(app.state, "ads_tools_service", None)
    if svc is None:
        svc = AdsToolsService()
        app.state.ads_tools_service = svc
    return svc


async def _read_json_dict(request: Request) -> dict:
    try:
        data = await request.json()
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


async def _read_required_json_dict(request: Request) -> dict:
    try:
        data = await request.json()
    except Exception:
        raise ValueError("请求体必须为有效的 JSON 对象。") from None
    if not isinstance(data, dict):
        raise ValueError("请求体必须为 JSON 对象。")
    return data


def _check_confirmation(body: dict) -> JSONResponse | None:
    if body.get("confirm_text") in ACCEPTED_CONFIRM_TEXTS:
        return None
    return JSONResponse(
        {
            "error": "生产写操作需要输入“确认”",
            "required_confirm_text": REQUIRED_CONFIRM_TEXT,
        },
        status_code=400,
    )


def _creative_scope(request: Request) -> tuple[str, str]:
    profile = (request.headers.get("X-Profile-Id") or "").strip()
    country = (request.headers.get("X-Country-Code") or "").strip().upper()
    if not re.fullmatch(r"[0-9]+", profile) or country not in config.COUNTRY_BASE_URL:
        raise ValueError("请先在上方选择有效的国家站点和广告账户 Profile。")
    return country, profile


def _creative_api(svc: AdsToolsService, selected: tuple[str, str]) -> CreativeAssetsAPI:
    country, profile = selected
    caller = web_caller("/api/ads-tools/creative-assets", True, "creative asset create/update")
    ads = svc.build_ads(profile, config.COUNTRY_BASE_URL[country], caller=caller)
    client = getattr(ads, "_client", ads)
    return CreativeAssetsAPI(client)


def install_ads_tools_routes(
    app: FastAPI,
    *,
    require_full_access: Callable[[Request], str],
    record_audit: Callable[[str, str, str, str, str], None] | None = None,
) -> None:
    """Register all migrated Amazon Ads Tools endpoints onto FastAPI."""

    if getattr(app.state, "ads_tools_service", None) is None:
        app.state.ads_tools_service = AdsToolsService()

    def _audit(username: str, action: str, detail: str = "") -> None:
        if record_audit is not None:
            record_audit(username, "ads_tools", action, "submitted", detail)

    def _call(request: Request, body: dict, fn: Callable[[Any], Any], *, require_confirm: bool = False) -> JSONResponse:
        if require_confirm:
            confirm_err = _check_confirmation(body)
            if confirm_err is not None:
                return confirm_err
        svc = _get_service(app)
        request_id = str(uuid.uuid4())
        ads = svc.web_ads(request, body)
        try:
            result = fn(ads)
            actual_req = getattr(getattr(ads, "_client", None), "last_request_body", None)
            return JSONResponse({"request_id": request_id, "request_body": actual_req, "data": result}, status_code=200)
        except RecentChangesNeedAck as exc:
            return _recent_changes_response(exc)
        except Exception as exc:
            actual_req = getattr(getattr(ads, "_client", None), "last_request_body", None)
            return JSONResponse(
                {"request_id": request_id, "request_body": actual_req, "error": _err_payload(exc)},
                status_code=400,
            )

    @app.get("/api/ads-tools/profiles")
    def ads_tools_profiles(request: Request, refresh: str = ""):
        require_full_access(request)
        svc = _get_service(app)
        try:
            profiles = svc.get_all_profiles(refresh=refresh == "1")
            return JSONResponse({"data": profiles})
        except Exception as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    @app.post("/api/ads-tools/campaign-lookup")
    async def ads_tools_campaign_lookup(request: Request):
        require_full_access(request)
        body = await _read_json_dict(request)
        names = split_campaign_names(body.get("campaign_names", ""))
        return await run_in_threadpool(_call, request, body, lambda ads: lookup_campaign_ids(ads, names))

    @app.post("/api/ads-tools/bidding-strategy/status")
    async def ads_tools_bidding_status(request: Request):
        require_full_access(request)
        body = await _read_json_dict(request)
        campaign_ids = split_ids(body.get("campaign_ids", ""))
        return await run_in_threadpool(_call, request, body, lambda ads: get_batch_status(ads, campaign_ids))

    @app.post("/api/ads-tools/bidding-strategy/batch-update")
    async def ads_tools_bidding_batch_update(request: Request):
        username = require_full_access(request)
        body = await _read_json_dict(request)
        confirm_err = _check_confirmation(body)
        if confirm_err is not None:
            return confirm_err
        campaign_ids = split_ids(body.get("campaign_ids", ""))
        res = await run_in_threadpool(
            _call,
            request,
            body,
            lambda ads: apply_batch_update(
                ads=ads,
                campaign_ids=campaign_ids,
                target_strategy=body.get("target_strategy"),
                other_strategy=body.get("other_strategy"),
                roas=str(body.get("roas", "")).strip(),
                rule_name_prefix=str(body.get("rule_name_prefix") or "RuleROAS").strip() or "RuleROAS",
            ),
            require_confirm=True,
        )
        if res.status_code == 200:
            _audit(username, "bidding_strategy_batch_update", f"campaigns={len(campaign_ids)}")
        return res

    @app.post("/api/ads-tools/spv/status")
    async def ads_tools_spv_status(request: Request):
        require_full_access(request)
        body = await _read_json_dict(request)
        campaigns = split_campaign_names(body.get("campaigns", ""))
        if body.get("paginated") or body.get("next_token") is not None or body.get("offset") is not None or body.get("batch_size") is not None:
            only_enabled = bool(body.get("only_enabled"))
            state_filter = ["ENABLED"] if only_enabled else ["ENABLED", "PAUSED"]
            return await run_in_threadpool(
                _call,
                request,
                body,
                lambda ads: lookup_spv_campaigns_page(
                    ads,
                    campaigns,
                    batch_size=body.get("batch_size", 20),
                    next_token=body.get("next_token"),
                    campaign_ids=body.get("campaign_ids"),
                    offset=body.get("offset", 0),
                    state_filter=state_filter,
                ),
            )
        return await run_in_threadpool(_call, request, body, lambda ads: {"rows": lookup_spv_campaigns(ads, campaigns)})

    @app.post("/api/ads-tools/spv/metrics")
    async def ads_tools_spv_metrics(request: Request):
        require_full_access(request)
        body = await _read_json_dict(request)
        svc = _get_service(app)
        profile_id, _ = svc.resolve_profile(request)
        if not profile_id:
            return JSONResponse({"error": "请先选择有效的广告账户 Profile。"}, status_code=400)
        raw_ids = body.get("campaign_ids")
        campaign_ids = raw_ids if isinstance(raw_ids, list) else split_ids(raw_ids or "")
        days = body.get("days", 14)
        try:
            result = await run_in_threadpool(svc.query_spv_metrics, profile_id, campaign_ids, days)
            return JSONResponse({"data": result}, status_code=200)
        except ValueError as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except Exception as exc:
            logger.warning("SPV local metrics query failed: profile=%s error=%s", profile_id, type(exc).__name__)
            return JSONResponse({"error": "查询本地 SP 表现数据失败，请确认数据库服务正常。"}, status_code=502)

    @app.post("/api/ads-tools/spv/preview")
    async def ads_tools_spv_preview(request: Request):
        require_full_access(request)
        body = await _read_json_dict(request)
        return await run_in_threadpool(
            _call,
            request,
            body,
            lambda ads: preview_spv_batch_add(
                ads=ads,
                campaign_values=split_campaign_names(body.get("campaigns", "")),
                asins=split_lines(body.get("asins", "")),
                videos=parse_videos_from_request(body),
                existing_video_handling=body.get("existing_video_handling"),
            ),
        )

    @app.post("/api/ads-tools/spv/batch-update")
    async def ads_tools_spv_batch_update(request: Request):
        username = require_full_access(request)
        body = await _read_json_dict(request)
        confirm_err = _check_confirmation(body)
        if confirm_err is not None:
            return confirm_err
        campaigns = split_campaign_names(body.get("campaigns", ""))
        res = await run_in_threadpool(
            _call,
            request,
            body,
            lambda ads: apply_spv_batch_add(
                ads=ads,
                campaign_values=campaigns,
                asins=split_lines(body.get("asins", "")),
                videos=parse_videos_from_request(body),
                existing_video_handling=body.get("existing_video_handling"),
            ),
            require_confirm=True,
        )
        if res.status_code == 200:
            _audit(username, "spv_batch_update", f"campaigns={len(campaigns)}")
        return res

    # ── Creative Assets ───────────────────────────────────────────────────────

    def _creative_read(fn: Callable[[], Any]) -> JSONResponse:
        try:
            return JSONResponse({"data": fn()})
        except ValueError as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=400)
        except FileNotFoundError:
            return JSONResponse({"error": "未找到该 Profile 下对应的文件或任务。"}, status_code=404)
        except Exception as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=502)

    @app.get("/api/ads-tools/creative-assets/brands")
    def creative_assets_brands(request: Request):
        require_full_access(request)
        svc = _get_service(app)
        try:
            selected = _creative_scope(request)
        except ValueError as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=400)
        return _creative_read(lambda: _creative_api(svc, selected).brands())

    @app.post("/api/ads-tools/creative-assets/search")
    async def creative_assets_search(request: Request):
        require_full_access(request)
        svc = _get_service(app)
        try:
            selected = _creative_scope(request)
            body = await _read_required_json_dict(request)
        except ValueError as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=400)

        def run():
            wf = AssetWorkflow(_creative_api(svc, selected))
            text = str(body.get("text") or "").strip()
            tag = str(body.get("tag") or "").strip()
            asset_type = str(body.get("asset_type") or "")
            if body.get("paginated") or body.get("token") is not None or body.get("page_size") is not None:
                page_res = wf.search_page(
                    text=text,
                    tag=tag,
                    asset_type=asset_type,
                    page_size=int(body.get("page_size") or 100),
                    token=body.get("token") or None,
                    page_number=int(body.get("page_number") or 1),
                )
                return {
                    "rows": [public_asset(r) for r in page_res["rows"]],
                    "total": page_res["totalRecords"] if page_res["totalRecords"] is not None else len(page_res["rows"]),
                    "nextToken": page_res["nextToken"],
                    "pageNumber": page_res["pageNumber"],
                    "hasMore": page_res["hasMore"],
                }
            rows = wf.search_all(text=text, tag=tag, asset_type=asset_type)
            return {"rows": [public_asset(r) for r in rows], "total": len(rows)}

        return await run_in_threadpool(_creative_read, run)

    @app.get("/api/ads-tools/creative-assets/meta/status")
    def creative_assets_meta_status(request: Request):
        require_full_access(request)
        svc = _get_service(app)
        try:
            country, profile = _creative_scope(request)
            return JSONResponse({"data": svc.ca_meta_store.get_sync_state(country, profile)})
        except ValueError as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=400)

    @app.post("/api/ads-tools/creative-assets/meta/sync")
    async def creative_assets_meta_sync(request: Request):
        username = require_full_access(request)
        svc = _get_service(app)
        try:
            selected = _creative_scope(request)
        except ValueError as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=400)
        api = _creative_api(svc, selected)
        state = await run_in_threadpool(svc.start_ca_meta_sync, selected, api)
        _audit(username, "creative_assets_meta_sync", f"{selected[0]}:{selected[1]}")
        return JSONResponse({"data": state}, status_code=202)

    @app.post("/api/ads-tools/creative-assets/meta/query")
    async def creative_assets_meta_query(request: Request):
        require_full_access(request)
        svc = _get_service(app)
        try:
            country, profile = _creative_scope(request)
            body = await _read_json_dict(request)
        except ValueError as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=400)
        result = await run_in_threadpool(
            svc.ca_meta_store.query_scope,
            country,
            profile,
            text=str(body.get("text") or "").strip(),
            tag=str(body.get("tag") or "").strip(),
            asset_type=str(body.get("asset_type") or ""),
        )
        return JSONResponse({"data": result})

    @app.post("/api/ads-tools/creative-assets/preview")
    async def creative_assets_preview(request: Request):
        require_full_access(request)
        svc = _get_service(app)
        try:
            selected = _creative_scope(request)
            body = await _read_required_json_dict(request)
            ids = asset_ids(body.get("asset_ids"))
            asins, tags = parse_asins(body.get("asins")), parse_tags(body.get("tags"))
        except ValueError as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=400)
        return await run_in_threadpool(
            _creative_read,
            lambda: {"rows": AssetWorkflow(_creative_api(svc, selected)).preview(ids, asins, tags)},
        )

    @app.post("/api/ads-tools/creative-assets/files")
    async def creative_assets_stage_file(request: Request, file: UploadFile | None = File(default=None)):
        require_full_access(request)
        svc = _get_service(app)
        try:
            selected = _creative_scope(request)
            content_length = request.headers.get("content-length")
            if content_length and int(content_length) > MAX_FILE_BYTES + 1024 * 1024:
                raise ValueError("请选择不超过 500 MB 的文件。")
            if not file or not file.filename:
                raise ValueError("请选择要上传的文件。")
            name = file.filename.replace("\\", "/").rsplit("/", 1)[-1]
            file_type(name)
            key = uuid.uuid4().hex
            directory = svc.jobs.folder(selected) / "files"
            directory.mkdir(parents=True, exist_ok=True)
            stored = key + Path(name).suffix.lower()
            path = directory / stored
            size, digest = 0, hashlib.md5()
            try:
                with path.open("wb") as target:
                    while True:
                        chunk = await file.read(1024 * 1024)
                        if not chunk:
                            break
                        size += len(chunk)
                        if size > MAX_FILE_BYTES:
                            raise ValueError("请选择不超过 500 MB 的文件。")
                        target.write(chunk)
                        digest.update(chunk)
                if not size:
                    raise ValueError("所选文件为空文件。")
                svc.jobs.save(
                    directory / (key + ".json"),
                    {"storedName": stored, "name": name, "size": size, "md5": digest.hexdigest()},
                )
            except Exception:
                path.unlink(missing_ok=True)
                raise
            return JSONResponse({"data": {"uploadId": key, "name": name, "size": size}})
        except ValueError as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=400)
        except Exception as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=500)

    @app.post("/api/ads-tools/creative-assets/{action}")
    async def creative_assets_submit(action: str, request: Request):
        username = require_full_access(request)
        if action not in ("create", "update"):
            return JSONResponse({"error": "未知的操作类型。"}, status_code=404)
        svc = _get_service(app)
        try:
            body = await _read_required_json_dict(request)
        except ValueError as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=400)
        confirm_err = _check_confirmation(body)
        if confirm_err is not None:
            return confirm_err
        try:
            selected = _creative_scope(request)
            asins, tags = parse_asins(body.get("asins")), parse_tags(body.get("tags"))
            request_data: dict[str, Any] = {"action": action, "asins": asins, "tags": tags}
            if action == "update":
                ids = asset_ids(body.get("asset_ids"))
                if not asins and not tags:
                    raise ValueError("请填写要追加的 ASIN 或标签。")
                request_data["asset_ids"] = ids

                def task(progress, folder):
                    return AssetWorkflow(_creative_api(svc, selected), progress).update(ids, asins, tags, folder)
            else:
                source, staged = svc.jobs.staged(selected, body.get("upload_id"))
                name = str(body.get("name") or staged["name"]).strip()
                if not name or len(name) > 200 or any(x in name for x in ("/", "\\", "\x00")):
                    raise ValueError("素材名称需为 1–200 个字符，且不能包含路径分隔符。")
                if Path(name).suffix.lower() != Path(staged["name"]).suffix.lower():
                    raise ValueError("素材名称必须保留原上传文件的扩展名。")
                brand = str(body.get("brand_entity_id") or "").strip()
                if not brand:
                    raise ValueError("请选择所属品牌。")
                request_data.update(
                    upload_id=body["upload_id"],
                    name=name,
                    brand_entity_id=brand,
                    sourceMD5=staged["md5"],
                )

                def task(progress, folder):
                    with source.open("rb") as stream:
                        digest = hashlib.file_digest(stream, "md5").hexdigest()
                    if digest != staged["md5"]:
                        raise ValueError("暂存文件已发生变化，请重新上传。")
                    return AssetWorkflow(_creative_api(svc, selected), progress).create(
                        source, staged["name"], name, brand, asins, tags
                    )

            result = await run_in_threadpool(svc.jobs.submit, selected, body.get("request_id"), request_data, task)
            _audit(username, f"creative_assets_{action}", f"country={selected[0]} profile={selected[1]}")
            return JSONResponse({"data": result}, status_code=202)
        except ValueError as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=400)
        except FileNotFoundError:
            return JSONResponse({"error": "未找到该 Profile 下对应的上传文件。"}, status_code=404)
        except Exception as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=502)

    @app.get("/api/ads-tools/creative-assets/jobs/{key}")
    def creative_assets_job(key: str, request: Request):
        require_full_access(request)
        svc = _get_service(app)
        try:
            selected = _creative_scope(request)
            job = svc.jobs.get(selected, key)
            if job.get("status") == "COMPLETED" and job.get("results"):
                verified = [r for r in job["results"] if r.get("status") == "VERIFIED" and r.get("assetId")]
                if verified:
                    svc.ca_meta_store.upsert_assets(selected[0], selected[1], verified)
            return JSONResponse({"data": job})
        except ValueError as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=400)
        except FileNotFoundError:
            return JSONResponse({"error": "未找到该 Profile 下对应的任务。"}, status_code=404)

    @app.post("/api/ads-tools/creative-assets/jobs/{key}/verify")
    def creative_assets_recheck(key: str, request: Request):
        require_full_access(request)
        svc = _get_service(app)
        try:
            selected = _creative_scope(request)
            with svc.jobs.lock:
                current = svc.jobs.get(selected, key)
                if key in svc.jobs.active:
                    raise ValueError("任务仍在执行中，请稍后再试。")
                workflow = AssetWorkflow(_creative_api(svc, selected))
                data = current["payload"]
                rows = current.get("results") or []
                if data["action"] == "update":
                    previous = {r["assetId"]: r for r in rows + (current.get("plans") or [])}
                    result = []
                    for aid in data["asset_ids"]:
                        old = previous.get(aid) or {}
                        expected_asins = old.get("expectedASINs") or old.get("asins") or data["asins"]
                        expected_tags = old.get("expectedTags") or old.get("tags") or data["tags"]
                        result.append(workflow.verify(aid, expected_asins, expected_tags))
                else:
                    plans = current.get("plans") or []
                    aid = (
                        next((r.get("assetId") for r in rows if r.get("assetId")), None)
                        or current.get("assetId")
                        or next((r.get("assetId") for r in plans if r.get("assetId")), None)
                    )
                    if not aid:
                        matches = []
                        for row in workflow.search_all(text=data["name"]):
                            if row.get("name") != data["name"]:
                                continue
                            detail = workflow.api.get(row["assetId"])
                            if any(
                                v.get("fileMetadata", {}).get("contentHash") == data["sourceMD5"]
                                for v in detail.get("assetVersionList", [])
                            ):
                                matches.append(row["assetId"])
                        if len(set(matches)) != 1:
                            raise ValueError("无法唯一定位到对应的素材注册记录，请先人工核实后再创建新素材。")
                        aid = matches[0]
                    plan = next((r for r in plans if r.get("assetId") == aid), {})
                    result = [workflow.verify(aid, plan.get("asins", data["asins"]), plan.get("tags", data["tags"]))]
                current.update(results=result, updatedAt=_now())
                current["status"] = "COMPLETED" if all(r["status"] == "VERIFIED" for r in result) else "PENDING_VERIFICATION"
                current["phase"] = current["status"]
                current.pop("error", None)
                svc.jobs.save(svc.jobs.path(selected, key), current)
                if current["status"] == "COMPLETED":
                    svc.jobs.release(selected, key)
                return JSONResponse({"data": current})
        except ValueError as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=400)
        except FileNotFoundError:
            return JSONResponse({"error": "未找到该 Profile 下对应的任务。"}, status_code=404)
        except Exception as exc:
            return JSONResponse({"error": safe_error(exc)}, status_code=502)
