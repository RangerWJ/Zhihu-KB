"""Tests for DeepSeek Controlled 3-Layer Faceted Taxonomy Engine & `zhihu/topic/` tables."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest

from zhihu_kb.ai.deepseek_client import DeepSeekClient
from zhihu_kb.config import Settings
from zhihu_kb.models.article import ArticleRecord, ArticleType, AuthorInfo
from zhihu_kb.models.collection import CollectionInfo
from zhihu_kb.storage.resource_store import ResourceStore
from zhihu_kb.taxonomy.default_taxonomy import build_default_taxonomy
from zhihu_kb.taxonomy.engine import TaxonomyEngine, sample_article_text
from zhihu_kb.taxonomy.store import TopicStore


def _seed_articles(store: ResourceStore, count: int = 4) -> list[str]:
    col = CollectionInfo(collection_id="900", title="AI与思考", item_count=count)
    uids: list[str] = []
    for i in range(1, count + 1):
        art = ArticleRecord(
            uid=f"answer_{i}",
            source_id=str(i),
            article_type=ArticleType.ANSWER,
            title=f"大模型 Agent 实战第 {i} 篇",
            author=AuthorInfo(name="技术作者"),
            source_url=f"https://www.zhihu.com/question/{i}/answer/{i}",
            content_html=f"<p>探讨 LLM 与上下文工程的实战案例 {i}</p>",
            local_html=f"<p>探讨 LLM 与上下文工程的实战案例 {i}</p>",
            content_markdown=f"探讨 LLM 与上下文工程的实战案例 {i}",
        )
        store.save_article(art)
        store.record_collection_items(col, [(art, None)])
        uids.append(art.uid)
    return uids


def test_sample_article_text_head_middle_tail_bounds() -> None:
    short = "短文章正文"
    assert sample_article_text(short, max_chars=200) == short

    mega = "A" * 5000 + "MIDDLE_MARKER" + "B" * 5000 + "TAIL_END"
    sampled = sample_article_text(mega, max_chars=500)
    assert len(sampled) < 620
    assert sampled.startswith("AAA")
    assert "MIDDLE_MARKER" in sampled
    assert sampled.endswith("TAIL_END")


@pytest.mark.asyncio
async def test_closed_set_classification_synonym_folding_and_quarantine_promotion(tmp_path: Path) -> None:
    settings = Settings(project_root=tmp_path, deepseek_api_key="sk-test", taxonomy_min_cluster_size=3)
    res_store = ResourceStore(settings.resource_dir)
    topic_store = TopicStore(settings.topic_dir)
    _seed_articles(res_store, count=3)

    # Initialize default taxonomy (locked controlled vocabulary)
    tax = build_default_taxonomy(min_cluster_size=3)
    topic_store.save_taxonomy(tax)

    # Mock DeepSeek returning:
    # - a synonym ("大语言模型" -> folds to "LLM")
    # - a brand-new candidate tag ("上下文工程") across all 3 articles -> hits min_cluster_size=3 -> auto-promotes!
    # - an invalid hallucinated secondary domain -> safely ignored!
    def _mock_deepseek(request: httpx.Request) -> httpx.Response:
        _ = request
        payload = {
            "primary_domain_id": "ai-ml",
            "primary_subdomain_id": "llm-agent",
            "secondary_domain_id": "hallucinated-domain",
            "secondary_subdomain_id": "fake-sub",
            "tags": ["大语言模型", "Agent"],
            "proposed_new_tags": ["上下文工程"],
            "content_type": "实操指南",
            "depth": "进阶专题",
            "one_liner": "拆解大模型 Agent 中的上下文工程最佳实践。",
            "memory_hooks": ["上下文窗口管理", "工具调用压缩"],
        }
        return httpx.Response(
            200,
            json={
                "model": "deepseek-chat",
                "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}],
                "usage": {"prompt_tokens": 500, "completion_tokens": 120},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_mock_deepseek)) as mock_http:
        client = DeepSeekClient("sk-test", http_client=mock_http)
        engine = TaxonomyEngine(settings, res_store, topic_store, ai_client=client)

        report = await engine.classify_articles(concurrency=1)
        assert report.classified_now == 3
        assert report.failed_count == 0
        assert "上下文工程" in report.promoted_tags
        assert report.prompt_tokens == 1500

        # Verify synonym folded & hallucinated secondary domain rejected
        cls_index = topic_store.load_article_index()
        art1 = cls_index.articles["answer_1"]
        assert "LLM" in art1.tags
        assert "大语言模型" not in art1.tags
        assert art1.secondary_domain_id is None
        # Retroactive promotion upgraded answer_1 as well when rebuild_index_tables ran!
        assert "上下文工程" in art1.tags
        assert art1.candidate_tags == []

        # Verify lightweight files exist under `topic/domains/` and `topic/tags/` with zero full-text duplication
        domain_file = settings.topic_dir / "domains" / "ai-ml__llm-agent.json"
        tag_file = settings.topic_dir / "tags" / "LLM.json"
        assert domain_file.exists()
        assert tag_file.exists()
        tag_payload = json.loads(tag_file.read_text(encoding="utf-8"))
        assert tag_payload["item_count"] == 3
        assert "content_html" not in tag_payload["items"][0]
        assert tag_payload["items"][0]["resource_json"] == "../resource/_articles/answer_1/article.json"

        # Re-running classify skips already classified articles
        report_2 = await engine.classify_articles(concurrency=1)
        assert report_2.classified_now == 0
        assert report_2.skipped_existing == 3

        # Merge tag governance folds cleanly and updates synonym map
        updated = engine.merge_tags("上下文工程", "Prompt工程")
        assert updated == 3
        audit = engine.audit_taxonomy()
        assert audit.classified_articles == 3
        assert audit.unclassified_articles == 0
