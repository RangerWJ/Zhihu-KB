"""Incremental, resumable, append-only Zhihu collection sync engine (Scheme A1)."""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from zhihu_kb.config import Settings
from zhihu_kb.models.article import ArticleRecord, AssetFailureCategory, AssetFailureRecord, utc_now
from zhihu_kb.models.collection import CollectionInfo
from zhihu_kb.scraper.parser import ParsedCollectionItem
from zhihu_kb.scraper.zhihu_client import ZhihuDataSource, ZhihuRiskControlError
from zhihu_kb.storage.asset_downloader import AssetDownloader
from zhihu_kb.storage.html_processor import extract_image_candidates, process_zhihu_html
from zhihu_kb.storage.resource_store import ResourceStore


@dataclass
class ArticleRepairDetail:
    uid: str
    title: str
    source_url: str
    recovered_count: int = 0
    failures: list[AssetFailureRecord] = field(default_factory=list)


@dataclass
class AssetRepairReport:
    articles_checked: int = 0
    images_recovered: int = 0
    remaining_retryable: int = 0
    remaining_permanent: int = 0
    category_counts: dict[str, int] = field(default_factory=dict)
    details: list[ArticleRepairDetail] = field(default_factory=list)


@dataclass
class CollectionSyncReport:
    collection_id: str
    title: str
    mode: str  # "initial" | "resume_initial" | "incremental"
    new_articles_downloaded: int = 0
    reused_existing_articles: int = 0
    new_collection_links: int = 0
    images_downloaded: int = 0
    images_failed: int = 0
    pages_fetched: int = 0
    stopped_early: bool = False
    status: str = "completed"
    error_message: str = ""


@dataclass
class SyncSummary:
    account_name: str = ""
    collections_synced: list[CollectionSyncReport] = field(default_factory=list)
    total_new_articles: int = 0
    total_reused_articles: int = 0
    total_images_downloaded: int = 0
    total_images_failed: int = 0
    interrupted: bool = False
    risk_blocked: bool = False


ProgressCallback = Callable[[str], None]


