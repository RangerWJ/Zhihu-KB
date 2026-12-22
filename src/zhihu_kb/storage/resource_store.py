"""Scheme A1 local storage manager for `zhihu/resource/`.

Layout:
    resource/
    ├── _registry.json               # Global article & collection registry
    ├── _sync_state.json             # Per-collection incremental sync checkpoint
    ├── _articles/
    │   └── <uid>/
    │       ├── article.json         # Full canonical article record
    │       ├── article.md           # Clean readable Markdown
    │       └── assets/              # Localized article images
    └── <safe_title>_<collection_id>/
        └── index.json               # Per-collection query table (ID, title, topics, paths)
"""

from __future__ import annotations

import json
import os
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from zhihu_kb.models.article import ArticleRecord, utc_now
from zhihu_kb.models.collection import (
    CollectionIndex,
    CollectionIndexItem,
    CollectionInfo,
    CollectionSyncState,
    GlobalRegistry,
    RegistryArticleEntry,
    RegistryCollectionEntry,
    SyncStateStore,
)
from zhihu_kb.storage.html_processor import render_article_markdown

_WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
}
_ILLEGAL_PATH_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_WHITESPACE_RUN = re.compile(r"\s+")


def sanitize_collection_dirname(title: str, collection_id: str, max_title_len: int = 60) -> str:
    """Generate a cross-platform safe, human-readable directory name anchored by `collection_id`."""
    cleaned = _ILLEGAL_PATH_CHARS.sub("_", title or "").strip(" ._")
    cleaned = _WHITESPACE_RUN.sub("_", cleaned)
    cleaned = re.sub(r"_+", "_", cleaned).strip("_")
    if not cleaned or cleaned.upper() in _WINDOWS_RESERVED_NAMES:
        cleaned = "collection"
    if len(cleaned) > max_title_len:
        cleaned = cleaned[:max_title_len].rstrip("_")
    safe_cid = re.sub(r"[^0-9A-Za-z_-]", "", str(collection_id)) or "unknown"
    return f"{cleaned}_{safe_cid}"


