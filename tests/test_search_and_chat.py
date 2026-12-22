"""Tests for SQLite FTS5 hybrid CJK search, isolated per-article conversations, and FastAPI endpoints."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from zhihu_kb.ai.deepseek_client import DeepSeekClient
from zhihu_kb.config import Settings
from zhihu_kb.models.article import ArticleRecord, ArticleType, AuthorInfo
from zhihu_kb.models.collection import CollectionInfo
from zhihu_kb.models.taxonomy import ArticleClassification, ContentType, ReadingDepth
from zhihu_kb.server.app import create_app
from zhihu_kb.storage.conversation_store import ConversationStore
from zhihu_kb.storage.resource_store import ResourceStore
from zhihu_kb.storage.search_index import SearchIndex
from zhihu_kb.taxonomy.default_taxonomy import build_default_taxonomy
from zhihu_kb.taxonomy.store import TopicStore


def _prepare_sample_kb(tmp_path: Path) -> Settings:
    settings = Settings(project_root=tmp_path, deepseek_api_key="sk-test")
    settings.ensure_runtime_dirs()

    res_store = ResourceStore(settings.resource_dir)
    topic_store = TopicStore(settings.topic_dir)
    topic_store.save_taxonomy(build_default_taxonomy())

    col = CollectionInfo(collection_id="101", title="硬核干货", item_count=2)

    a1 = ArticleRecord(
        uid="answer_1001",
        source_id="1001",
        article_type=ArticleType.ANSWER,
        title="如何直觉理解香农信息熵与交叉熵？",
        author=AuthorInfo(name="信息论研究员"),
        source_url="https://www.zhihu.com/question/1/answer/1001",
        content_html='<p>信息熵用比特衡量不确定性。<script>alert(1)</script><img src="./assets/pic1.png" /></p>',
        local_html='<p>信息熵用比特衡量不确定性。<script>alert(1)</script><img src="./assets/pic1.png" /></p>',
        content_markdown="信息熵用比特衡量不确定性，常用 Transformer 训练中的交叉熵损失函数。",
        voteup_count=5200,
    )
    a2 = ArticleRecord(
        uid="article_2002",
        source_id="2002",
        article_type=ArticleType.ARTICLE,
        title="便利店选址与单店盈利模型复盘",
        author=AuthorInfo(name="零售老兵"),
        source_url="https://zhuanlan.zhihu.com/p/2002",
        content_html="<p>高毛利鲜食决定便利店是否盈利。</p>",
        local_html="<p>高毛利鲜食决定便利店是否盈利。</p>",
        content_markdown="高毛利鲜食和租金占比决定便利店是否盈利。",
        voteup_count=1800,
    )

    res_store.save_article(a1)
    res_store.save_article(a2)
    # Place a local image for a1
    img_dir = res_store.article_dir("answer_1001") / "assets"
    img_dir.mkdir(parents=True, exist_ok=True)
    (img_dir / "pic1.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")

    res_store.record_collection_items(col, [(a1, None), (a2, None)])

    cls_idx = topic_store.load_article_index()
    cls_idx.articles["answer_1001"] = ArticleClassification(
        uid="answer_1001",
        title=a1.title,
        author=a1.author.name,
        primary_domain_id="science-math",
        primary_domain_name="自然科学与数学",
        primary_subdomain_id="math-stats",
        primary_subdomain_name="数学、概率与统计",
        tags=["信息论", "数学直觉"],
        content_type=ContentType.PRINCIPLE,
        depth=ReadingDepth.INTERMEDIATE,
        one_liner="通过编码长度直觉解释香农信息熵和交叉熵的本质。",
        memory_hooks=["香农编码", "猜硬币游戏", "KL散度"],
    )
    topic_store.save_article_index(cls_idx)
    topic_store.rebuild_index_tables()
    return settings


def test_cjk_hybrid_fts_search_and_memory_hooks(tmp_path: Path) -> None:
    settings = _prepare_sample_kb(tmp_path)
    res_store = ResourceStore(settings.resource_dir)
    topic_store = TopicStore(settings.topic_dir)
    idx = SearchIndex(settings.search_db_path)
    assert idx.rebuild(res_store, topic_store) == 2

    # 2-char Chinese search works cleanly via bigram FTS5
    r1 = idx.search(q="香农")
    assert r1.total == 1
    assert r1.items[0].uid == "answer_1001"

    # Nonlinear memory hook search finds article even though "猜硬币游戏" is NOT in body text!
    r2 = idx.search(q="猜硬币游戏")
    assert r2.total == 1
    assert r2.items[0].uid == "answer_1001"

    # Mixed English + Chinese query
    r3 = idx.search(q="Transformer 交叉熵")
    assert r3.total == 1
    assert r3.items[0].uid == "answer_1001"

    # Facet filtering
    r4 = idx.search(content_type="原理科普", depth="进阶专题")
    assert r4.total == 1
    assert r4.items[0].uid == "answer_1001"


def test_conversation_store_strict_single_article_isolation(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "conversations")
    s1 = store.create_session("answer_1001", "文章一")
    s2 = store.create_session("article_2002", "文章二")

    assert len(store.list_sessions("answer_1001")) == 1
    assert len(store.list_sessions("article_2002")) == 1
    # Session of article 1 does not exist under article 2
    assert store.get_session("article_2002", s1.session_id) is None

    # Even if someone manually copies a session file into another article folder, mismatch raises ValueError!
    tampered_path = tmp_path / "conversations" / "article_2002" / f"{s1.session_id}.json"
    tampered_path.write_text(
        (tmp_path / "conversations" / "answer_1001" / f"{s1.session_id}.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="隔离校验失败"):
        store.get_session("article_2002", s1.session_id)
    assert s2.article_uid == "article_2002"


def test_fastapi_reader_endpoints_sanitization_and_streaming_chat(tmp_path: Path) -> None:
    settings = _prepare_sample_kb(tmp_path)

    sse_body = (
        'data: {"choices":[{"delta":{"reasoning_content":"先梳理定义"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"信息熵衡量"}}]}\n\n'
        'data: {"choices":[{"delta":{"content":"系统的平均不确定度。"},"finish_reason":"stop"}],"usage":{"prompt_tokens":120,"completion_tokens":25}}\n\n'
        "data: [DONE]\n\n"
    ).encode("utf-8")

    def _mock_stream(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        # Verify strict single-article system prompt isolation
        sys_prompt = body["messages"][0]["content"]
        assert "answer_1001" in sys_prompt
        assert "便利店选址" not in sys_prompt
        return httpx.Response(200, content=sse_body, headers={"content-type": "text/event-stream"})

    mock_client = DeepSeekClient(
        "sk-test",
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(_mock_stream)),
    )
    app = create_app(settings, ai_client=mock_client)
    client = TestClient(app)

    # 1) Overview & Search
    ov = client.get("/api/overview").json()
    assert ov["stats"]["total_articles"] == 2
    assert ov["stats"]["classified_articles"] == 1

    # 2) Article detail strips <script> and rewrites ./assets/ to API endpoint
    detail = client.get("/api/articles/answer_1001").json()
    assert "<script>" not in detail["reader_html"]
    assert "/api/articles/answer_1001/assets/pic1.png" in detail["reader_html"]

    # 3) Local image asset served cleanly
    img_resp = client.get("/api/articles/answer_1001/assets/pic1.png")
    assert img_resp.status_code == 200
    assert img_resp.content.startswith(b"\x89PNG")

    # 4) Star toggle persists
    client.post("/api/articles/answer_1001/star", json={"starred": True})
    starred_list = client.get("/api/articles?starred=true").json()
    assert starred_list["total"] == 1

    # 5) Create isolated session + stream chat turn + verify persisted locally!
    sess = client.post("/api/articles/answer_1001/sessions", json={"title": "新对话"}).json()
    sid = sess["session_id"]

    with client.stream(
        "POST",
        f"/api/articles/answer_1001/sessions/{sid}/chat",
        json={"message": "用一句话解释信息熵", "quote": "信息熵用比特衡量不确定性"},
    ) as stream_resp:
        assert stream_resp.status_code == 200
        raw_sse = "".join(stream_resp.iter_text())

    assert "event: reasoning" in raw_sse
    assert "event: delta" in raw_sse
    assert "event: done" in raw_sse

    # Reload session and confirm conversation saved locally & isolated to answer_1001
    reloaded = client.get(f"/api/articles/answer_1001/sessions/{sid}").json()
    assert len(reloaded["messages"]) == 2
    assert reloaded["messages"][0]["quote"] == "信息熵用比特衡量不确定性"
    assert reloaded["messages"][1]["content"] == "信息熵衡量系统的平均不确定度。"
    assert reloaded["messages"][1]["reasoning_content"] == "先梳理定义"
    assert reloaded["title"] == "用一句话解释信息熵"

    # Article 2002 cannot see article 1001's session
    other_sessions = client.get("/api/articles/article_2002/sessions").json()
    assert other_sessions["sessions"] == []