class SyncEngine:
    """Coordinates incremental collection sync into Scheme A1 `ResourceStore`."""

    def __init__(
        self,
        settings: Settings,
        store: ResourceStore,
        client: ZhihuDataSource,
        asset_downloader: AssetDownloader | None = None,
        on_progress: ProgressCallback | None = None,
    ) -> None:
        self.settings = settings
        self.store = store
        self.client = client
        self.asset_downloader = asset_downloader or AssetDownloader(
            timeout_seconds=settings.zhihu_image_timeout_seconds,
            concurrency=settings.zhihu_image_concurrency,
        )
        self.on_progress = on_progress

    def _emit(self, message: str) -> None:
        if self.on_progress:
            self.on_progress(message)

    async def _jitter_sleep(self) -> None:
        d_min = self.settings.zhihu_request_delay_min
        d_max = max(d_min, self.settings.zhihu_request_delay_max)
        if d_max > 0:
            await asyncio.sleep(random.uniform(d_min, d_max))

    async def sync_all(
        self,
        *,
        collection_ids: list[str] | None = None,
        include_following: bool = False,
        force_full: bool = False,
    ) -> SyncSummary:
        """Discover collections for the authenticated account and sync them incrementally."""
        account = await self.client.get_current_account()
        summary = SyncSummary(account_name=account.name or account.url_token)
        self._emit(f"已验证知乎账号：{summary.account_name} (@{account.url_token})")

        collections = await self.client.list_collections(
            account.url_token,
            include_following=include_following,
        )
        if collection_ids:
            wanted = {str(cid).strip() for cid in collection_ids}
            collections = [c for c in collections if c.collection_id in wanted]

        self._emit(f"共发现 {len(collections)} 个待同步收藏夹。")

        for idx, col in enumerate(collections, start=1):
            self._emit(f"[{idx}/{len(collections)}] 开始同步收藏夹：{col.title} (ID: {col.collection_id})")
            report = await self.sync_collection(col, force_full=force_full)
            summary.collections_synced.append(report)
            summary.total_new_articles += report.new_articles_downloaded
            summary.total_reused_articles += report.reused_existing_articles
            summary.total_images_downloaded += report.images_downloaded
            summary.total_images_failed += report.images_failed

            if report.status == "risk_blocked":
                summary.risk_blocked = True
                self._emit("检测到知乎安全验证/限流，已立即停止后续收藏夹同步并保留全部断点进度。")
                break
            if report.status == "interrupted":
                summary.interrupted = True
                break

        return summary

    async def sync_collection(
        self,
        collection: CollectionInfo,
        *,
        force_full: bool = False,
    ) -> CollectionSyncReport:
        """Sync one collection using initial-checkpointing + N-consecutive early-stop."""
        self.store.ensure_collection(collection)
        state = self.store.get_collection_sync_state(collection.collection_id, title=collection.title)

        if force_full:
            mode = "initial"
            start_offset = 0
            enable_early_stop = False
        elif not state.initial_sync_completed:
            mode = "resume_initial" if state.resume_offset > 0 else "initial"
            start_offset = state.resume_offset
            enable_early_stop = False
        else:
            mode = "incremental"
            start_offset = 0
            enable_early_stop = True

        report = CollectionSyncReport(
            collection_id=collection.collection_id,
            title=collection.title,
            mode=mode,
        )

        # Combine sync_state known_uids and persisted index.json items for absolute safety
        col_index = self.store.get_collection_index(collection.collection_id)
        known_in_collection: set[str] = set(state.known_uids)
        if col_index:
            known_in_collection.update(item.uid for item in col_index.items)

        state.last_sync_started_at = utc_now()
        state.last_status = "in_progress"
        state.last_error = ""
        self.store.save_sync_state()

        offset = start_offset
        consecutive_known = 0
        incremental_buffer: list[tuple[ArticleRecord, datetime | None]] = []

        try:
            while True:
                page = await self.client.fetch_collection_items_page(
                    collection.collection_id,
                    offset=offset,
                    limit=self.settings.zhihu_page_size,
                )
                report.pages_fetched += 1

                if not page.items:
                    if not enable_early_stop:
                        state.initial_sync_completed = True
                        state.resume_offset = 0
                    break

                page_batch: list[tuple[ArticleRecord, datetime | None]] = []

                for parsed in page.items:
                    uid = parsed.article.uid
                    if enable_early_stop and uid in known_in_collection:
                        consecutive_known += 1
                        if consecutive_known >= self.settings.zhihu_early_stop_consecutive:
                            report.stopped_early = True
                            break
                        continue

                    # Reset consecutive hit counter whenever we encounter an unindexed item
                    consecutive_known = 0
                    article, was_downloaded, img_ok, img_fail = await self._materialize_article(parsed)
                    if was_downloaded:
                        report.new_articles_downloaded += 1
                    else:
                        report.reused_existing_articles += 1
                    report.images_downloaded += img_ok
                    report.images_failed += img_fail

                    pair = (article, parsed.collected_at)
                    if enable_early_stop:
                        incremental_buffer.append(pair)
                    else:
                        page_batch.append(pair)
                    known_in_collection.add(uid)

                # During initial/resumed full sync, persist page-by-page immediately with checkpoint
                if not enable_early_stop:
                    if page_batch:
                        added = self.store.record_collection_items(collection, page_batch, prepend=False)
                        report.new_collection_links += added
                    offset = page.next_offset
                    state.resume_offset = offset
                    self.store.save_sync_state()
                else:
                    offset = page.next_offset

                if report.stopped_early or page.is_end:
                    if not enable_early_stop:
                        state.initial_sync_completed = True
                        state.resume_offset = 0
                    break

                await self._jitter_sleep()

            state.last_status = "completed"
            state.last_sync_finished_at = utc_now()
            report.status = "completed"

        except ZhihuRiskControlError as exc:
            state.last_status = "risk_blocked"
            state.last_error = str(exc)
            report.status = "risk_blocked"
            report.error_message = str(exc)
        except (KeyboardInterrupt, asyncio.CancelledError):
            state.last_status = "interrupted"
            state.last_error = "用户手动中断同步"
            report.status = "interrupted"
            report.error_message = state.last_error
        except Exception as exc:  # noqa: BLE001
            state.last_status = "failed"
            state.last_error = str(exc)
            report.status = "failed"
            report.error_message = str(exc)
        finally:
            # Always flush incremental buffer in exact top-down newest-first order, even on interrupt
            if incremental_buffer:
                added = self.store.record_collection_items(collection, incremental_buffer, prepend=True)
                report.new_collection_links += added
            self.store.save_sync_state()

        self._emit(
            f"  完成 [{collection.title}] ({report.mode})："
            f"新增归档 {report.new_articles_downloaded} 篇，"
            f"复用已有 {report.reused_existing_articles} 篇，"
            f"图片成功 {report.images_downloaded} / 失败 {report.images_failed}"
            + ("（触发安全早停）" if report.stopped_early else "")
        )
        return report

    async def _materialize_article(
        self,
        parsed: ParsedCollectionItem,
    ) -> tuple[ArticleRecord, bool, int, int]:
        """Ensure canonical article exists in `resource/_articles/<uid>/`.

        Returns:
            (article_record, was_newly_downloaded, images_downloaded, images_failed)
        """
        uid = parsed.article.uid
        existing = self.store.get_article(uid)
        if existing is not None:
            # Cross-collection deduplication: never re-download already archived articles
            return existing, False, 0, 0

        article = parsed.article

        # Fetch full HTML detail only if the collection item payload was truncated/empty
        if parsed.needs_detail_fetch:
            detail_html, detail_topics = await self.client.fetch_article_detail_html(
                article.article_type,
                article.source_id,
            )
            if detail_html:
                article.content_html = detail_html
            if detail_topics:
                article.topics = list(dict.fromkeys([*article.topics, *detail_topics]))

        # Optionally enrich native Zhihu question topics
        if (
            self.settings.zhihu_fetch_question_topics
            and parsed.question_id
            and not article.topics
        ):
            q_topics = await self.client.fetch_question_topics(parsed.question_id)
            if q_topics:
                article.topics = list(dict.fromkeys([*article.topics, *q_topics]))

        # Localize images into `resource/_articles/<uid>/assets/` using ordered fallback candidates
        assets_map: dict[str, str] = {}
        failed_urls: list[str] = []
        asset_failures: list[AssetFailureRecord] = []
        img_downloaded = 0

        if self.settings.zhihu_download_images and article.content_html:
            groups = extract_image_candidates(article.content_html)
            if groups:
                art_dir = self.store.article_dir(article.uid)
                dl_result = await self.asset_downloader.download_groups(groups, art_dir)
                assets_map = dl_result.assets_map
                failed_urls = dl_result.failed_urls
                asset_failures = dl_result.failures
                img_downloaded = dl_result.downloaded_count

        processed = process_zhihu_html(article.content_html, assets_map=assets_map)
        article.assets = assets_map
        article.failed_assets = failed_urls
        article.asset_failures = asset_failures
        article.local_html = processed.local_html
        article.content_markdown = processed.markdown

        self.store.save_article(article, overwrite=True)
        return article, True, img_downloaded, len(failed_urls)

    async def repair_failed_assets(self, *, include_permanent: bool = False) -> AssetRepairReport:
        """Re-extract ordered fallback candidates from original HTML and repair failed images.

        Returns a structured `AssetRepairReport` classifying remaining failures into objective
        upstream issues (`upstream_placeholder`, `upstream_not_found`) vs retryable issues.
        """
        report = AssetRepairReport()

        for uid, entry in list(self.store.registry.articles.items()):
            if not entry.has_failed_assets:
                continue
            article = self.store.get_article(uid)
            if article is None or (not article.failed_assets and not article.asset_failures):
                continue

            report.articles_checked += 1
            art_dir = self.store.article_dir(uid)

            # Index already-classified permanent failures so we don't re-hit confirmed 404s unless forced
            existing_permanent: dict[str, AssetFailureRecord] = {
                f.url: f for f in article.asset_failures if not f.retryable
            }

            groups = extract_image_candidates(article.content_html)
            groups_to_try = []
            kept_failures: list[AssetFailureRecord] = []

            for group in groups:
                # Skip groups already resolved in `article.assets`
                if any(cand in article.assets for cand in group.candidates):
                    continue
                if (
                    not include_permanent
                    and not group.is_upstream_placeholder
                    and group.canonical_url in existing_permanent
                ):
                    kept_failures.append(existing_permanent[group.canonical_url])
                    continue
                groups_to_try.append(group)

            recovered_here = 0
            if groups_to_try:
                dl_result = await self.asset_downloader.download_groups(groups_to_try, art_dir)
                if dl_result.assets_map:
                    article.assets.update(dl_result.assets_map)
                    recovered_here = dl_result.downloaded_count + dl_result.reused_count
                kept_failures.extend(dl_result.failures)

            article.asset_failures = kept_failures
            article.failed_assets = [f.url for f in kept_failures]

            processed = process_zhihu_html(article.content_html, assets_map=article.assets)
            article.local_html = processed.local_html
            article.content_markdown = processed.markdown
            self.store.save_article(article, overwrite=True)

            report.images_recovered += recovered_here
            for failure in kept_failures:
                cat = failure.category.value
                report.category_counts[cat] = report.category_counts.get(cat, 0) + 1
                if failure.retryable:
                    report.remaining_retryable += 1
                else:
                    report.remaining_permanent += 1

            report.details.append(
                ArticleRepairDetail(
                    uid=article.uid,
                    title=article.title,
                    source_url=article.source_url,
                    recovered_count=recovered_here,
                    failures=kept_failures,
                )
            )

        return report
