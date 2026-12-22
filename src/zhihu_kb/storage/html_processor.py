"""Zhihu HTML processing: ordered image candidates, LaTeX math preservation, offline rewriting, and Markdown export."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, unquote, urlparse

from bs4 import BeautifulSoup, Tag
from markdownify import MarkdownConverter

from zhihu_kb.models.article import ArticleRecord

_MATH_TOKEN_PREFIX = "ZHIHUMATHTOKEN"
_NULL_IMAGE_PATH_RE = re.compile(r"/null(?:_[0-9a-zA-Z]+)?\.(?:jpg|jpeg|png|webp|gif|bmp)$", re.IGNORECASE)
_VALID_ORIGINAL_TOKEN_RE = re.compile(r"^v2-[0-9a-f]{16,}$", re.IGNORECASE)


@dataclass
class ImageCandidateGroup:
    """Ordered fallback download candidates for a single logical `<img>` element."""

    canonical_url: str
    candidates: list[str] = field(default_factory=list)
    is_upstream_placeholder: bool = False
    placeholder_reason: str = ""


@dataclass
class ProcessedHtml:
    """Output of processing raw Zhihu HTML."""

    image_urls: list[str] = field(default_factory=list)
    image_groups: list[ImageCandidateGroup] = field(default_factory=list)
    local_html: str = ""
    markdown: str = ""


def _normalize_url(url: str | None) -> str | None:
    if not url:
        return None
    cleaned = url.strip()
    if not cleaned or cleaned.startswith("data:"):
        return None
    if cleaned.startswith("//"):
        return f"https:{cleaned}"
    if cleaned.startswith("http://") or cleaned.startswith("https://"):
        return cleaned
    return None


def _is_math_img(tag: Tag) -> bool:
    classes = tag.get("class") or []
    if isinstance(classes, str):
        classes = classes.split()
    if "ztext-math" in classes or "ee_img" in classes:
        return True
    if tag.get("data-eeimg"):
        return True
    src = str(tag.get("src") or "")
    if "zhihu.com/equation" in src:
        return True
    return False


def _extract_math_tex(tag: Tag) -> str:
    """Extract raw TeX string from a Zhihu math <img> or <span> element."""
    for attr in ("data-tex", "eeimg", "alt"):
        val = tag.get(attr)
        if isinstance(val, str) and val.strip():
            return val.strip()
    src = str(tag.get("src") or "")
    if "zhihu.com/equation" in src:
        parsed = urlparse(src)
        tex_list = parse_qs(parsed.query).get("tex")
        if tex_list and tex_list[0].strip():
            return unquote(tex_list[0]).strip()
    return tag.get_text(strip=True)


def _is_null_placeholder_url(url: str) -> bool:
    return bool(_NULL_IMAGE_PATH_RE.search(urlparse(url).path))


def _synthesize_original_from_token(img: Tag, fallback_urls: list[str]) -> str | None:
    """When `data-original` is absent but a valid `data-original-token` exists, build the HD `_r.jpg` URL."""
    token = str(img.get("data-original-token") or "").strip()
    if not token or token.lower() == "null" or not _VALID_ORIGINAL_TOKEN_RE.match(token):
        return None
    for ref_url in fallback_urls:
        parsed = urlparse(ref_url)
        if parsed.netloc.endswith("zhimg.com"):
            return f"https://{parsed.netloc}/{token}_r.jpg"
    return None


def _extract_img_candidate_group(img: Tag) -> ImageCandidateGroup | None:
    """Build an ordered fallback candidate list for one Zhihu `<img>` tag.

    Priority order:
      1. `data-original` (full-resolution original)
      2. `data-actualsrc` (actual non-placeholder image)
      3. Synthesized HD URL from `data-original-token` (only if `data-original` absent & valid v2 token)
      4. `src` (rendered image URL — strictly prioritized BEFORE `data-default-watermark-src`)
      5. `data-default-watermark-src` (last resort only)
    """
    if _is_math_img(img):
        return None

    raw_original = _normalize_url(str(img.get("data-original") or ""))
    raw_actual = _normalize_url(str(img.get("data-actualsrc") or ""))
    raw_src = _normalize_url(str(img.get("src") or ""))
    raw_watermark = _normalize_url(str(img.get("data-default-watermark-src") or ""))

    ordered: list[str] = []

    def _add(u: str | None) -> None:
        if u and u not in ordered:
            ordered.append(u)

    _add(raw_original)
    _add(raw_actual)
    if not raw_original:
        _add(_synthesize_original_from_token(img, [u for u in (raw_actual, raw_src, raw_watermark) if u]))
    _add(raw_src)
    _add(raw_watermark)

    if not ordered:
        return None

    # Detect Zhihu's objective upstream broken null placeholder (`data-original-token="null"`, `null_720w.jpg`, 0x0)
    token_attr = str(img.get("data-original-token") or "").strip().lower()
    all_null_urls = all(_is_null_placeholder_url(u) for u in ordered)
    zero_dims = str(img.get("data-rawwidth") or "").strip() == "0" and str(img.get("data-rawheight") or "").strip() == "0"

    if all_null_urls or (token_attr == "null" and zero_dims):
        return ImageCandidateGroup(
            canonical_url=ordered[0],
            candidates=ordered,
            is_upstream_placeholder=True,
            placeholder_reason="知乎原文中的无效空图占位符（data-original-token=null / null_720w.jpg，0×0），源站客观不存在该图片",
        )

    # Filter out null placeholder URLs if real candidates exist alongside them
    valid_candidates = [u for u in ordered if not _is_null_placeholder_url(u)]
    if not valid_candidates:
        return ImageCandidateGroup(
            canonical_url=ordered[0],
            candidates=ordered,
            is_upstream_placeholder=True,
            placeholder_reason="知乎原文图片路径为 null 占位符，源站客观不存在该图片",
        )

    return ImageCandidateGroup(
        canonical_url=valid_candidates[0],
        candidates=valid_candidates,
        is_upstream_placeholder=False,
    )


def extract_image_candidates(html: str) -> list[ImageCandidateGroup]:
    """Extract deduplicated, ordered `ImageCandidateGroup`s from raw Zhihu HTML."""
    if not html:
        return []
    soup = BeautifulSoup(html, "lxml")
    body = soup.body if soup.body else soup

    # Mirror `process_zhihu_html` noscript deduplication so candidate lists match actual images
    for noscript in list(body.find_all("noscript")):
        parent = noscript.parent
        if isinstance(parent, Tag) and parent.find("img", recursive=False):
            noscript.decompose()
        else:
            noscript.unwrap()

    groups: list[ImageCandidateGroup] = []
    by_canonical: dict[str, ImageCandidateGroup] = {}

    for img in body.find_all("img"):
        group = _extract_img_candidate_group(img)
        if group is None:
            continue
        existing = by_canonical.get(group.canonical_url)
        if existing is not None:
            for cand in group.candidates:
                if cand not in existing.candidates:
                    existing.candidates.append(cand)
            continue
        by_canonical[group.canonical_url] = group
        groups.append(group)
    return groups


def extract_image_urls(html: str) -> list[str]:
    """Extract deduplicated primary downloadable image URLs (excluding upstream null placeholders)."""
    return [
        group.canonical_url
        for group in extract_image_candidates(html)
        if not group.is_upstream_placeholder
    ]


class _ZhihuMarkdownConverter(MarkdownConverter):
    """Customized MarkdownConverter preserving code languages, figures, and links cleanly."""

    def convert_pre(self, el: Tag, text: str, parent_tags: set[str] | None = None) -> str:  # type: ignore[override]
        code_tag = el.find("code")
        lang = ""
        raw_code = text
        if isinstance(code_tag, Tag):
            raw_code = code_tag.get_text()
            classes = code_tag.get("class") or []
            if isinstance(classes, str):
                classes = classes.split()
            for cls in classes:
                if cls.startswith("language-"):
                    lang = cls.removeprefix("language-").strip()
                    break
        raw_code = raw_code.strip("\n")
        return f"\n\n```{lang}\n{raw_code}\n```\n\n"

    def convert_figure(self, el: Tag, text: str, parent_tags: set[str] | None = None) -> str:  # type: ignore[override]
        cleaned = text.strip()
        return f"\n\n{cleaned}\n\n" if cleaned else ""

    def convert_figcaption(self, el: Tag, text: str, parent_tags: set[str] | None = None) -> str:  # type: ignore[override]
        cleaned = text.strip()
        return f"\n*{cleaned}*\n" if cleaned else ""


def process_zhihu_html(html: str, assets_map: dict[str, str] | None = None) -> ProcessedHtml:
    """Process raw Zhihu HTML into offline-ready HTML and clean Markdown.

    - Preserves LaTeX math as `<span class="ztext-math" data-tex="...">` in HTML
      and `$...$` / `$$...$$` in Markdown.
    - Matches any candidate URL of each `<img>` against `assets_map` and rewrites `src` to `./assets/<file>`.
    - Removes duplicate `<noscript>` blocks that mirror lazy-loaded images.
    """
    if not html:
        return ProcessedHtml()

    assets_map = assets_map or {}
    image_groups = extract_image_candidates(html)
    image_urls = [g.canonical_url for g in image_groups if not g.is_upstream_placeholder]

    soup = BeautifulSoup(html, "lxml")
    body = soup.body if soup.body else soup

    for noscript in list(body.find_all("noscript")):
        parent = noscript.parent
        if isinstance(parent, Tag) and parent.find("img", recursive=False):
            noscript.decompose()
        else:
            noscript.unwrap()

    for img in list(body.find_all("img")):
        if _is_math_img(img):
            tex = _extract_math_tex(img)
            span = soup.new_tag("span")
            span["class"] = "ztext-math"
            span["data-tex"] = tex
            span.string = tex
            img.replace_with(span)
            continue

        group = _extract_img_candidate_group(img)
        if group is None:
            continue

        matched_source = group.canonical_url
        local_rel: str | None = None
        for cand in group.candidates:
            if cand in assets_map:
                matched_source = cand
                local_rel = assets_map[cand]
                break

        img["data-source-url"] = matched_source
        if local_rel:
            normalized_rel = local_rel if local_rel.startswith("./") else f"./{local_rel}"
            img["src"] = normalized_rel
        else:
            img["src"] = matched_source

        for noisy_attr in ("data-original", "data-actualsrc", "data-default-watermark-src", "srcset"):
            if noisy_attr in img.attrs:
                del img.attrs[noisy_attr]

    local_html = "".join(str(child) for child in body.contents).strip()

    md_soup = BeautifulSoup(local_html, "lxml")
    md_body = md_soup.body if md_soup.body else md_soup
    math_tokens: dict[str, tuple[str, bool]] = {}

    for idx, span in enumerate(list(md_body.find_all("span", class_="ztext-math"))):
        tex = _extract_math_tex(span)
        if not tex:
            span.decompose()
            continue
        is_display = tex.endswith("\\\\") or "\n" in tex or "\\begin{" in tex
        clean_tex = tex[:-2].strip() if tex.endswith("\\\\") else tex
        token = f"{_MATH_TOKEN_PREFIX}{idx}END"
        math_tokens[token] = (clean_tex, is_display)
        span.replace_with(token)

    converter = _ZhihuMarkdownConverter(heading_style="ATX", bullets="-")
    markdown_body = converter.convert_soup(md_body)

    for token, (clean_tex, is_display) in math_tokens.items():
        replacement = f"\n\n$$\n{clean_tex}\n$$\n\n" if is_display else f"${clean_tex}$"
        markdown_body = markdown_body.replace(token, replacement)

    markdown_body = re.sub(r"\n{3,}", "\n\n", markdown_body).strip()

    return ProcessedHtml(
        image_urls=image_urls,
        image_groups=image_groups,
        local_html=local_html,
        markdown=markdown_body,
    )


def _yaml_escape(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{escaped}"'


def render_article_markdown(article: ArticleRecord) -> str:
    """Render the full `article.md` file with YAML frontmatter and readable body."""
    lines = [
        "---",
        f"uid: {_yaml_escape(article.uid)}",
        f"type: {_yaml_escape(article.article_type.value)}",
        f"title: {_yaml_escape(article.title)}",
        f"author: {_yaml_escape(article.author.name)}",
        f"source_url: {_yaml_escape(article.source_url)}",
        f"voteup_count: {article.voteup_count}",
        f"comment_count: {article.comment_count}",
    ]
    if article.created_time:
        lines.append(f"created_time: {_yaml_escape(article.created_time.isoformat())}")
    if article.updated_time:
        lines.append(f"updated_time: {_yaml_escape(article.updated_time.isoformat())}")
    lines.append(f"fetched_at: {_yaml_escape(article.fetched_at.isoformat())}")
    if article.topics:
        lines.append("topics:")
        for topic in article.topics:
            lines.append(f"  - {_yaml_escape(topic)}")
    else:
        lines.append("topics: []")
    lines.append("---")
    lines.append("")
    lines.append(f"# {article.title}")
    lines.append("")

    meta_parts = [f"作者：{article.author.name}"]
    if article.column_title:
        meta_parts.append(f"专栏：{article.column_title}")
    if article.voteup_count:
        meta_parts.append(f"赞同：{article.voteup_count}")
    if article.source_url:
        meta_parts.append(f"[原文链接]({article.source_url})")
    lines.append("> " + " | ".join(meta_parts))
    lines.append("")
    if article.content_markdown:
        lines.append(article.content_markdown)
    lines.append("")
    return "\n".join(lines)
