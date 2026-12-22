"""Canonical data models for archived Zhihu content."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class ArticleType(str, Enum):
    ANSWER = "answer"
    ARTICLE = "article"
    PIN = "pin"
    ZVIDEO = "zvideo"
    UNKNOWN = "unknown"


class AssetFailureCategory(str, Enum):
    """Structured diagnosis distinguishing objective upstream issues from retryable/script issues."""

    UPSTREAM_PLACEHOLDER = "upstream_placeholder"  # e.g. Zhihu null_720w.jpg / 0x0 broken placeholder
    UPSTREAM_NOT_FOUND = "upstream_not_found"      # All candidates returned HTTP 404 / 410
    UPSTREAM_FORBIDDEN = "upstream_forbidden"      # HTTP 403 access restriction / hotlink block
    NETWORK_OR_TRANSIENT = "network_or_transient"  # Timeout, connection reset, HTTP 429/5xx
    UNKNOWN = "unknown"


class AssetFailureRecord(BaseModel):
    """Diagnostic record for an image that could not be localized."""

    url: str
    tried_urls: list[str] = Field(default_factory=list)
    category: AssetFailureCategory = AssetFailureCategory.UNKNOWN
    http_status: int | None = None
    reason: str = ""
    retryable: bool = True
    last_attempt_at: datetime = Field(default_factory=utc_now)


class AuthorInfo(BaseModel):
    id: str = ""
    name: str = "匿名用户"
    url_token: str = ""
    headline: str = ""
    avatar_url: str = ""
    profile_url: str = ""


class QuestionInfo(BaseModel):
    id: str
    title: str
    url: str = ""
    created_time: datetime | None = None
    updated_time: datetime | None = None


class ArticleRecord(BaseModel):
    """Canonical archived article stored in `resource/_articles/<uid>/article.json`."""

    schema_version: int = 1
    uid: str
    source_id: str
    article_type: ArticleType
    title: str
    author: AuthorInfo = Field(default_factory=AuthorInfo)
    question: QuestionInfo | None = None
    column_title: str | None = None
    source_url: str = ""
    excerpt: str = ""

    # Original unmodified HTML (preserves 100% original fidelity)
    content_html: str = ""
    # Offline-ready HTML with localized `./assets/...` paths and math metadata
    local_html: str = ""
    # Clean Markdown derived from HTML (useful for reading & AI ingestion)
    content_markdown: str = ""

    # Native Zhihu topic tags associated with the question/article
    topics: list[str] = Field(default_factory=list)
    # Mapping of original remote image URL -> relative asset path (e.g. "assets/a1b2c3.jpg")
    assets: dict[str, str] = Field(default_factory=dict)
    # Image URLs that failed to download (legacy/flat list kept for quick checks)
    failed_assets: list[str] = Field(default_factory=list)
    # Detailed structured failure diagnostics distinguishing upstream vs retryable issues
    asset_failures: list[AssetFailureRecord] = Field(default_factory=list)

    voteup_count: int = 0
    comment_count: int = 0
    created_time: datetime | None = None
    updated_time: datetime | None = None
    fetched_at: datetime = Field(default_factory=utc_now)
    raw_metadata: dict[str, Any] = Field(default_factory=dict)

    @staticmethod
    def build_uid(article_type: ArticleType, source_id: str) -> str:
        return f"{article_type.value}_{source_id}"
