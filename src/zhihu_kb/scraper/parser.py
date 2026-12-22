"""Normalize raw Zhihu API JSON payloads into strongly typed domain models."""

from __future__ import annotations

import html as html_lib
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from zhihu_kb.models.article import ArticleRecord, ArticleType, AuthorInfo, QuestionInfo
from zhihu_kb.models.collection import AccountInfo, CollectionInfo


@dataclass
class ParsedCollectionItem:
    article: ArticleRecord
    collected_at: datetime | None = None
    question_id: str | None = None
    needs_detail_fetch: bool = False


def _from_unix_ts(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        ts = float(value)
        if ts <= 0:
            return None
        # Handle millisecond timestamps if ever returned
        if ts > 1e12:
            ts /= 1000.0
        return datetime.fromtimestamp(ts, tz=timezone.utc)
    except (TypeError, ValueError, OSError):
        return None


def _parse_author(raw_author: Any) -> AuthorInfo:
    if not isinstance(raw_author, dict):
        return AuthorInfo()
    url_token = str(raw_author.get("url_token") or "")
    profile_url = f"https://www.zhihu.com/people/{url_token}" if url_token else ""
    return AuthorInfo(
        id=str(raw_author.get("id") or ""),
        name=str(raw_author.get("name") or "匿名用户"),
        url_token=url_token,
        headline=str(raw_author.get("headline") or ""),
        avatar_url=str(raw_author.get("avatar_url") or ""),
        profile_url=profile_url,
    )


def extract_topics_from_payload(raw_topics: Any) -> list[str]:
    """Extract deduplicated topic names from Zhihu topic lists or `/topics` API responses."""
    if isinstance(raw_topics, dict):
        raw_topics = raw_topics.get("data") or raw_topics.get("topics") or []
    if not isinstance(raw_topics, list):
        return []
    names: list[str] = []
    seen: set[str] = set()
    for item in raw_topics:
        if isinstance(item, str):
            name = item.strip()
        elif isinstance(item, dict):
            name = str(item.get("name") or item.get("title") or "").strip()
        else:
            name = ""
        if name and name not in seen:
            seen.add(name)
            names.append(name)
    return names


def parse_account_info(payload: dict[str, Any]) -> AccountInfo:
    return AccountInfo(
        id=str(payload.get("id") or ""),
        url_token=str(payload.get("url_token") or ""),
        name=str(payload.get("name") or ""),
        headline=str(payload.get("headline") or ""),
        avatar_url=str(payload.get("avatar_url") or ""),
    )


def parse_collection_info(payload: dict[str, Any], *, is_following: bool = False) -> CollectionInfo:
    cid = str(payload.get("id") or "")
    creator = payload.get("creator") if isinstance(payload.get("creator"), dict) else {}
    return CollectionInfo(
        collection_id=cid,
        title=str(payload.get("title") or f"收藏夹_{cid}").strip(),
        description=str(payload.get("description") or "").strip(),
        is_public=bool(payload.get("is_public", True)),
        item_count=int(payload.get("item_count") or payload.get("answer_count") or 0),
        follower_count=int(payload.get("follower_count") or 0),
        creator_name=str(creator.get("name") or ""),
        creator_url_token=str(creator.get("url_token") or ""),
        is_following=is_following,
        url=f"https://www.zhihu.com/collection/{cid}" if cid else "",
        created_time=_from_unix_ts(payload.get("created_time")),
        updated_time=_from_unix_ts(payload.get("updated_time")),
    )


def _build_pin_html_and_title(content_obj: dict[str, Any], source_id: str) -> tuple[str, str]:
    """Convert Zhihu Pin structured `content` segments into semantic HTML and a clean title."""
    blocks = content_obj.get("content")
    parts: list[str] = []
    first_text = ""

    if isinstance(blocks, list):
        for seg in blocks:
            if not isinstance(seg, dict):
                continue
            seg_type = seg.get("type")
            if seg_type == "text":
                raw_text = str(seg.get("content") or "").strip()
                if raw_text:
                    if not first_text:
                        first_text = raw_text
                    parts.append(f"<p>{raw_text}</p>")
            elif seg_type == "image":
                img_url = str(seg.get("original_url") or seg.get("url") or "").strip()
                if img_url:
                    escaped = html_lib.escape(img_url, quote=True)
                    parts.append(f'<figure><img src="{escaped}" data-original="{escaped}" /></figure>')
            elif seg_type == "link":
                link_url = str(seg.get("url") or "").strip()
                link_title = str(seg.get("title") or link_url).strip()
                if link_url:
                    parts.append(
                        f'<p><a href="{html_lib.escape(link_url, quote=True)}">'
                        f"{html_lib.escape(link_title)}</a></p>"
                    )
            elif seg_type == "quote":
                quote_text = str(seg.get("content") or "").strip()
                if quote_text:
                    parts.append(f"<blockquote>{html_lib.escape(quote_text)}</blockquote>")
    elif isinstance(blocks, str) and blocks.strip():
        first_text = blocks.strip()
        parts.append(blocks.strip())

    # Include reposted origin pin if present
    origin_pin = content_obj.get("origin_pin")
    if isinstance(origin_pin, dict):
        origin_author = _parse_author(origin_pin.get("author")).name
        origin_html, _ = _build_pin_html_and_title(origin_pin, str(origin_pin.get("id") or ""))
        if origin_html:
            parts.append(f"<blockquote><p><strong>转发 @{html_lib.escape(origin_author)}</strong></p>{origin_html}</blockquote>")

    # Derive clean plain title
    clean_line = first_text.replace("<br>", " ").replace("<br/>", " ")
    # Strip basic inline tags for title readability
    import re
    clean_line = re.sub(r"<[^>]+>", "", clean_line).strip()
    if clean_line:
        title = clean_line[:60] + ("…" if len(clean_line) > 60 else "")
    else:
        title = f"知乎想法 #{source_id}"

    return "\n".join(parts), title


def _build_zvideo_html(content_obj: dict[str, Any]) -> str:
    parts: list[str] = []
    image_url = str(content_obj.get("image_url") or "").strip()
    if image_url:
        escaped = html_lib.escape(image_url, quote=True)
        parts.append(f'<figure><img src="{escaped}" data-original="{escaped}" /></figure>')
    desc = str(content_obj.get("description") or "").strip()
    if desc:
        parts.append(f"<p>{html_lib.escape(desc)}</p>")
    return "\n".join(parts)


def parse_collection_item(raw_item: dict[str, Any]) -> ParsedCollectionItem | None:
    """Parse one item from `/api/v4/collections/{id}/items` into a `ParsedCollectionItem`."""
    if not isinstance(raw_item, dict):
        return None

    collected_at = _from_unix_ts(raw_item.get("created") or raw_item.get("created_time"))
    content_obj = raw_item.get("content") if isinstance(raw_item.get("content"), dict) else raw_item
    if not isinstance(content_obj, dict):
        return None

    raw_id = content_obj.get("id")
    if raw_id is None or str(raw_id).strip() == "":
        return None
    source_id = str(raw_id)

    raw_type = str(content_obj.get("type") or "").lower().strip()
    try:
        article_type = ArticleType(raw_type)
    except ValueError:
        article_type = ArticleType.UNKNOWN

    author = _parse_author(content_obj.get("author"))
    voteup_count = int(content_obj.get("voteup_count") or content_obj.get("like_count") or 0)
    comment_count = int(content_obj.get("comment_count") or 0)
    created_time = _from_unix_ts(content_obj.get("created_time") or content_obj.get("created"))
    updated_time = _from_unix_ts(content_obj.get("updated_time") or content_obj.get("updated"))
    excerpt = str(content_obj.get("excerpt") or content_obj.get("excerpt_title") or "").strip()

    question: QuestionInfo | None = None
    question_id: str | None = None
    column_title: str | None = None
    topics: list[str] = []
    content_html = ""
    title = ""
    source_url = ""
    needs_detail_fetch = False
    raw_metadata: dict[str, Any] = {}

    if article_type == ArticleType.ANSWER:
        q_raw = content_obj.get("question") if isinstance(content_obj.get("question"), dict) else {}
        question_id = str(q_raw.get("id") or "") or None
        q_title = str(q_raw.get("title") or content_obj.get("title") or f"知乎回答 #{source_id}").strip()
        q_url = f"https://www.zhihu.com/question/{question_id}" if question_id else ""
        if question_id:
            question = QuestionInfo(
                id=question_id,
                title=q_title,
                url=q_url,
                created_time=_from_unix_ts(q_raw.get("created")),
                updated_time=_from_unix_ts(q_raw.get("updated_time")),
            )
            source_url = f"https://www.zhihu.com/question/{question_id}/answer/{source_id}"
        else:
            source_url = f"https://www.zhihu.com/answer/{source_id}"
        title = q_title
        content_html = str(content_obj.get("content") or "")
        topics = extract_topics_from_payload(q_raw.get("topics") or content_obj.get("topics"))
        needs_detail_fetch = not bool(content_html.strip())

    elif article_type == ArticleType.ARTICLE:
        title = str(content_obj.get("title") or f"知乎专栏文章 #{source_id}").strip()
        source_url = f"https://zhuanlan.zhihu.com/p/{source_id}"
        col_raw = content_obj.get("column")
        if isinstance(col_raw, dict) and col_raw.get("title"):
            column_title = str(col_raw["title"]).strip()
        # Preserve article header banner image if present and not already inside content HTML
        banner_url = str(content_obj.get("image_url") or content_obj.get("title_image") or "").strip()
        body_html = str(content_obj.get("content") or "")
        if banner_url and banner_url not in body_html:
            escaped_banner = html_lib.escape(banner_url, quote=True)
            content_html = f'<figure><img src="{escaped_banner}" data-original="{escaped_banner}" /></figure>\n{body_html}'
        else:
            content_html = body_html
        topics = extract_topics_from_payload(content_obj.get("topics"))
        needs_detail_fetch = not bool(body_html.strip())

    elif article_type == ArticleType.PIN:
        content_html, title = _build_pin_html_and_title(content_obj, source_id)
        source_url = f"https://www.zhihu.com/pin/{source_id}"
        topics = extract_topics_from_payload(content_obj.get("topics"))

    elif article_type == ArticleType.ZVIDEO:
        title = str(content_obj.get("title") or f"知乎视频 #{source_id}").strip()
        source_url = f"https://www.zhihu.com/zvideo/{source_id}"
        content_html = _build_zvideo_html(content_obj)
        topics = extract_topics_from_payload(content_obj.get("topics"))
        if isinstance(content_obj.get("video"), dict):
            raw_metadata["video_duration"] = content_obj["video"].get("duration")

    else:
        title = str(content_obj.get("title") or f"知乎内容 #{source_id}").strip()
        source_url = str(content_obj.get("url") or "")
        content_html = str(content_obj.get("content") or excerpt)

    uid = ArticleRecord.build_uid(article_type, source_id)
    article = ArticleRecord(
        uid=uid,
        source_id=source_id,
        article_type=article_type,
        title=title,
        author=author,
        question=question,
        column_title=column_title,
        source_url=source_url,
        excerpt=excerpt,
        content_html=content_html,
        topics=topics,
        voteup_count=voteup_count,
        comment_count=comment_count,
        created_time=created_time,
        updated_time=updated_time,
        raw_metadata=raw_metadata,
    )

    return ParsedCollectionItem(
        article=article,
        collected_at=collected_at,
        question_id=question_id,
        needs_detail_fetch=needs_detail_fetch,
    )
