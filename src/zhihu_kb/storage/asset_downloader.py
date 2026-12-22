"""Async image localizer with multi-candidate fallback and structured failure diagnostics."""

from __future__ import annotations

import asyncio
import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

import httpx

from zhihu_kb.models.article import AssetFailureCategory, AssetFailureRecord
from zhihu_kb.storage.html_processor import ImageCandidateGroup

_CONTENT_TYPE_TO_EXT: dict[str, str] = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/avif": ".avif",
    "image/svg+xml": ".svg",
    "image/bmp": ".bmp",
}

_NON_IMAGE_MIME_PREFIXES = ("application/json", "text/html", "text/plain", "image/x-empty")
_ALLOWED_URL_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".avif", ".svg", ".bmp"}

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Referer": "https://www.zhihu.com/",
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
}


@dataclass
class AssetDownloadResult:
    assets_map: dict[str, str] = field(default_factory=dict)
    failed_urls: list[str] = field(default_factory=list)
    failures: list[AssetFailureRecord] = field(default_factory=list)
    downloaded_count: int = 0
    reused_count: int = 0


def detect_extension(url: str, content_type: str | None = None, payload: bytes = b"") -> str:
    """Detect a safe image extension using Content-Type, magic bytes, and URL path."""
    if content_type:
        mime = content_type.split(";")[0].strip().lower()
        if mime in _CONTENT_TYPE_TO_EXT:
            return _CONTENT_TYPE_TO_EXT[mime]

    if payload:
        if payload.startswith(b"\x89PNG\r\n\x1a\n"):
            return ".png"
        if payload.startswith(b"\xff\xd8\xff"):
            return ".jpg"
        if payload.startswith((b"GIF87a", b"GIF89a")):
            return ".gif"
        if len(payload) >= 12 and payload[:4] == b"RIFF" and payload[8:12] == b"WEBP":
            return ".webp"

    path_ext = Path(urlparse(url).path).suffix.lower()
    if path_ext == ".jpeg":
        return ".jpg"
    if path_ext in _ALLOWED_URL_EXTS:
        return path_ext
    return ".jpg"


def _url_hash(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:16]


def _find_existing_asset(assets_dir: Path, digest: str) -> Path | None:
    if not assets_dir.exists():
        return None
    for candidate in assets_dir.glob(f"{digest}.*"):
        if candidate.is_file() and candidate.stat().st_size > 0:
            return candidate
    return None


def _is_valid_image_response(resp: httpx.Response) -> bool:
    if resp.status_code != 200 or not resp.content:
        return False
    ct = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    if ct and any(ct.startswith(bad) for bad in _NON_IMAGE_MIME_PREFIXES):
        return False
    return True


def _diagnose_group_failure(
    group: ImageCandidateGroup,
    attempts: list[tuple[str, int | None, str]],
) -> AssetFailureRecord:
    """Classify why all fallback candidates failed into an actionable diagnostic category."""
    statuses = [st for _, st, _ in attempts if st is not None]
    errors = [err for _, _, err in attempts if err]

    # Network / transient server errors take priority as retryable
    if any(st in (429, 500, 502, 503, 504) for st in statuses) or any(
        err.startswith(("Timeout", "Connect", "Network", "RemoteProtocol", "ReadError")) for err in errors
    ):
        first_status = next((st for st in statuses if st in (429, 500, 502, 503, 504)), statuses[0] if statuses else None)
        detail = f"HTTP {first_status}" if first_status else (errors[0] if errors else "网络异常")
        return AssetFailureRecord(
            url=group.canonical_url,
            tried_urls=list(group.candidates),
            category=AssetFailureCategory.NETWORK_OR_TRANSIENT,
            http_status=first_status,
            reason=f"网络或图床服务端临时错误（{detail}，已尝试 {len(group.candidates)} 个候选链接），可运行 `zhihu repair-assets` 重试",
            retryable=True,
        )

    if any(st == 403 for st in statuses):
        return AssetFailureRecord(
            url=group.canonical_url,
            tried_urls=list(group.candidates),
            category=AssetFailureCategory.UPSTREAM_FORBIDDEN,
            http_status=403,
            reason=f"知乎图床拒绝访问（HTTP 403，已尝试 {len(group.candidates)} 个候选链接），可能受防盗链或权限限制",
            retryable=True,
        )

    if statuses and all(st in (404, 410) for st in statuses):
        return AssetFailureRecord(
            url=group.canonical_url,
            tried_urls=list(group.candidates),
            category=AssetFailureCategory.UPSTREAM_NOT_FOUND,
            http_status=statuses[0],
            reason=f"知乎图床返回 HTTP {statuses[0]}（已尝试全部 {len(group.candidates)} 个候选链接），该图片已在源站被删除或永久失效",
            retryable=False,
        )

    last_detail = f"HTTP {statuses[-1]}" if statuses else (errors[-1] if errors else "未知原因")
    return AssetFailureRecord(
        url=group.canonical_url,
        tried_urls=list(group.candidates),
        category=AssetFailureCategory.UNKNOWN,
        http_status=statuses[-1] if statuses else None,
        reason=f"下载失败（{last_detail}，已尝试 {len(group.candidates)} 个候选链接）",
        retryable=True,
    )


