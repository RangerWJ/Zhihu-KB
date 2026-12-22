"""Tests for Zhihu HTML processing, LaTeX math preservation, and Markdown rendering."""

from zhihu_kb.models.article import ArticleRecord, ArticleType, AuthorInfo
from zhihu_kb.storage.html_processor import (
    extract_image_candidates,
    extract_image_urls,
    process_zhihu_html,
    render_article_markdown,
)


def test_extract_image_urls_prefers_original_and_skips_placeholders_and_math() -> None:
    html = """
    <p>Intro text</p>
    <figure>
      <noscript><img src="https://pic1.zhimg.com/v2-aaa_b.jpg" /></noscript>
      <img src="data:image/svg+xml;utf8,<svg></svg>"
           data-actualsrc="https://pic1.zhimg.com/v2-aaa_b.jpg"
           data-original="https://pic1.zhimg.com/v2-aaa_r.jpg" />
    </figure>
    <p>Inline math:
      <img class="ztext-math" data-eeimg="1"
           src="https://www.zhihu.com/equation?tex=E%3Dmc%5E2"
           alt="E=mc^2" />
    </p>
    <img data-actualsrc="//pic2.zhimg.com/v2-bbb.png" src="data:image/svg+xml;utf8,<svg/>" />
    """
    urls = extract_image_urls(html)
    assert "https://pic1.zhimg.com/v2-aaa_r.jpg" in urls
    assert "https://pic2.zhimg.com/v2-bbb.png" in urls
    assert all("equation?tex=" not in u for u in urls)
    assert all(not u.startswith("data:") for u in urls)


def test_process_zhihu_html_rewrites_local_assets_and_preserves_math_and_code() -> None:
    raw_html = """
    <h2>核心公式</h2>
    <p>质能方程 <img class="ztext-math" data-eeimg="1" src="https://www.zhihu.com/equation?tex=E%3Dmc%5E2" alt="E=mc^2" /> 很重要。</p>
    <p><img class="ztext-math" data-eeimg="1" alt="a_1 + b_2 = c_3\\\\" /></p>
    <figure>
      <noscript><img src="https://pic1.zhimg.com/v2-aaa_r.jpg" /></noscript>
      <img src="data:image/svg+xml;utf8,<svg/>" data-original="https://pic1.zhimg.com/v2-aaa_r.jpg" />
      <figcaption>图 1：架构示意</figcaption>
    </figure>
    <pre><code class="language-python">def hello():
    return "world"
</code></pre>
    """
    assets_map = {"https://pic1.zhimg.com/v2-aaa_r.jpg": "assets/abc123.jpg"}
    processed = process_zhihu_html(raw_html, assets_map=assets_map)

    # Duplicate noscript image is removed, img src points to local relative asset
    assert processed.local_html.count("./assets/abc123.jpg") == 1
    assert 'data-source-url="https://pic1.zhimg.com/v2-aaa_r.jpg"' in processed.local_html
    assert '<span class="ztext-math" data-tex="E=mc^2">' in processed.local_html

    # Markdown preserves inline & display math without escaping underscores/backslashes
    assert "$E=mc^2$" in processed.markdown
    assert "$$\na_1 + b_2 = c_3\n$$" in processed.markdown
    assert "![](./assets/abc123.jpg)" in processed.markdown
    assert "```python\ndef hello():" in processed.markdown


def test_render_article_markdown_frontmatter() -> None:
    article = ArticleRecord(
        uid="answer_42",
        source_id="42",
        article_type=ArticleType.ANSWER,
        title='如何理解 "信息熵"？',
        author=AuthorInfo(name="香农"),
        source_url="https://www.zhihu.com/question/1/answer/42",
        content_markdown="信息熵衡量不确定性。",
        topics=["信息论", "数学"],
        voteup_count=999,
    )
    md = render_article_markdown(article)
    assert 'uid: "answer_42"' in md
    assert 'title: "如何理解 \\"信息熵\\"？"' in md
    assert "  - \"信息论\"" in md
    assert "# 如何理解 \"信息熵\"？" in md
    assert "信息熵衡量不确定性。" in md


def test_candidate_priority_src_over_watermark_and_null_placeholder_detection() -> None:
    html = """
    <figure>
      <img src="https://pic1.zhimg.com/50/v2-11111111111111111111111111111111_720w.jpg?source=demo"
           data-original-token="v2-22222222222222222222222222222222"
           data-default-watermark-src="https://pic1.zhimg.com/50/v2-11111111111111111111111111111111~resize:720:q75_720w.jpg?source=demo" />
    </figure>
    <figure>
      <img src="https://picx.zhimg.com/50/null_720w.jpg?source=demo"
           data-original-token="null"
           data-rawwidth="0"
           data-rawheight="0"
           width="0" />
    </figure>
    """
    groups = extract_image_candidates(html)
    assert len(groups) == 2

    real_group = groups[0]
    assert real_group.is_upstream_placeholder is False
    # Synthesized HD token URL first, then clean `src`, and watermark strictly last
    assert real_group.candidates[0] == "https://pic1.zhimg.com/v2-22222222222222222222222222222222_r.jpg"
    assert real_group.candidates[1] == "https://pic1.zhimg.com/50/v2-11111111111111111111111111111111_720w.jpg?source=demo"
    assert real_group.candidates[-1].endswith("~resize:720:q75_720w.jpg?source=demo")

    null_group = groups[1]
    assert null_group.is_upstream_placeholder is True

    # Fallback rewriting: if `src` succeeded (even if HD token URL was not in map), local_html still rewrites!
    processed = process_zhihu_html(
        html,
        assets_map={real_group.candidates[1]: "assets/fallback_ok.jpg"},
    )
    assert "./assets/fallback_ok.jpg" in processed.local_html

