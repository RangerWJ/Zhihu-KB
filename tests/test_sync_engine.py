"""Integration tests for `SyncEngine`: initial checkpointing, early-stop, cross-collection dedup, and asset repair."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from zhihu_kb.config import Settings
from zhihu_kb.models.article import ArticleRecord, ArticleType, AssetFailureCategory, AuthorInfo
from zhihu_kb.models.collection import AccountInfo, CollectionInfo
from zhihu_kb.scraper.parser import ParsedCollectionItem
from zhihu_kb.scraper.sync_engine import SyncEngine
from zhihu_kb.scraper.zhihu_client import CollectionItemsPage, ZhihuRiskControlError
from zhihu_kb.storage.asset_downloader import AssetDownloader
from zhihu_kb.storage.resource_store import ResourceStore

_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc`\x00\x00"
    b"\x00\x02\x00\x01H\xaf\xa4q\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _parsed_item(
    source_id: str,
    *,
    title: str | None = None,
    img_url: str | None = None,
    question_id: str | None = None,
    topics: list[str] | None = None,
) -> ParsedCollectionItem:
    body = f"<p>正文内容 {source_id}</p>"
    if img_url:
        body += f'<figure><img src="data:image/svg+xml;utf8,<svg/>" data-original="{img_url}" /></figure>'
    art = ArticleRecord(
        uid=f"answer_{source_id}",
        source_id=source_id,
        article_type=ArticleType.ANSWER,
        title=title or f"问题 {source_id}",
        author=AuthorInfo(name="知乎答主"),
        source_url=f"https://www.zhihu.com/question/{question_id or source_id}/answer/{source_id}",
        content_html=body,
        topics=topics or [],
    )
    return ParsedCollectionItem(
        article=art,
        collected_at=datetime(2026, 1, 1, tzinfo=timezone.utc),
        question_id=question_id or source_id,
        needs_detail_fetch=False,
    )


class FakeZhihuDataSource:
    def __init__(self, collections: list[CollectionInfo], items_by_col: dict[str, list[ParsedCollectionItem]]) -> None:
        self.collections = collections
        self.items_by_col = items_by_col
        self.page_calls: list[tuple[str, int]] = []
        self.fail_on_call: tuple[str, int] | None = None
        self.topics_by_qid: dict[str, list[str]] = {}

    async def get_current_account(self) -> AccountInfo:
        return AccountInfo(id="me1", url_token="test-user", name="测试用户")

    async def list_collections(self, url_token: str, *, include_following: bool = False) -> list[CollectionInfo]:
        _ = (url_token, include_following)
        return list(self.collections)

    async def fetch_collection_items_page(
        self,
        collection_id: str,
        *,
        offset: int,
        limit: int = 20,
    ) -> CollectionItemsPage:
        self.page_calls.append((collection_id, offset))
        if self.fail_on_call == (collection_id, offset):
            raise ZhihuRiskControlError("模拟知乎风控验证")
        all_items = self.items_by_col.get(collection_id, [])
        chunk = all_items[offset : offset + limit]
        next_offset = offset + len(chunk)
        is_end = next_offset >= len(all_items)
        return CollectionItemsPage(items=chunk, is_end=is_end, next_offset=next_offset, total_hint=len(all_items))

    async def fetch_article_detail_html(self, article_type: ArticleType, source_id: str) -> tuple[str, list[str]]:
        _ = (article_type, source_id)
        return "", []

    async def fetch_question_topics(self, question_id: str) -> list[str]:
        return self.topics_by_qid.get(question_id, ["系统设计"])


def _make_settings(tmp_path: Path, *, page_size: int = 4, early_stop: int = 3) -> Settings:
    return Settings(
        project_root=tmp_path,
        zhihu_request_delay_min=0.0,
        zhihu_request_delay_max=0.0,
        zhihu_page_size=page_size,
        zhihu_early_stop_consecutive=early_stop,
        zhihu_download_images=True,
        zhihu_fetch_question_topics=True,
    )


@pytest.mark.asyncio
async def test_initial_resume_incremental_early_stop_and_cross_collection_dedup(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, page_size=3, early_stop=3)
    store = ResourceStore(settings.resource_dir)

    col_a = CollectionInfo(collection_id="100", title="AI工程", item_count=6)
    col_b = CollectionInfo(collection_id="200", title="精选合集", item_count=2)

    img_1 = "https://pic1.zhimg.com/v2-pic1.png"
    items_a = [_parsed_item(str(i), img_url=img_1 if i == 1 else None) for i in range(1, 7)]
    # Collection B shares answer_1 and adds answer_99
    items_b = [_parsed_item("1", img_url=img_1), _parsed_item("99")]

    def _mock_img_handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == img_1:
            return httpx.Response(200, content=_TINY_PNG, headers={"content-type": "image/png"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_img_handler)) as mock_http:
        downloader = AssetDownloader(client=mock_http)
        fake_source = FakeZhihuDataSource([col_a, col_b], {"100": items_a, "200": items_b})

        # 1) Simulate risk block on page 2 (offset=3) of col_a during first sync
        fake_source.fail_on_call = ("100", 3)
        engine = SyncEngine(settings, store, fake_source, asset_downloader=downloader)
        summary_1 = await engine.sync_all()

        assert summary_1.risk_blocked is True
        assert summary_1.total_new_articles == 3
        state_a = store.sync_state.collections["100"]
        assert state_a.initial_sync_completed is False
        assert state_a.resume_offset == 3
        assert state_a.last_status == "risk_blocked"
        # Verify localized PNG image exists & local_html was rewritten
        art_1 = store.get_article("answer_1")
        assert art_1 is not None
        assert len(art_1.assets) == 1
        local_rel = next(iter(art_1.assets.values()))
        assert (store.article_dir("answer_1") / local_rel).exists()
        assert f"./{local_rel}" in art_1.local_html
        assert art_1.topics == ["系统设计"]

        # 2) Resume sync after risk clears: picks up cleanly at offset=3 for col_a, then syncs col_b
        fake_source.fail_on_call = None
        fake_source.page_calls.clear()
        summary_2 = await engine.sync_all()

        assert summary_2.risk_blocked is False
        # col_a resumed from offset=3 (did NOT refetch offset=0!)
        assert ("100", 3) in fake_source.page_calls
        assert ("100", 0) not in fake_source.page_calls
        assert store.sync_state.collections["100"].initial_sync_completed is True
        assert store.sync_state.collections["100"].resume_offset == 0

        # col_b reused answer_1 without re-downloading and downloaded only answer_99
        col_b_report = [r for r in summary_2.collections_synced if r.collection_id == "200"][0]
        assert col_b_report.reused_existing_articles == 1
        assert col_b_report.new_articles_downloaded == 1
        assert set(store.registry.articles["answer_1"].collections) == {"100", "200"}

        # 3) Incremental update on col_a:
        #    - Add 2 new items ("101", "102") at top
        #    - Simulate user deleting old item "6" on Zhihu
        #    - Expect early-stop after 3 consecutive known items ("1", "2", "3") so offset=6 is NEVER fetched!
        fake_source.items_by_col["100"] = [
            _parsed_item("101"),
            _parsed_item("102"),
            _parsed_item("1"),
            _parsed_item("2"),
            _parsed_item("3"),
            _parsed_item("4"),
            _parsed_item("5"),
            # "6" deleted remotely on Zhihu
        ]
        fake_source.page_calls.clear()
        summary_3 = await engine.sync_all(collection_ids=["100"])

        rep_inc = summary_3.collections_synced[0]
        assert rep_inc.mode == "incremental"
        assert rep_inc.stopped_early is True
        assert rep_inc.new_articles_downloaded == 2
        # Only offset=0 (items 101,102,1) and offset=3 (items 2,3 -> hits 3rd consecutive known!) were fetched
        assert fake_source.page_calls == [("100", 0), ("100", 3)]

        idx_a = store.get_collection_index("100")
        assert idx_a is not None
        # New items prepended in exact top-down order, and remotely deleted "answer_6" is STILL archived locally!
        assert [i.uid for i in idx_a.items] == [
            "answer_101",
            "answer_102",
            "answer_1",
            "answer_2",
            "answer_3",
            "answer_4",
            "answer_5",
            "answer_6",
        ]
        assert store.has_article("answer_6")


@pytest.mark.asyncio
async def test_repair_failed_assets_recovers_images(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    store = ResourceStore(settings.resource_dir)
    col = CollectionInfo(collection_id="300", title="图集", item_count=1)
    flaky_img = "https://pic3.zhimg.com/v2-flaky.png"
    should_succeed = {"ok": False}

    def _flaky_handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == flaky_img and should_succeed["ok"]:
            return httpx.Response(200, content=_TINY_PNG, headers={"content-type": "image/png"})
        return httpx.Response(503)

    async with httpx.AsyncClient(transport=httpx.MockTransport(_flaky_handler)) as mock_http:
        downloader = AssetDownloader(client=mock_http, max_retries=0)
        source = FakeZhihuDataSource([col], {"300": [_parsed_item("77", img_url=flaky_img)]})
        engine = SyncEngine(settings, store, source, asset_downloader=downloader)

        summary = await engine.sync_all()
        assert summary.total_images_failed == 1
        art = store.get_article("answer_77")
        assert art is not None
        assert art.failed_assets == [flaky_img]
        assert store.registry.articles["answer_77"].has_failed_assets is True

        # Now image host recovers
        should_succeed["ok"] = True
        report = await engine.repair_failed_assets()
        assert (report.articles_checked, report.images_recovered, report.remaining_retryable, report.remaining_permanent) == (1, 1, 0, 0)

        repaired = store.get_article("answer_77")
        assert repaired is not None
        assert repaired.failed_assets == []
        assert repaired.asset_failures == []
        assert flaky_img in repaired.assets
        assert f"./{repaired.assets[flaky_img]}" in repaired.local_html
        assert store.registry.articles["answer_77"].has_failed_assets is False


@pytest.mark.asyncio
async def test_fallback_download_and_upstream_failure_diagnosis(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    store = ResourceStore(settings.resource_dir)
    col = CollectionInfo(collection_id="400", title="诊断测试", item_count=1)

    fallback_src = "https://pic1.zhimg.com/50/v2-fallback_720w.jpg"
    dead_orig = "https://pica.zhimg.com/v2-dead_r.jpg"
    dead_src = "https://picx.zhimg.com/50/v2-dead_720w.jpg"
    html = (
        f'<figure><img src="{fallback_src}" '
        f'data-default-watermark-src="https://pic1.zhimg.com/50/v2-fallback~resize:720:q75_720w.jpg" /></figure>'
        f'<figure><img data-original="{dead_orig}" src="{dead_src}" /></figure>'
        f'<figure><img src="https://picx.zhimg.com/50/null_720w.jpg" data-original-token="null" data-rawwidth="0" data-rawheight="0" /></figure>'
    )
    art = ArticleRecord(
        uid="answer_88",
        source_id="88",
        article_type=ArticleType.ANSWER,
        title="混合图片诊断",
        author=AuthorInfo(name="作者"),
        source_url="https://www.zhihu.com/question/1/answer/88",
        content_html=html,
    )
    item = ParsedCollectionItem(article=art, collected_at=datetime(2026, 1, 1, tzinfo=timezone.utc))

    def _handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == fallback_src:
            return httpx.Response(200, content=_TINY_PNG, headers={"content-type": "image/png"})
        return httpx.Response(404, content=b'{"error":"not found"}', headers={"content-type": "application/json"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as mock_http:
        downloader = AssetDownloader(client=mock_http, max_retries=0)
        source = FakeZhihuDataSource([col], {"400": [item]})
        engine = SyncEngine(settings, store, source, asset_downloader=downloader)

        summary = await engine.sync_all()
        assert summary.total_images_downloaded == 1
        assert summary.total_images_failed == 2

        saved = store.get_article("answer_88")
        assert saved is not None
        assert fallback_src in saved.assets
        by_cat = {f.category: f for f in saved.asset_failures}
        assert AssetFailureCategory.UPSTREAM_NOT_FOUND in by_cat
        assert by_cat[AssetFailureCategory.UPSTREAM_NOT_FOUND].retryable is False
        assert by_cat[AssetFailureCategory.UPSTREAM_NOT_FOUND].tried_urls == [dead_orig, dead_src]
        assert AssetFailureCategory.UPSTREAM_PLACEHOLDER in by_cat
        assert by_cat[AssetFailureCategory.UPSTREAM_PLACEHOLDER].retryable is False
        assert store.registry.articles["answer_88"].retryable_failed_asset_count == 0
        assert store.registry.articles["answer_88"].failed_asset_count == 2
