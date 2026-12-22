"""Tests for Zhihu API payload parsing across answer, article, pin, and zvideo types."""

from zhihu_kb.models.article import ArticleType
from zhihu_kb.scraper.parser import parse_collection_info, parse_collection_item


def test_parse_collection_info() -> None:
    raw = {
        "id": 987654,
        "title": "深度思考",
        "description": "高质量长文",
        "is_public": False,
        "item_count": 128,
        "creator": {"name": "Alice", "url_token": "alice"},
        "created_time": 1700000000,
    }
    col = parse_collection_info(raw)
    assert col.collection_id == "987654"
    assert col.title == "深度思考"
    assert col.is_public is False
    assert col.item_count == 128
    assert col.url == "https://www.zhihu.com/collection/987654"


def test_parse_answer_and_article_and_pin() -> None:
    raw_answer = {
        "created": 1710000000,
        "content": {
            "id": 111,
            "type": "answer",
            "content": "<p>Answer body</p>",
            "voteup_count": 200,
            "comment_count": 15,
            "author": {"id": "u1", "name": "Bob", "url_token": "bob"},
            "question": {
                "id": 222,
                "title": "什么是好的系统设计？",
                "topics": [{"name": "软件工程"}, {"name": "架构设计"}],
            },
        },
    }
    parsed_ans = parse_collection_item(raw_answer)
    assert parsed_ans is not None
    assert parsed_ans.article.uid == "answer_111"
    assert parsed_ans.article.article_type == ArticleType.ANSWER
    assert parsed_ans.article.title == "什么是好的系统设计？"
    assert parsed_ans.article.source_url == "https://www.zhihu.com/question/222/answer/111"
    assert parsed_ans.article.topics == ["软件工程", "架构设计"]
    assert parsed_ans.question_id == "222"
    assert parsed_ans.needs_detail_fetch is False

    raw_article = {
        "created": 1710000500,
        "content": {
            "id": 333,
            "type": "article",
            "title": "Transformer 深入解析",
            "content": "",
            "image_url": "https://pic1.zhimg.com/cover.jpg",
            "column": {"title": "AI 前沿"},
            "author": {"name": "Carol", "url_token": "carol"},
            "topics": [{"name": "深度学习"}],
        },
    }
    parsed_art = parse_collection_item(raw_article)
    assert parsed_art is not None
    assert parsed_art.article.uid == "article_333"
    assert parsed_art.article.column_title == "AI 前沿"
    assert parsed_art.article.source_url == "https://zhuanlan.zhihu.com/p/333"
    assert "cover.jpg" in parsed_art.article.content_html
    assert parsed_art.needs_detail_fetch is True

    raw_pin = {
        "created": 1710000900,
        "content": {
            "id": 444,
            "type": "pin",
            "author": {"name": "Dave"},
            "content": [
                {"type": "text", "content": "一条值得收藏的想法笔记"},
                {"type": "image", "original_url": "https://pic2.zhimg.com/pin.jpg"},
                {"type": "link", "url": "https://example.com", "title": "参考资料"},
            ],
        },
    }
    parsed_pin = parse_collection_item(raw_pin)
    assert parsed_pin is not None
    assert parsed_pin.article.uid == "pin_444"
    assert parsed_pin.article.title == "一条值得收藏的想法笔记"
    assert "https://pic2.zhimg.com/pin.jpg" in parsed_pin.article.content_html
    assert "https://example.com" in parsed_pin.article.content_html


def test_parse_invalid_item_returns_none() -> None:
    assert parse_collection_item({}) is None
    assert parse_collection_item({"content": {"type": "answer"}}) is None
