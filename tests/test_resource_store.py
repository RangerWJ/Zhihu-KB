"""Tests for Scheme A1 `ResourceStore` behavior."""

from datetime import datetime, timezone
from pathlib import Path

from zhihu_kb.models.article import ArticleRecord, ArticleType, AuthorInfo
from zhihu_kb.models.collection import CollectionInfo
from zhihu_kb.storage.resource_store import ResourceStore, sanitize_collection_dirname


def _make_article(uid_num: str, title: str, topics: list[str] | None = None) -> ArticleRecord:
    return ArticleRecord(
        uid=f"answer_{uid_num}",
        source_id=uid_num,
        article_type=ArticleType.ANSWER,
        title=title,
        author=AuthorInfo(name="作者甲"),
        source_url=f"https://www.zhihu.com/question/1/answer/{uid_num}",
        content_html=f"<p>{title}</p>",
        local_html=f"<p>{title}</p>",
        content_markdown=title,
        topics=topics or ["通用"],
    )


def test_sanitize_collection_dirname_handles_windows_edge_cases() -> None:
    assert sanitize_collection_dirname('AI / 工程: "精选"*?', "1001") == "AI_工程_精选_1001"
    assert sanitize_collection_dirname("CON", "1002") == "collection_1002"
    assert sanitize_collection_dirname("   ...  ", "1003") == "collection_1003"


def test_scheme_a1_storage_dedup_rename_and_append_only(tmp_path: Path) -> None:
    store = ResourceStore(tmp_path / "resource")

    col = CollectionInfo(collection_id="500", title="机器学习", item_count=2)
    a1 = _make_article("1", "文章一", ["机器学习"])
    a2 = _make_article("2", "文章二", ["深度学习"])

    assert store.save_article(a1) is True
    assert store.save_article(a1) is False  # Already archived, not overwritten
    assert store.save_article(a2) is True

    added = store.record_collection_items(
        col,
        [(a1, datetime(2025, 1, 2, tzinfo=timezone.utc)), (a2, datetime(2025, 1, 1, tzinfo=timezone.utc))],
        prepend=False,
    )
    assert added == 2

    # Verify files on disk
    assert (tmp_path / "resource" / "_articles" / "answer_1" / "article.json").exists()
    assert (tmp_path / "resource" / "_articles" / "answer_1" / "article.md").exists()
    old_col_dir = tmp_path / "resource" / "机器学习_500"
    assert (old_col_dir / "index.json").exists()

    # Prepend a new incremental article on top while retaining old items
    a3 = _make_article("3", "文章三（新增）", ["LLM"])
    store.save_article(a3)
    added_inc = store.record_collection_items(
        col,
        [(a3, datetime(2025, 1, 5, tzinfo=timezone.utc))],
        prepend=True,
    )
    assert added_inc == 1

    idx = store.get_collection_index("500")
    assert idx is not None
    assert [item.uid for item in idx.items] == ["answer_3", "answer_1", "answer_2"]
    assert idx.items[0].article_json == "../_articles/answer_3/article.json"

    # Rename collection on Zhihu: directory renames smoothly without touching `_articles/`
    renamed_col = CollectionInfo(collection_id="500", title="人工智能与大模型", item_count=3)
    new_dir = store.ensure_collection(renamed_col)
    assert new_dir.name == "人工智能与大模型_500"
    assert not old_col_dir.exists()
    assert (new_dir / "index.json").exists()
    idx_after_rename = store.get_collection_index("500")
    assert idx_after_rename is not None
    assert len(idx_after_rename.items) == 3

    # Reload from disk to ensure persistence integrity
    reloaded = ResourceStore(tmp_path / "resource")
    assert reloaded.has_article("answer_1")
    assert reloaded.registry.collections["500"].dir_name == "人工智能与大模型_500"
    assert "500" in reloaded.registry.articles["answer_1"].collections
