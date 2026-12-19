"""Creative Assets v3 transport. Registration is deliberately never retried."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path
from urllib.parse import urlparse

import httpx

MAX_FILE_BYTES = 500 * 1024 * 1024
FILE_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".mp4": "video/mp4"}


def safe_error(error) -> str:
    response = getattr(error, "response", None)
    if response is not None:
        message = response.text[:1200]
        return re.sub(r'https?://[^\s"<>]+', "[URL]", f"Amazon HTTP {response.status_code}: {message}")
    if isinstance(error, httpx.TransportError):
        return f"Amazon 连接失败（{type(error).__name__}）；再次提交前请先核验已保存的任务结果。"
    return re.sub(r'https?://[^\s"<>]+', "[URL]", str(error))[:1200]


def file_type(filename: str) -> str:
    suffix = Path(filename).suffix.lower()
    if suffix not in FILE_TYPES:
        raise ValueError("请选择 JPG、PNG 或 MP4 格式文件。")
    return FILE_TYPES[suffix]


def validate_transfer_url(url: str, *, upload: bool = False) -> None:
    parsed = urlparse(url)
    suffixes = (".amazonaws.com",) if upload else (".amazonaws.com", ".media-amazon.com", ".cloudfront.net")
    if (
        parsed.scheme != "https"
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
        or not (parsed.hostname or "").endswith(suffixes)
    ):
        raise ValueError("Amazon 返回了不受支持的文件传输地址。")


class CreativeAssetsAPI:
    def __init__(self, client):
        self.client = client

    def _json(self, method: str, path: str, *, body=None, params=None, accept: str):
        return self.client.request(method, path, body, accept=accept, params=params, timeout=90)

    def search(self, body: dict):
        return self._json(
            "POST",
            "/assets/search",
            body=body,
            accept="application/vnd.creativeassetssearchassetsresponse.v3+json",
        )

    def get(self, asset_id: str, version: str | None = None):
        params = {"assetId": asset_id}
        if version:
            params["version"] = version
        return self._json(
            "GET",
            "/assets",
            params=params,
            accept="application/vnd.creativeassetsgetresponse.v3+json",
        )

    def brands(self):
        return self._json("GET", "/brands", accept="application/vnd.brand.v3+json")

    def register(self, body: dict):
        return self._json(
            "POST",
            "/assets/register",
            body=body,
            accept="application/vnd.creativeassetsregisterresponse.v3+json",
        )

    def upload(self, path, filename: str) -> str:
        content_type = file_type(filename)
        size = Path(path).stat().st_size
        if not 0 < size <= MAX_FILE_BYTES:
            raise ValueError("文件大小必须在 1 字节到 500 MB 之间。")
        result = self._json(
            "POST",
            "/assets/upload",
            body={"fileName": filename},
            accept="application/vnd.creativeassetsuploadresponse.v3+json",
        )
        url = result.get("url", "")
        validate_transfer_url(url, upload=True)
        with Path(path).open("rb") as stream:
            response = httpx.put(
                url,
                content=stream,
                headers={"Content-Type": content_type, "Content-Length": str(size)},
                trust_env=False,
                timeout=httpx.Timeout(300, connect=30),
            )
        response.raise_for_status()
        return url

    def download(self, details: dict, directory, progress=None) -> Path:
        metadata = details.get("fileMetadata") or {}
        expected_size = metadata.get("sizeInBytes") or metadata.get("fileSize")
        expected_hash = metadata.get("contentHash")
        if not expected_size or not 0 < expected_size <= MAX_FILE_BYTES:
            raise ValueError("原文件缺少大小信息，或超过 500 MB。")
        url = (details.get("assetFiles") or {}).get("defaultUrl") or (details.get("storageLocationUrls") or {}).get("defaultUrl")
        if not url or details.get("isDownloadable") is False:
            raise ValueError("该原素材不支持下载。")
        path = Path(directory) / ("original" + Path(details["name"]).suffix.lower())
        file_type(path.name)
        digest = hashlib.md5()
        size = 0
        http_content_length: int | None = None
        for _ in range(4):
            validate_transfer_url(url)
            with httpx.stream("GET", url, trust_env=False, timeout=httpx.Timeout(300, connect=30)) as response:
                if response.is_redirect:
                    url = response.headers.get("location", "")
                    continue
                response.raise_for_status()
                cl_header = response.headers.get("content-length")
                if cl_header and cl_header.isdigit():
                    http_content_length = int(cl_header)
                max_allowed = expected_size if expected_hash else MAX_FILE_BYTES
                with path.open("wb") as stream:
                    for chunk in response.iter_bytes(chunk_size=1024 * 1024):
                        size += len(chunk)
                        if size > max_allowed or size > MAX_FILE_BYTES:
                            raise ValueError("下载的原文件超出预期大小。")
                        stream.write(chunk)
                        digest.update(chunk)
                break
        else:
            raise ValueError("原文件下载重定向次数过多。")
        if expected_hash:
            if size != expected_size or digest.hexdigest() != expected_hash:
                raise ValueError("原文件大小或 MD5 校验失败，已取消注册。")
        else:
            if size <= 0 or (http_content_length is not None and size != http_content_length):
                raise ValueError("原文件下载不完整，已取消注册。")
        return path