class AssetDownloader:
    """Downloads remote Zhihu images into an article's local `assets/` directory."""

    def __init__(
        self,
        timeout_seconds: float = 25.0,
        concurrency: int = 4,
        max_retries: int = 2,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self.concurrency = max(1, concurrency)
        self.max_retries = max(0, max_retries)
        self._external_client = client

    async def download_many(self, urls: list[str], article_dir: Path) -> AssetDownloadResult:
        """Backwards-compatible flat URL download wrapper."""
        groups = [ImageCandidateGroup(canonical_url=u, candidates=[u]) for u in urls]
        return await self.download_groups(groups, article_dir)

    async def download_groups(
        self,
        groups: list[ImageCandidateGroup],
        article_dir: Path,
    ) -> AssetDownloadResult:
        """Download ordered `ImageCandidateGroup`s with automatic fallback and diagnostics."""
        result = AssetDownloadResult()
        if not groups:
            return result

        assets_dir = article_dir / "assets"
        sem = asyncio.Semaphore(self.concurrency)

        downloadable_groups: list[ImageCandidateGroup] = []
        for group in groups:
            if group.is_upstream_placeholder:
                rec = AssetFailureRecord(
                    url=group.canonical_url,
                    tried_urls=list(group.candidates),
                    category=AssetFailureCategory.UPSTREAM_PLACEHOLDER,
                    http_status=None,
                    reason=group.placeholder_reason or "知乎源站无效空图占位符，客观不可下载",
                    retryable=False,
                )
                result.failures.append(rec)
                result.failed_urls.append(group.canonical_url)
            else:
                downloadable_groups.append(group)

        if not downloadable_groups:
            return result

        assets_dir.mkdir(parents=True, exist_ok=True)

        async def _run_with_client(client: httpx.AsyncClient) -> None:
            tasks = [
                self._download_group(client, sem, group, assets_dir, result)
                for group in downloadable_groups
            ]
            await asyncio.gather(*tasks)

        if self._external_client is not None:
            await _run_with_client(self._external_client)
        else:
            async with httpx.AsyncClient(
                headers=_DEFAULT_HEADERS,
                timeout=self.timeout_seconds,
                follow_redirects=True,
            ) as client:
                await _run_with_client(client)

        return result

    async def _download_group(
        self,
        client: httpx.AsyncClient,
        sem: asyncio.Semaphore,
        group: ImageCandidateGroup,
        assets_dir: Path,
        result: AssetDownloadResult,
    ) -> None:
        # 1) Reuse already localized file if any candidate was previously saved
        for cand_url in group.candidates:
            existing = _find_existing_asset(assets_dir, _url_hash(cand_url))
            if existing is not None:
                rel = f"assets/{existing.name}"
                result.assets_map[cand_url] = rel
                result.assets_map[group.canonical_url] = rel
                result.reused_count += 1
                return

        # 2) Try each candidate in priority order with transient retries
        attempts: list[tuple[str, int | None, str]] = []

        async with sem:
            for cand_url in group.candidates:
                cand_status: int | None = None
                cand_err = ""
                for attempt in range(self.max_retries + 1):
                    try:
                        resp = await client.get(cand_url)
                        cand_status = resp.status_code
                        if _is_valid_image_response(resp):
                            digest = _url_hash(cand_url)
                            ext = detect_extension(cand_url, resp.headers.get("content-type"), resp.content)
                            filename = f"{digest}{ext}"
                            target = assets_dir / filename
                            tmp = assets_dir / f".{filename}.{os.getpid()}.tmp"
                            tmp.write_bytes(resp.content)
                            os.replace(tmp, target)
                            rel = f"assets/{filename}"
                            result.assets_map[cand_url] = rel
                            result.assets_map[group.canonical_url] = rel
                            result.downloaded_count += 1
                            return
                        if resp.status_code in (403, 404, 410):
                            cand_err = f"HTTP {resp.status_code}"
                            break
                        ct = resp.headers.get("content-type", "")
                        cand_err = f"HTTP {resp.status_code} ({ct})"
                    except Exception as exc:  # noqa: BLE001
                        cand_err = f"{type(exc).__name__}: {exc}"
                    if attempt < self.max_retries:
                        await asyncio.sleep(0.5 * (attempt + 1))

                attempts.append((cand_url, cand_status, cand_err))

        failure = _diagnose_group_failure(group, attempts)
        result.failures.append(failure)
        result.failed_urls.append(group.canonical_url)
