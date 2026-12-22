"""Dual-strategy Zhihu data fetcher (same-origin API fetch + page-navigation interception fallback)."""

from __future__ import annotations

import asyncio
import json
import random
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlencode

from playwright.async_api import Page, Response

from zhihu_kb.models.article import ArticleType
from zhihu_kb.models.collection import AccountInfo, CollectionInfo
from zhihu_kb.scraper.browser import fetch_logged_in_account
from zhihu_kb.scraper.parser import (
    ParsedCollectionItem,
    extract_topics_from_payload,
    parse_collection_info,
    parse_collection_item,
)


class ZhihuScraperError(Exception):
    """Base error for Zhihu scraping operations."""


class ZhihuAuthError(ZhihuScraperError):
    """Raised when the local browser session is not authenticated with Zhihu."""


class ZhihuRiskControlError(ZhihuScraperError):
    """Raised when Zhihu presents a security verification / anti-bot challenge.

    The scraper strictly pauses rather than attempting to bypass verification.
    """


class ZhihuApiError(ZhihuScraperError):
    """Raised on unexpected HTTP or schema errors from Zhihu endpoints."""


@dataclass
class CollectionItemsPage:
    items: list[ParsedCollectionItem] = field(default_factory=list)
    is_end: bool = True
    next_offset: int = 0
    total_hint: int | None = None


class ZhihuDataSource(Protocol):
    """Abstract interface used by `SyncEngine` (enables deterministic testing)."""

    async def get_current_account(self) -> AccountInfo: ...

    async def list_collections(
        self,
        url_token: str,
        *,
        include_following: bool = False,
    ) -> list[CollectionInfo]: ...

    async def fetch_collection_items_page(
        self,
        collection_id: str,
        *,
        offset: int,
        limit: int = 20,
    ) -> CollectionItemsPage: ...

    async def fetch_article_detail_html(
        self,
        article_type: ArticleType,
        source_id: str,
    ) -> tuple[str, list[str]]: ...

    async def fetch_question_topics(self, question_id: str) -> list[str]: ...


def _is_risk_control_url(url: str) -> bool:
    lowered = (url or "").lower()
    return "/account/unhuman" in lowered or "unhuman" in lowered or "captcha" in lowered


def _check_error_payload(status: int, payload: Any, url: str) -> str | None:
    """Inspect an HTTP response from Zhihu.

    Returns:
        None if OK;
        "fallback" if Zhihu rejected unsigned fetch (`40352`) and page navigation should be used;
        Raises ZhihuAuthError / ZhihuRiskControlError / ZhihuApiError otherwise.
    """
    if _is_risk_control_url(url):
        raise ZhihuRiskControlError("知乎触发了安全验证页面，已安全暂停同步。请在浏览器完成验证后重试 `zhihu sync`。")

    err_obj = payload.get("error") if isinstance(payload, dict) else None
    err_code = err_obj.get("code") if isinstance(err_obj, dict) else None
    err_msg = str(err_obj.get("message") or "") if isinstance(err_obj, dict) else ""
    err_redirect = str(err_obj.get("redirect") or "") if isinstance(err_obj, dict) else ""

    if status == 401 or err_code in (100000, 401):
        raise ZhihuAuthError("知乎登录态已失效，请先运行 `zhihu login` 重新登录。")

    if _is_risk_control_url(err_redirect) or err_code == 40362 or "安全验证" in err_msg or "异常流量" in err_msg:
        raise ZhihuRiskControlError(
            f"知乎触发风控/安全验证（code={err_code}，{err_msg}）。已保存断点进度，请稍后或手动在浏览器打开知乎完成验证后继续 `zhihu sync`。"
        )

    if status == 403 or err_code == 40352:
        # Often indicates `x-zse-96` signature required on raw fetch -> use real page navigation fallback
        return "fallback"

    if status == 429:
        raise ZhihuRiskControlError("知乎提示请求过于频繁（HTTP 429），已保存断点进度，请稍后重试 `zhihu sync`。")

    if status < 200 or status >= 300:
        raise ZhihuApiError(f"请求知乎接口失败（HTTP {status}，code={err_code}，msg={err_msg}）：{url}")

    return None


