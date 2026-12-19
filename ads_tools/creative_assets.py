"""Read, preview, append associations, and manage durable creative-asset jobs."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path

from .creative_assets_api import file_type, safe_error

ASSET_ID = re.compile(r"amzn1\.assetlibrary\.asset1\.[A-Za-z0-9]+\Z")
TOKEN = re.compile(r"[a-f0-9]{32}\Z")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def unique(values):
    return list(dict.fromkeys(values))


def parse_asins(value) -> list[str]:
    parts = value if isinstance(value, list) else re.split(r"[\s,;|，；]+", str(value or ""))
    values = unique(str(v).strip().upper() for v in parts if str(v).strip() and not re.fullmatch(r"[-:]+", str(v).strip()))
    if any(not re.fullmatch(r"[A-Z0-9]{10}", v) for v in values):
        raise ValueError("每个 ASIN 必须为 10 位字母或数字。")
    if len(values) > 100:
        raise ValueError("每个素材最多支持 100 个去重后的 ASIN。")
    return values


def parse_tags(value) -> list[str]:
    parts = value if isinstance(value, list) else re.split(r"[\n,;，；]+", str(value or ""))
    values = unique(str(v).strip() for v in parts if str(v).strip())
    if len(values) > 100 or any(len(v) > 100 for v in values):
        raise ValueError("最多支持 100 个标签，且每个标签不超过 100 个字符。")
    return values


def asset_ids(values) -> list[str]:
    if not isinstance(values, list) or not 1 <= len(values) <= 20:
        raise ValueError("请选择 1 到 20 个素材。")
    result = unique(values)
    if any(not isinstance(v, str) or not ASSET_ID.fullmatch(v) for v in result):
        raise ValueError("无效的素材 ID。")
    return result


def _classify_asset_category(
    asset_type: str | None,
    programs: list[str],
    approved_programs: list[str],
    sub_types: list[str],
    is_auto_imported: bool,
) -> str:
    prog_set = set(programs)
    approved_set = set(approved_programs)
    sub_set = set(sub_types)
    if "SPONSORED_PRODUCTS_VIDEO" in prog_set or (
        asset_type == "VIDEO" and "SPONSORED_PRODUCTS_VIDEO_SPOTLIGHT_ADVERTISER_UPLOAD" in approved_set
    ):
        return "SPV"
    if "A_PLUS" in prog_set:
        return "A_PLUS"
    if "AMAZON_DSP" in prog_set or any(p.startswith("FULL_FUNNEL") for p in prog_set):
        return "FFC"
    if "SB" in prog_set or "STORES" in prog_set:
        return "SB"
    if "INTEGRATED_VIDEO_EXPERIENCE" in prog_set or is_auto_imported or "PRODUCT_IMAGE" in sub_set:
        return "LISTING"
    return "OTHER"


def public_asset(row: dict) -> dict:
    context = row.get("associatedContexts") or {}
    metadata = row.get("fileMetadata") or {}
    urls = row.get("storageLocationUrls") or {}
    processed = urls.get("processedUrls") if isinstance(urls.get("processedUrls"), dict) else {}
    default_url = str(urls.get("defaultUrl") or "")

    asset_type = row.get("assetType")
    name = str(row.get("name", "") or "")
    programs = unique(
        str(x["id"]).strip().upper()
        for x in ((context.get("PROGRAM") or []) + (context.get("ASSET_SOURCE") or []))
        if isinstance(x, dict) and x.get("id")
    )
    approved_programs = unique(str(x).strip() for x in (row.get("specCheckApprovedPrograms") or []) if x)
    sub_types = unique(str(x).strip() for x in (row.get("assetSubTypeList") or []) if x)
    is_auto_imported = name.strip().lower().startswith(("http://", "https://"))
    category = _classify_asset_category(asset_type, programs, approved_programs, sub_types, is_auto_imported)

    if asset_type == "VIDEO":
        thumbnail_url = ""
        for val in processed.values():
            s = str(val or "")
            if s.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
                thumbnail_url = s
                break
        preview_url = default_url
        video_thumb_url = default_url
    else:
        thumbnail_url = str(processed.get("IMAGE_THUMBNAIL_500") or default_url)
        preview_url = default_url
        video_thumb_url = ""

    return {
        "assetId": row["assetId"],
        "version": row.get("version"),
        "name": name,
        "assetType": asset_type,
        "status": row.get("status"),
        "tags": row.get("tags") or [],
        "asins": unique(x["id"] for x in context.get("ASIN", []) if x.get("id")),
        "size": metadata.get("sizeInBytes") or metadata.get("fileSize") or 0,
        "category": category,
        "programs": programs,
        "approvedPrograms": approved_programs,
        "assetSubTypes": sub_types,
        "isAutoImported": is_auto_imported,
        "thumbnailUrl": thumbnail_url,
        "videoThumbUrl": video_thumb_url,
        "previewUrl": preview_url,
        "width": int(metadata.get("resolutionWidth") or metadata.get("width") or 0),
        "height": int(metadata.get("resolutionHeight") or metadata.get("height") or 0),
        "durationSeconds": float(metadata.get("durationInSeconds") or 0.0),
        "creationTime": int(row.get("creationTime") or 0),
        "lastUpdatedTime": int(row.get("lastUpdatedTime") or 0),
    }


class AssetWorkflow:
    def __init__(self, api, progress=None):
        self.api = api
        self.progress = progress or (lambda value: None)

    def _build_search_body(
        self,
        *,
        text: str = "",
        tag: str = "",
        asset_type: str = "",
        file_size: int | None = None,
        page_size: int = 100,
    ) -> dict:
        filters = []
        if tag:
            filters.append({"valueField": "TAG", "values": [tag]})
        if asset_type:
            if asset_type not in ("IMAGE", "VIDEO"):
                raise ValueError("素材类型只能选择 IMAGE（图片）或 VIDEO（视频）。")
            filters.append({"valueField": "ASSET_TYPE", "values": [asset_type]})
        size = max(1, min(100, int(page_size or 100)))
        body: dict = {"pageCriteria": {"size": size}}
        if text:
            body["text"] = text
        if filters:
            body["filterCriteria"] = {"valueFilters": filters}
        if file_size is not None:
            body.setdefault("filterCriteria", {})["rangeFilters"] = [
                {"rangeField": "SIZE", "ranges": [{"start": str(file_size), "end": str(file_size)}]}
            ]
        return body

    def search_page(
        self,
        text: str = "",
        tag: str = "",
        asset_type: str = "",
        file_size: int | None = None,
        page_size: int = 100,
        token: str | None = None,
        page_number: int = 1,
    ) -> dict:
        body = self._build_search_body(
            text=text,
            tag=tag,
            asset_type=asset_type,
            file_size=file_size,
            page_size=page_size,
        )
        if token:
            body["pageCriteria"]["identifier"] = {"token": token, "pageNumber": max(2, int(page_number))}
        response = self.api.search(body)
        if not isinstance(response, dict) or not isinstance(response.get("assetList"), list):
            raise ValueError("Amazon 返回了无效的素材列表。")
        rows, seen = [], set()
        for row in response["assetList"]:
            if not row.get("assetId"):
                raise ValueError("Amazon 返回的素材缺少 assetId。")
            identity = (row["assetId"], row.get("version"))
            if identity not in seen:
                rows.append(row)
                seen.add(identity)
        next_token = response.get("token") or None
        return {
            "rows": rows,
            "totalRecords": response.get("totalRecords"),
            "nextToken": next_token,
            "pageNumber": int(page_number),
            "hasMore": bool(next_token),
        }

    def search_all(self, text: str = "", tag: str = "", asset_type: str = "", file_size: int | None = None) -> list[dict]:
        body = self._build_search_body(text=text, tag=tag, asset_type=asset_type, file_size=file_size, page_size=100)
        result, seen, tokens = [], set(), set()
        for page in range(1, 1001):
            response = self.api.search(body)
            if not isinstance(response, dict) or not isinstance(response.get("assetList"), list):
                raise ValueError("Amazon 返回了无效的素材列表。")
            for row in response["assetList"]:
                if not row.get("assetId"):
                    raise ValueError("Amazon 返回的素材缺少 assetId。")
                identity = (row["assetId"], row.get("version"))
                if identity not in seen:
                    result.append(row)
                    seen.add(identity)
            token = response.get("token")
            if not token:
                if response.get("totalRecords") is not None and int(response["totalRecords"]) > len(result):
                    raise ValueError("Amazon 分页在获取全部素材前意外结束。")
                return result
            if token in tokens:
                raise ValueError("Amazon 返回了重复的分页令牌。")
            tokens.add(token)
            body["pageCriteria"]["identifier"] = {"token": token, "pageNumber": page + 1}
        raise ValueError("素材检索超出最大分页限制。")

    def current(self, asset_id: str):
        data = self.api.get(asset_id)
        if data.get("assetGlobal", {}).get("assetId") != asset_id or not data.get("assetVersionList"):
            raise ValueError("无法在当前选中的 Profile 中校验该素材身份。")
        version = max(
            data["assetVersionList"],
            key=lambda v: (v.get("creationTime") or 0, v.get("assetIdentifier", {}).get("version", "")),
        )
        latest_ver = (version.get("assetIdentifier") or {}).get("version")
        rows = [r for r in self.search_all(text=version["name"]) if r["assetId"] == asset_id and r.get("version")]
        if not rows:
            raise ValueError("无法校验该素材当前的关联状态。")
        chosen = next((r for r in rows if r.get("version") == latest_ver), None)
        if chosen is None:
            chosen = max(rows, key=lambda r: (r.get("creationTime") or 0, str(r.get("version") or "")))
        matched = next(
            (v for v in data["assetVersionList"] if (v.get("assetIdentifier") or {}).get("version") == chosen["version"]),
            None,
        )
        if matched is None:
            raise ValueError("无法将当前版本与素材详情匹配。")
        return data, matched, chosen

    def preview(self, ids, asins, tags) -> list[dict]:
        ids, asins, tags = asset_ids(ids), parse_asins(asins), parse_tags(tags)
        if not asins and not tags:
            raise ValueError("请填写要追加的 ASIN 或标签。")
        result = []
        for aid in ids:
            _, _, row = self.current(aid)
            item = public_asset(row)
            old_asins, old_tags = item["asins"], item["tags"]
            merged = unique(old_asins + asins)
            if len(merged) > 100:
                raise ValueError(f"{item['name']}：合并后的 ASIN 总数超过 100 个。")
            parse_tags(unique(old_tags + tags))
            item.update({
                "asins": merged,
                "tags": unique(old_tags + tags),
                "previousASINs": old_asins,
                "previousTags": old_tags,
                "addASINs": [x for x in asins if x not in old_asins],
                "addTags": [x for x in tags if x not in old_tags],
            })
            result.append(item)
        return result

    def _brand(self, data: dict) -> str:
        ids = {a.removeprefix("BRAND:") for a in data.get("assetGlobal", {}).get("accountIds", []) if a.startswith("BRAND:")}
        brands = [b for b in self.api.brands() if b.get("brandId") in ids]
        if len(brands) != 1:
            raise ValueError("无法唯一确定该素材所属的品牌。")
        return brands[0]["brandEntityId"]

    def verify(self, aid: str, asins: list[str], tags: list[str]) -> dict:
        _, detail, row = self.current(aid)
        actual = public_asset(row)
        missing = [a for a in asins if a not in actual["asins"]]
        missing_tags = [t for t in tags if t not in actual["tags"]]
        verified = not missing and not missing_tags and detail.get("assetStatus") == "ACTIVE"
        return {
            **actual,
            "status": "VERIFIED" if verified else "PENDING_VERIFICATION",
            "assetStatus": detail.get("assetStatus"),
            "missingASINs": missing,
            "missingTags": missing_tags,
            "expectedASINs": asins,
            "expectedTags": tags,
        }

    def update(self, ids, asins, tags, directory) -> list[dict]:
        plans = self.preview(ids, asins, tags)
        self.progress({"plans": plans})
        result = []
        for index, plan in enumerate(plans):
            aid = plan["assetId"]
            self.progress({"phase": "PREPARING", "name": plan["name"], "completed": index, "total": len(plans)})
            if not plan["addASINs"] and not plan["addTags"]:
                result.append({**plan, "status": "SKIPPED"})
                continue
            attempted = False
            registered = False
            fresh = plan
            try:
                fresh = self.preview([aid], asins, tags)[0]
                plans[index] = fresh
                plan = fresh
                self.progress({"plans": plans})
                if not fresh["addASINs"] and not fresh["addTags"]:
                    result.append({**fresh, "status": "SKIPPED"})
                    continue
                data, detail, _ = self.current(aid)
                brand = self._brand(data)
                workdir = Path(directory) / str(index)
                workdir.mkdir(parents=True, exist_ok=True)
                self.progress({"phase": "DOWNLOADING", "name": fresh["name"]})
                source = self.api.download(detail, workdir)
                self.progress({"phase": "UPLOADING", "name": fresh["name"]})
                location = self.api.upload(source, source.name)
                body = {
                    "url": location,
                    "name": fresh["name"],
                    "assetType": fresh["assetType"],
                    "assetSubTypeList": detail.get("assetSubTypes") or [],
                    "asinList": fresh["asins"],
                    "tags": fresh["tags"],
                    "associatedSubEntityList": [{"brandEntityId": brand}],
                    "versionInfo": {"linkedAssetId": aid, "versionNotes": "Append confirmed ASINs and tags."},
                }
                if not body["asinList"]:
                    body.pop("asinList")
                self.progress({"phase": "REGISTERING", "name": fresh["name"], "assetId": aid})
                attempted = True
                registration = self.api.register(body)
                registered = True
                if registration.get("assetId") != aid:
                    raise ValueError("注册返回了不同的素材 ID，请先核对后再重新提交。")
                self.progress({"phase": "VERIFYING", "name": fresh["name"]})
                verified = self.verify(aid, fresh["asins"], fresh["tags"])
                result.append({**verified, "addASINs": fresh["addASINs"], "addTags": fresh["addTags"]})
            except Exception as error:
                try:
                    recovered = self.verify(aid, fresh["asins"], fresh["tags"]) if attempted else None
                except Exception:
                    recovered = None
                if recovered and recovered["status"] == "VERIFIED":
                    result.append(recovered)
                else:
                    response = getattr(error, "response", None)
                    rejected = response is not None and 400 <= response.status_code < 500 and response.status_code != 408
                    uncertain = attempted and (registered or not rejected)
                    result.append({
                        **plan,
                        "status": "PENDING_VERIFICATION" if uncertain else "FAILED",
                        "error": safe_error(error),
                        "expectedASINs": plan["asins"],
                        "expectedTags": plan["tags"],
                    })
            self.progress({"phase": "WORKING", "completed": index + 1, "total": len(plans), "results": result})
        return result

    def create(self, source, filename: str, name: str, brand: str, asins, tags) -> list[dict]:
        asins, tags = parse_asins(asins), parse_tags(tags)
        brands = self.api.brands()
        available = {b.get("brandEntityId") for b in brands}
        if brand not in available:
            raise ValueError("请为当前 Profile 选择一个可用的品牌。")
        digest = hashlib.md5()
        with Path(source).open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        duplicate = []
        for row in self.search_all(file_size=Path(source).stat().st_size):
            data = self.api.get(row["assetId"])
            if any(v.get("fileMetadata", {}).get("contentHash") == digest.hexdigest() for v in data.get("assetVersionList", [])):
                duplicate.append(row["assetId"])
        if len(unique(duplicate)) > 1:
            raise ValueError("素材库中存在多个相同内容的文件，请直接选中已有素材进行更新。")
        linked = None
        subtypes = ["BACKGROUND_VIDEO"] if file_type(filename).startswith("video/") else ["OTHER_IMAGE"]
        if duplicate:
            data, detail, _ = self.current(duplicate[0])
            if self._brand(data) != brand:
                raise ValueError("该文件已归属其他品牌，请直接选中已有素材进行更新。")
            linked = self.preview(duplicate, asins, tags)[0]
            if not linked["addASINs"] and not linked["addTags"]:
                return [{**linked, "status": "SKIPPED"}]
            asins, tags, name = linked["asins"], linked["tags"], linked["name"]
            subtypes = detail.get("assetSubTypes") or subtypes
            self.progress({"plans": [linked]})
        self.progress({"phase": "UPLOADING", "name": name})
        location = self.api.upload(source, filename)
        body = {
            "url": location,
            "name": name,
            "assetType": "VIDEO" if file_type(filename).startswith("video/") else "IMAGE",
            "assetSubTypeList": subtypes,
            "tags": tags,
            "associatedSubEntityList": [{"brandEntityId": brand}],
        }
        if linked:
            body["versionInfo"] = {
                "linkedAssetId": linked["assetId"],
                "versionNotes": "Append confirmed associations to the existing original file.",
            }
        if asins:
            body["asinList"] = asins
        self.progress({"phase": "REGISTERING", "name": name})
        result = self.api.register(body)
        aid = result.get("assetId")
        if not isinstance(aid, str) or not ASSET_ID.fullmatch(aid):
            raise ValueError("注册响应缺少 assetId，请先核验后再重新提交。")
        if linked and aid != linked["assetId"]:
            raise ValueError("注册返回了不同的素材，请先核验后再重新提交。")
        self.progress({"phase": "VERIFYING", "assetId": aid, "name": name})
        try:
            verified = self.verify(aid, asins, tags)
        except Exception:
            verified = {
                "assetId": aid,
                "name": name,
                "version": result.get("versionId"),
                "status": "PENDING_VERIFICATION",
                "expectedASINs": asins,
                "expectedTags": tags,
            }
        return [verified]


class AssetJobs:
    def __init__(self, root, launch=None):
        self.root = Path(root)
        self.lock = threading.RLock()
        self.active: set[str] = set()
        self.launch = launch or (lambda work: threading.Thread(target=work, daemon=True).start())

    def folder(self, scope: tuple[str, str]) -> Path:
        country, profile = scope
        if not re.fullmatch(r"[A-Z]{2}", country) or not re.fullmatch(r"[0-9]+", profile):
            raise ValueError("必须先选择有效的国家和 Profile。")
        return self.root / country / profile

    def path(self, scope: tuple[str, str], key: str) -> Path:
        if not isinstance(key, str) or not TOKEN.fullmatch(key):
            raise ValueError("无效的请求标识。")
        return self.folder(scope) / (key + ".json")

    def save(self, path: Path, data: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)

    def get(self, scope: tuple[str, str], key: str) -> dict:
        with self.lock:
            path = self.path(scope, key)
            data = json.loads(path.read_text(encoding="utf-8"))
            if data["status"] in ("QUEUED", "RUNNING") and key not in self.active:
                data.update(
                    status="INTERRUPTED",
                    phase="RECHECK_REQUIRED",
                    error="任务执行期间服务发生重启或中断，请先点击“重新核验结果”再提交新任务。",
                )
                self.save(path, data)
            return data

    def staged(self, scope: tuple[str, str], key: str):
        if not isinstance(key, str) or not TOKEN.fullmatch(key):
            raise ValueError("无效的上传文件标识。")
        path = self.path(scope, key).parent / "files" / (key + ".json")
        data = json.loads(path.read_text(encoding="utf-8"))
        return path.parent / data["storedName"], data

    def release(self, scope: tuple[str, str], key: str) -> None:
        lockfile = self.folder(scope) / "active.lock"
        if lockfile.exists() and lockfile.read_text(encoding="utf-8") == key:
            lockfile.unlink(missing_ok=True)

    def submit(self, scope: tuple[str, str], nonce: str, payload: dict, task):
        path = self.path(scope, nonce)
        fingerprint = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
        with self.lock:
            if path.exists():
                current = self.get(scope, nonce)
                if current["fingerprint"] != fingerprint:
                    raise ValueError("该请求标识已被用于其他不同请求，请刷新后重试。")
                return current
            folder = self.folder(scope)
            folder.mkdir(parents=True, exist_ok=True)
            staged = None
            if payload.get("upload_id"):
                _, staged = self.staged(scope, payload["upload_id"])
                if staged.get("consumedJob"):
                    raise ValueError("该上传文件已提交过任务，请查看已保存的任务结果。")
            lockfile = folder / "active.lock"
            try:
                fd = os.open(lockfile, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                previous = lockfile.read_text(encoding="utf-8")
                raise ValueError(f"当前 Profile 已有未完结任务，请先核对后再发起新请求：{previous}")
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(nonce)
            if staged is not None:
                staged["consumedJob"] = nonce
                self.save(folder / "files" / (payload["upload_id"] + ".json"), staged)
            data = {
                "jobId": nonce,
                "status": "QUEUED",
                "phase": "QUEUED",
                "createdAt": _now(),
                "country": scope[0],
                "profileId": scope[1],
                "fingerprint": fingerprint,
                "payload": payload,
                "results": [],
            }
            self.save(path, data)
            self.active.add(nonce)

        def progress(update: dict) -> None:
            with self.lock:
                current = json.loads(path.read_text(encoding="utf-8"))
                current.update(update)
                current["updatedAt"] = _now()
                self.save(path, current)

        def work() -> None:
            try:
                progress({"status": "RUNNING"})
                directory = folder / nonce
                directory.mkdir(exist_ok=True)
                rows = task(progress, directory)
                statuses = {r["status"] for r in rows}
                status = (
                    "COMPLETED"
                    if rows and statuses <= {"VERIFIED", "SKIPPED"}
                    else ("PENDING_VERIFICATION" if "PENDING_VERIFICATION" in statuses else "FAILED")
                )
                progress({"status": status, "phase": status, "results": rows})
            except Exception as error:
                current = json.loads(path.read_text(encoding="utf-8"))
                response = getattr(error, "response", None)
                rejected = response is not None and 400 <= response.status_code < 500 and response.status_code != 408
                uncertain = current.get("phase") == "VERIFYING" or (current.get("phase") == "REGISTERING" and not rejected)
                progress({"status": "PENDING_VERIFICATION" if uncertain else "FAILED", "error": safe_error(error)})
            finally:
                with self.lock:
                    self.active.discard(nonce)
                    current = json.loads(path.read_text(encoding="utf-8"))
                    if current["status"] in ("COMPLETED", "FAILED"):
                        self.release(scope, nonce)
                    if payload.get("upload_id"):
                        source, _ = self.staged(scope, payload["upload_id"])
                        source.unlink(missing_ok=True)
                    shutil.rmtree(folder / nonce, ignore_errors=True)

        try:
            self.launch(work)
        except Exception:
            progress({"status": "FAILED", "error": "无法启动后台任务。"})
            with self.lock:
                self.active.discard(nonce)
                self.release(scope, nonce)
            raise
        return self.get(scope, nonce)