def _atomic_write_text(path: Path, content: str) -> None:
    """Write UTF-8 text atomically so interrupted runs never corrupt JSON or Markdown files."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, path)
    finally:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _dump_model_json(model: Any) -> str:
    return json.dumps(model.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"


class ResourceStore:
    """Manages Scheme A1 files under `zhihu/resource/` with append-only guarantees."""

    def __init__(self, resource_dir: Path) -> None:
        self.resource_dir = resource_dir
        self.articles_root = self.resource_dir / "_articles"
        self.registry_path = self.resource_dir / "_registry.json"
        self.sync_state_path = self.resource_dir / "_sync_state.json"

        self.resource_dir.mkdir(parents=True, exist_ok=True)
        self.articles_root.mkdir(parents=True, exist_ok=True)

        self._registry: GlobalRegistry = self._load_registry()
        self._sync_state: SyncStateStore = self._load_sync_state()

    # ------------------------------------------------------------------
    # Persistence loaders / savers
    # ------------------------------------------------------------------

    def _load_registry(self) -> GlobalRegistry:
        if self.registry_path.exists():
            raw = self.registry_path.read_text(encoding="utf-8")
            return GlobalRegistry.model_validate_json(raw)
        return GlobalRegistry()

    def save_registry(self) -> None:
        self._registry.updated_at = utc_now()
        _atomic_write_text(self.registry_path, _dump_model_json(self._registry))

    def _load_sync_state(self) -> SyncStateStore:
        if self.sync_state_path.exists():
            raw = self.sync_state_path.read_text(encoding="utf-8")
            return SyncStateStore.model_validate_json(raw)
        return SyncStateStore()

    def save_sync_state(self) -> None:
        self._sync_state.updated_at = utc_now()
        _atomic_write_text(self.sync_state_path, _dump_model_json(self._sync_state))

    @property
    def registry(self) -> GlobalRegistry:
        return self._registry

    @property
    def sync_state(self) -> SyncStateStore:
        return self._sync_state

    # ------------------------------------------------------------------
    # Article canonical storage (`resource/_articles/<uid>/`)
    # ------------------------------------------------------------------

    def article_dir(self, uid: str) -> Path:
        return self.articles_root / uid

    def has_article(self, uid: str) -> bool:
        return (self.article_dir(uid) / "article.json").exists()

    def get_article(self, uid: str) -> ArticleRecord | None:
        path = self.article_dir(uid) / "article.json"
        if not path.exists():
            return None
        return ArticleRecord.model_validate_json(path.read_text(encoding="utf-8"))

    def save_article(self, article: ArticleRecord, *, overwrite: bool = False) -> bool:
        """Persist a canonical article under `_articles/<uid>/`.

        Returns True if newly written or overwritten, False if already archived and skipped.
        """
        art_dir = self.article_dir(article.uid)
        json_path = art_dir / "article.json"
        md_path = art_dir / "article.md"

        already_exists = json_path.exists()
        if already_exists and not overwrite:
            # Ensure registry tracks this article even if rebuilt from disk
            self._ensure_registry_article(article)
            return False

        art_dir.mkdir(parents=True, exist_ok=True)
        _atomic_write_text(json_path, _dump_model_json(article))
        _atomic_write_text(md_path, render_article_markdown(article))
        self._ensure_registry_article(article)
        self.save_registry()
        return True

    def _ensure_registry_article(self, article: ArticleRecord) -> None:
        existing = self._registry.articles.get(article.uid)
        collections = existing.collections if existing else []
        first_seen = existing.first_seen_at if existing else article.fetched_at
        # Merge topics without duplicates while preserving order
        merged_topics = list(dict.fromkeys([*(existing.topics if existing else []), *article.topics]))
        failed_count = len(article.asset_failures) if article.asset_failures else len(article.failed_assets)
        retryable_count = (
            sum(1 for f in article.asset_failures if f.retryable)
            if article.asset_failures
            else len(article.failed_assets)
        )
        self._registry.articles[article.uid] = RegistryArticleEntry(
            uid=article.uid,
            source_id=article.source_id,
            article_type=article.article_type,
            title=article.title,
            author_name=article.author.name,
            rel_dir=f"_articles/{article.uid}",
            topics=merged_topics,
            collections=collections,
            first_seen_at=first_seen,
            updated_at=utc_now(),
            source_url=article.source_url,
            has_failed_assets=failed_count > 0,
            failed_asset_count=failed_count,
            retryable_failed_asset_count=retryable_count,
        )

    # ------------------------------------------------------------------
    # Collection view directory & query table (`resource/<dir>/index.json`)
    # ------------------------------------------------------------------

    def ensure_collection(self, collection: CollectionInfo) -> Path:
        """Create or transparently rename a collection directory when its Zhihu title changes."""
        cid = collection.collection_id
        desired_dir_name = sanitize_collection_dirname(collection.title, cid)
        existing_entry = self._registry.collections.get(cid)

        if existing_entry and existing_entry.dir_name != desired_dir_name:
            old_dir = self.resource_dir / existing_entry.dir_name
            new_dir = self.resource_dir / desired_dir_name
            if old_dir.exists() and not new_dir.exists():
                old_dir.rename(new_dir)
            existing_entry.dir_name = desired_dir_name

        col_dir = self.resource_dir / desired_dir_name
        col_dir.mkdir(parents=True, exist_ok=True)

        index_path = col_dir / "index.json"
        if index_path.exists():
            col_index = CollectionIndex.model_validate_json(index_path.read_text(encoding="utf-8"))
            col_index.collection = collection
            col_index.updated_at = utc_now()
            col_index.item_count = len(col_index.items)
        else:
            col_index = CollectionIndex(collection=collection, item_count=0, items=[])
        _atomic_write_text(index_path, _dump_model_json(col_index))

        local_count = col_index.item_count
        last_synced = existing_entry.last_synced_at if existing_entry else None
        self._registry.collections[cid] = RegistryCollectionEntry(
            collection_id=cid,
            title=collection.title,
            dir_name=desired_dir_name,
            is_public=collection.is_public,
            is_following=collection.is_following,
            remote_item_count=collection.item_count,
            local_item_count=local_count,
            url=collection.url,
            last_synced_at=last_synced,
        )

        # Keep sync state title & dir_name synchronized too
        state = self.get_collection_sync_state(cid, title=collection.title, dir_name=desired_dir_name)
        state.title = collection.title
        state.dir_name = desired_dir_name
        self.save_registry()
        self.save_sync_state()
        return col_dir

    def get_collection_index(self, collection_id: str) -> CollectionIndex | None:
        entry = self._registry.collections.get(collection_id)
        if not entry:
            return None
        index_path = self.resource_dir / entry.dir_name / "index.json"
        if not index_path.exists():
            return None
        return CollectionIndex.model_validate_json(index_path.read_text(encoding="utf-8"))

    def record_collection_items(
        self,
        collection: CollectionInfo,
        batch: list[tuple[ArticleRecord, datetime | None]],
        *,
        prepend: bool = False,
    ) -> int:
        """Record articles into `<collection_dir>/index.json` using append-only semantics.

        Previously archived entries in `index.json` are NEVER deleted even if removed on Zhihu.
        When `prepend=True` (incremental top-of-list sync), newly discovered items are placed
        at the top in newest-first order ahead of historical items.

        Returns the number of newly added collection index entries.
        """
        col_dir = self.ensure_collection(collection)
        index_path = col_dir / "index.json"
        col_index = CollectionIndex.model_validate_json(index_path.read_text(encoding="utf-8"))

        existing_by_uid: dict[str, CollectionIndexItem] = {item.uid: item for item in col_index.items}
        new_items: list[CollectionIndexItem] = []

        for article, collected_at in batch:
            self._ensure_registry_article(article)
            reg_art = self._registry.articles[article.uid]
            if collection.collection_id not in reg_art.collections:
                reg_art.collections.append(collection.collection_id)

            if article.uid in existing_by_uid:
                # Refresh topics/title if previously missing, without removing or duplicating
                existing_item = existing_by_uid[article.uid]
                if article.topics:
                    existing_item.topics = list(dict.fromkeys([*existing_item.topics, *article.topics]))
                continue

            entry = CollectionIndexItem(
                uid=article.uid,
                source_id=article.source_id,
                article_type=article.article_type,
                title=article.title,
                author=article.author.name,
                topics=list(article.topics),
                collected_at=collected_at,
                first_archived_at=article.fetched_at,
                article_dir=f"../_articles/{article.uid}",
                article_json=f"../_articles/{article.uid}/article.json",
                article_md=f"../_articles/{article.uid}/article.md",
                source_url=article.source_url,
            )
            existing_by_uid[article.uid] = entry
            new_items.append(entry)

        if new_items:
            if prepend:
                col_index.items = new_items + col_index.items
            else:
                col_index.items = col_index.items + new_items

        col_index.collection = collection
        col_index.item_count = len(col_index.items)
        col_index.updated_at = utc_now()
        _atomic_write_text(index_path, _dump_model_json(col_index))

        reg_col = self._registry.collections[collection.collection_id]
        reg_col.local_item_count = col_index.item_count
        reg_col.remote_item_count = collection.item_count
        reg_col.last_synced_at = utc_now()

        # Sync known_uids in sync_state
        state = self.get_collection_sync_state(collection.collection_id, title=collection.title, dir_name=reg_col.dir_name)
        known_set = set(state.known_uids)
        for item in new_items:
            if item.uid not in known_set:
                state.known_uids.append(item.uid)
                known_set.add(item.uid)

        self.save_registry()
        self.save_sync_state()
        return len(new_items)

    # ------------------------------------------------------------------
    # Sync state management (`resource/_sync_state.json`)
    # ------------------------------------------------------------------

    def get_collection_sync_state(
        self,
        collection_id: str,
        *,
        title: str = "",
        dir_name: str = "",
    ) -> CollectionSyncState:
        state = self._sync_state.collections.get(collection_id)
        if state is None:
            state = CollectionSyncState(
                collection_id=collection_id,
                title=title,
                dir_name=dir_name,
            )
            self._sync_state.collections[collection_id] = state
        return state

    # ------------------------------------------------------------------
    # Summary statistics for CLI & future UI
    # ------------------------------------------------------------------

    def get_stats(self) -> dict[str, Any]:
        total_assets = 0
        failed_asset_articles = 0
        retryable_asset_articles = 0
        permanent_failed_assets = 0
        retryable_failed_assets = 0
        for uid, entry in self._registry.articles.items():
            assets_dir = self.article_dir(uid) / "assets"
            if assets_dir.exists():
                total_assets += sum(1 for p in assets_dir.iterdir() if p.is_file())
            if entry.has_failed_assets:
                failed_asset_articles += 1
                total_f = entry.failed_asset_count or 1
                retry_f = entry.retryable_failed_asset_count
                # Legacy registry entries before `failed_asset_count` was recorded
                if entry.failed_asset_count == 0 and entry.has_failed_assets:
                    art = self.get_article(uid)
                    if art is not None:
                        total_f = len(art.asset_failures) if art.asset_failures else len(art.failed_assets)
                        retry_f = (
                            sum(1 for f in art.asset_failures if f.retryable)
                            if art.asset_failures
                            else len(art.failed_assets)
                        )
                retryable_failed_assets += retry_f
                permanent_failed_assets += max(0, total_f - retry_f)
                if retry_f > 0:
                    retryable_asset_articles += 1

        return {
            "total_collections": len(self._registry.collections),
            "total_unique_articles": len(self._registry.articles),
            "total_localized_images": total_assets,
            "articles_with_failed_assets": failed_asset_articles,
            "articles_with_retryable_assets": retryable_asset_articles,
            "retryable_failed_assets": retryable_failed_assets,
            "permanent_failed_assets": permanent_failed_assets,
            "collections": list(self._registry.collections.values()),
        }

    def list_asset_failure_articles(self) -> list[ArticleRecord]:
        """Return full `ArticleRecord`s for all archived articles that have failed assets."""
        results: list[ArticleRecord] = []
        for uid, entry in self._registry.articles.items():
            if not entry.has_failed_assets:
                continue
            art = self.get_article(uid)
            if art is not None and (art.failed_assets or art.asset_failures):
                results.append(art)
        return results