class PlaywrightZhihuClient:
    """Authenticated Zhihu fetcher built on top of a live Playwright Page."""

    def __init__(
        self,
        page: Page,
        *,
        delay_min: float = 1.5,
        delay_max: float = 3.2,
    ) -> None:
        self.page = page
        self.delay_min = max(0.0, delay_min)
        self.delay_max = max(self.delay_min, delay_max)
        self._topic_cache: dict[str, list[str]] = {}
        self._force_page_mode: bool = False

    async def _jitter_sleep(self) -> None:
        if self.delay_max > 0:
            await asyncio.sleep(random.uniform(self.delay_min, self.delay_max))

    async def _ensure_zhihu_origin(self) -> None:
        if not (self.page.url or "").startswith("https://www.zhihu.com"):
            await self.page.goto("https://www.zhihu.com/", wait_until="domcontentloaded", timeout=35_000)
        if _is_risk_control_url(self.page.url):
            raise ZhihuRiskControlError("当前页面处于知乎安全验证页，请先人工完成验证后再运行 `zhihu sync`。")

    async def _same_origin_get_json(self, path_and_query: str) -> tuple[int, Any, str]:
        await self._ensure_zhihu_origin()
        result: dict[str, Any] = await self.page.evaluate(
            """async (url) => {
                try {
                    const resp = await fetch(url, {
                        credentials: 'include',
                        headers: {
                            'x-requested-with': 'fetch',
                            'accept': 'application/json, text/plain, */*'
                        }
                    });
                    const text = await resp.text();
                    let json = null;
                    try { json = JSON.parse(text); } catch (_) {}
                    return { status: resp.status, url: resp.url || url, json, text: text.slice(0, 500) };
                } catch (err) {
                    return { status: 0, url, json: null, error: String(err) };
                }
            }""",
            path_and_query,
        )
        return int(result.get("status") or 0), result.get("json"), str(result.get("url") or path_and_query)

    async def _extract_initial_data(self) -> dict[str, Any] | None:
        raw = await self.page.evaluate(
            """() => {
                const el = document.getElementById('js-initialData');
                return el ? el.textContent : null;
            }"""
        )
        if not raw:
            return None
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None

    async def get_current_account(self) -> AccountInfo:
        account = await fetch_logged_in_account(self.page)
        if account is None:
            raise ZhihuAuthError("未检测到有效的知乎登录态，请先执行 `zhihu login`。")
        return account

    # ------------------------------------------------------------------
    # Collections discovery
    # ------------------------------------------------------------------

    async def list_collections(
        self,
        url_token: str,
        *,
        include_following: bool = False,
    ) -> list[CollectionInfo]:
        collections = await self._list_collections_endpoint(url_token, following=False)
        if include_following:
            following_cols = await self._list_collections_endpoint(url_token, following=True)
            seen = {c.collection_id for c in collections}
            for col in following_cols:
                if col.collection_id not in seen:
                    collections.append(col)
                    seen.add(col.collection_id)
        return collections

    async def _list_collections_endpoint(self, url_token: str, *, following: bool) -> list[CollectionInfo]:
        endpoint = (
            f"/api/v4/people/{url_token}/following-collections"
            if following
            else f"/api/v4/people/{url_token}/collections"
        )
        include = "data[*].updated_time,answer_count,follower_count,creator,description,is_following,comment_count,created_time,is_public,item_count"

        if not self._force_page_mode:
            results: list[CollectionInfo] = []
            offset = 0
            limit = 20
            while True:
                qs = urlencode({"include": include, "offset": offset, "limit": limit})
                status, data, resp_url = await self._same_origin_get_json(f"{endpoint}?{qs}")
                action = _check_error_payload(status, data, resp_url)
                if action == "fallback":
                    self._force_page_mode = True
                    break
                if not isinstance(data, dict):
                    raise ZhihuApiError(f"收藏夹列表响应格式异常：{endpoint}")
                raw_list = data.get("data") or []
                for item in raw_list:
                    if isinstance(item, dict) and item.get("id"):
                        results.append(parse_collection_info(item, is_following=following))
                paging = data.get("paging") if isinstance(data.get("paging"), dict) else {}
                if paging.get("is_end", True) or not raw_list:
                    return results
                offset += len(raw_list)
                await self._jitter_sleep()

        # Strategy 2: Navigate to the real collections page & capture signed responses / initialData
        return await self._list_collections_via_page(url_token, following=following)

    async def _list_collections_via_page(self, url_token: str, *, following: bool) -> list[CollectionInfo]:
        target_path = "collections/following" if following else "collections"
        api_marker = "following-collections" if following else "/collections"
        seen: dict[str, CollectionInfo] = {}
        page_num = 1

        while True:
            captured_payloads: list[dict[str, Any]] = []
            pending_tasks: list[asyncio.Task[None]] = []

            async def _capture(resp: Response) -> None:
                try:
                    body = await resp.json()
                    if isinstance(body, dict) and isinstance(body.get("data"), list):
                        captured_payloads.append(body)
                except Exception:  # noqa: BLE001
                    pass

            def _on_response(resp: Response) -> None:
                if f"/api/v4/people/{url_token}" in resp.url and api_marker in resp.url and resp.status == 200:
                    pending_tasks.append(asyncio.create_task(_capture(resp)))

            self.page.on("response", _on_response)
            try:
                url = f"https://www.zhihu.com/people/{url_token}/{target_path}?page={page_num}"
                await self.page.goto(url, wait_until="networkidle", timeout=40_000)
                if pending_tasks:
                    await asyncio.gather(*pending_tasks, return_exceptions=True)
            finally:
                self.page.remove_listener("response", _on_response)

            if _is_risk_control_url(self.page.url):
                raise ZhihuRiskControlError("访问收藏夹列表时触发知乎安全验证，请手动在浏览器验证后重试。")

            before_count = len(seen)
            is_end = True

            for payload in captured_payloads:
                for raw in payload.get("data") or []:
                    if isinstance(raw, dict) and raw.get("id"):
                        col = parse_collection_info(raw, is_following=following)
                        seen[col.collection_id] = col
                paging = payload.get("paging") if isinstance(payload.get("paging"), dict) else {}
                if not paging.get("is_end", True):
                    is_end = False

            if len(seen) == before_count:
                # Fallback to SSR `js-initialData`
                init_data = await self._extract_initial_data()
                if init_data:
                    entities = init_data.get("initialState", {}).get("entities", {}).get("favlists", {})
                    if isinstance(entities, dict):
                        for raw in entities.values():
                            if isinstance(raw, dict) and raw.get("id"):
                                col = parse_collection_info(raw, is_following=following)
                                seen[col.collection_id] = col

            # Check if a "Next page" button exists & is enabled
            has_next_btn = await self.page.evaluate(
                """() => {
                    const btn = document.querySelector('button.PaginationButton-next');
                    return Boolean(btn && !btn.disabled);
                }"""
            )
            if (is_end and not has_next_btn) or len(seen) == before_count:
                break
            page_num += 1
            await self._jitter_sleep()

        return list(seen.values())

    # ------------------------------------------------------------------
    # Collection items pagination
    # ------------------------------------------------------------------

    async def fetch_collection_items_page(
        self,
        collection_id: str,
        *,
        offset: int,
        limit: int = 20,
    ) -> CollectionItemsPage:
        if not self._force_page_mode:
            qs = urlencode({"offset": offset, "limit": limit})
            url = f"/api/v4/collections/{collection_id}/items?{qs}"
            status, data, resp_url = await self._same_origin_get_json(url)
            action = _check_error_payload(status, data, resp_url)
            if action == "fallback":
                self._force_page_mode = True
            else:
                if not isinstance(data, dict):
                    raise ZhihuApiError(f"收藏夹内容分页响应异常：{url}")
                return self._parse_items_api_response(data, offset=offset, limit=limit)

        return await self._fetch_collection_items_via_page(collection_id, offset=offset, limit=limit)

    def _parse_items_api_response(
        self,
        data: dict[str, Any],
        *,
        offset: int,
        limit: int,
    ) -> CollectionItemsPage:
        raw_items = data.get("data") or []
        parsed_items: list[ParsedCollectionItem] = []
        for raw in raw_items:
            parsed = parse_collection_item(raw)
            if parsed is not None:
                parsed_items.append(parsed)

        paging = data.get("paging") if isinstance(data.get("paging"), dict) else {}
        is_end = bool(paging.get("is_end", len(raw_items) < limit))
        totals = paging.get("totals")
        next_offset = offset + len(raw_items)
        return CollectionItemsPage(
            items=parsed_items,
            is_end=is_end or len(raw_items) == 0,
            next_offset=next_offset,
            total_hint=int(totals) if isinstance(totals, int) else None,
        )

    async def _fetch_collection_items_via_page(
        self,
        collection_id: str,
        *,
        offset: int,
        limit: int = 20,
    ) -> CollectionItemsPage:
        page_num = (offset // max(1, limit)) + 1
        captured: list[dict[str, Any]] = []
        pending_tasks: list[asyncio.Task[None]] = []

        async def _capture(resp: Response) -> None:
            try:
                body = await resp.json()
                if isinstance(body, dict) and isinstance(body.get("data"), list):
                    captured.append(body)
            except Exception:  # noqa: BLE001
                pass

        def _on_response(resp: Response) -> None:
            if f"/api/v4/collections/{collection_id}/items" in resp.url and resp.status == 200:
                pending_tasks.append(asyncio.create_task(_capture(resp)))

        self.page.on("response", _on_response)
        try:
            url = f"https://www.zhihu.com/collection/{collection_id}?page={page_num}"
            await self.page.goto(url, wait_until="networkidle", timeout=40_000)
            if pending_tasks:
                await asyncio.gather(*pending_tasks, return_exceptions=True)
        finally:
            self.page.remove_listener("response", _on_response)

        if _is_risk_control_url(self.page.url):
            raise ZhihuRiskControlError(
                f"访问收藏夹 {collection_id} 第 {page_num} 页时触发知乎安全验证，已保存断点，请手动验证后继续。"
            )

        if captured:
            return self._parse_items_api_response(captured[-1], offset=offset, limit=limit)

        # Fallback: parse `js-initialData` embedded by Zhihu SSR
        init_data = await self._extract_initial_data()
        if not init_data:
            raise ZhihuApiError(f"未能从收藏夹页面获取数据：collection={collection_id}, page={page_num}")

        state = init_data.get("initialState", {})
        entities = state.get("entities", {})
        questions_map = entities.get("questions", {}) if isinstance(entities.get("questions"), dict) else {}
        col_items_map = state.get("favlist", {}).get("items", {}).get(str(collection_id), {})
        raw_ids = col_items_map.get("ids") if isinstance(col_items_map, dict) else []

        parsed_items: list[ParsedCollectionItem] = []
        if isinstance(raw_ids, list):
            for item_ref in raw_ids:
                if not isinstance(item_ref, dict):
                    continue
                target_type = str(item_ref.get("targetType") or item_ref.get("type") or "")
                target_id = str(item_ref.get("targetId") or item_ref.get("id") or "")
                bucket_name = {
                    "answer": "answers",
                    "article": "articles",
                    "pin": "pins",
                    "zvideo": "zvideos",
                }.get(target_type)
                if not bucket_name:
                    continue
                entity = entities.get(bucket_name, {}).get(target_id)
                if isinstance(entity, dict):
                    enriched = dict(entity)
                    if target_type == "answer":
                        q_field = enriched.get("question")
                        if isinstance(q_field, (str, int)) and str(q_field) in questions_map:
                            enriched["question"] = questions_map[str(q_field)]
                        elif isinstance(q_field, dict) and str(q_field.get("id") or "") in questions_map:
                            q_full = dict(questions_map[str(q_field["id"])])
                            q_full.update(q_field)
                            enriched["question"] = q_full
                    parsed = parse_collection_item({"created": item_ref.get("created"), "content": enriched})
                    if parsed is not None:
                        parsed_items.append(parsed)

        has_next = await self.page.evaluate(
            """() => {
                const btn = document.querySelector('button.PaginationButton-next');
                return Boolean(btn && !btn.disabled);
            }"""
        )
        return CollectionItemsPage(
            items=parsed_items,
            is_end=not bool(has_next) or len(parsed_items) == 0,
            next_offset=offset + len(parsed_items),
        )

    # ------------------------------------------------------------------
    # Best-effort detail & native topic enrichment
    # ------------------------------------------------------------------

    async def fetch_article_detail_html(
        self,
        article_type: ArticleType,
        source_id: str,
    ) -> tuple[str, list[str]]:
        if article_type == ArticleType.ANSWER:
            endpoint = f"/api/v4/answers/{source_id}?include=content,question.topics"
        elif article_type == ArticleType.ARTICLE:
            endpoint = f"/api/v4/articles/{source_id}?include=content,topics"
        else:
            return "", []

        try:
            status, data, resp_url = await self._same_origin_get_json(endpoint)
            if status == 200 and isinstance(data, dict) and not data.get("error"):
                content_html = str(data.get("content") or "")
                q_topics = data.get("question", {}).get("topics") if isinstance(data.get("question"), dict) else None
                topics = extract_topics_from_payload(q_topics or data.get("topics"))
                return content_html, topics
            _ = resp_url
        except Exception:  # noqa: BLE001
            pass
        return "", []

    async def fetch_question_topics(self, question_id: str) -> list[str]:
        if not question_id:
            return []
        if question_id in self._topic_cache:
            return self._topic_cache[question_id]

        try:
            status, data, _ = await self._same_origin_get_json(f"/api/v4/questions/{question_id}/topics")
            if status == 200 and isinstance(data, dict) and not data.get("error"):
                topics = extract_topics_from_payload(data)
                self._topic_cache[question_id] = topics
                return topics
        except Exception:  # noqa: BLE001
            pass
        return []
