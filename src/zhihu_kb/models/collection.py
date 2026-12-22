"""Models for Zhihu collections, per-collection query tables, registry, and sync state."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from zhihu_kb.models.article import ArticleType, utc_now


class AccountInfo(BaseModel):
    id: str = ""
    url_token: str
    name: str = ""
    headline: str = ""
    avatar_url: str = ""
    verified_at: datetime = Field(default_factory=utc_now)


class CollectionInfo(BaseModel):
    collection_id: str
    title: str
    description: str = ""
    is_public: bool = True
    item_count: int = 0
    follower_count: int = 0
    creator_name: str = ""
    creator_url_token: str = ""
    is_following: bool = False
    url: str = ""
    created_time: datetime | None = None
    updated_time: datetime | None = None


class CollectionIndexItem(BaseModel):
    """Lightweight query-table entry stored in `resource/<collection_dir>/index.json`."""

    uid: str
    source_id: str
    article_type: ArticleType
    title: str
    author: str = ""
    topics: list[str] = Field(default_factory=list)
    collected_at: datetime | None = None
    first_archived_at: datetime = Field(default_factory=utc_now)
    article_dir: str
    article_json: str
    article_md: str
    source_url: str = ""


class CollectionIndex(BaseModel):
    """Per-collection query table (`resource/<collection_dir>/index.json`)."""

    schema_version: int = 1
    collection: CollectionInfo
    updated_at: datetime = Field(default_factory=utc_now)
    item_count: int = 0
    items: list[CollectionIndexItem] = Field(default_factory=list)


class RegistryArticleEntry(BaseModel):
    uid: str
    source_id: str
    article_type: ArticleType
    title: str
    author_name: str = ""
    rel_dir: str
    topics: list[str] = Field(default_factory=list)
    collections: list[str] = Field(default_factory=list)
    first_seen_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    source_url: str = ""
    has_failed_assets: bool = False
    failed_asset_count: int = 0
    retryable_failed_asset_count: int = 0


class RegistryCollectionEntry(BaseModel):
    collection_id: str
    title: str
    dir_name: str
    is_public: bool = True
    is_following: bool = False
    remote_item_count: int = 0
    local_item_count: int = 0
    url: str = ""
    last_synced_at: datetime | None = None


class GlobalRegistry(BaseModel):
    """Global deduplication and lookup manifest (`resource/_registry.json`)."""

    schema_version: int = 1
    updated_at: datetime = Field(default_factory=utc_now)
    articles: dict[str, RegistryArticleEntry] = Field(default_factory=dict)
    collections: dict[str, RegistryCollectionEntry] = Field(default_factory=dict)


class CollectionSyncState(BaseModel):
    """Incremental sync & resumable checkpoint state for a single collection."""

    collection_id: str
    title: str = ""
    dir_name: str = ""
    initial_sync_completed: bool = False
    resume_offset: int = 0
    known_uids: list[str] = Field(default_factory=list)
    last_sync_started_at: datetime | None = None
    last_sync_finished_at: datetime | None = None
    last_status: Literal["never", "in_progress", "completed", "interrupted", "risk_blocked", "failed"] = "never"
    last_error: str = ""


class SyncStateStore(BaseModel):
    """Persistent checkpoint store (`resource/_sync_state.json`)."""

    schema_version: int = 1
    updated_at: datetime = Field(default_factory=utc_now)
    collections: dict[str, CollectionSyncState] = Field(default_factory=dict)
