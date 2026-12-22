"""FastAPI application serving the local knowledge base API, SSE AI chat, and `render/dist` UI."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from zhihu_kb import __version__
from zhihu_kb.ai.deepseek_client import DeepSeekClient
from zhihu_kb.config import Settings, load_settings
from zhihu_kb.models.taxonomy import ContentType, ReadingDepth
from zhihu_kb.server.chat_service import ArticleChatService
from zhihu_kb.storage.conversation_store import ConversationStore
from zhihu_kb.storage.reading_meta_store import ReadingMetaStore
from zhihu_kb.storage.resource_store import ResourceStore
from zhihu_kb.storage.search_index import SearchIndex
from zhihu_kb.taxonomy.engine import TaxonomyEngine
from zhihu_kb.taxonomy.store import TopicStore

_SAFE_ASSET_NAME = re.compile(r"^[A-Za-z0-9._-]{1,120}$")
_DANGEROUS_TAGS = {"script", "style", "iframe", "object", "embed", "form", "input", "button"}


def _prepare_reader_html(raw_html: str, uid: str) -> str:
    """Sanitize archived HTML for safe local rendering and rewrite `./assets/...` to API URLs."""
    if not raw_html:
        return ""
    soup = BeautifulSoup(raw_html, "lxml")
    body = soup.body if soup.body else soup

    for bad in list(body.find_all(_DANGEROUS_TAGS)):
        bad.decompose()

    for tag in body.find_all(True):
        # Remove inline event handlers (`onclick`, `onerror`, ...) and `javascript:` links
        for attr_name in list(tag.attrs.keys()):
            lower = attr_name.lower()
            if lower.startswith("on"):
                del tag.attrs[attr_name]
                continue
            if lower in ("href", "src"):
                val = str(tag.attrs.get(attr_name) or "").strip()
                if val.lower().startswith("javascript:"):
                    del tag.attrs[attr_name]

        if tag.name == "a":
            tag["target"] = "_blank"
            tag["rel"] = "noopener noreferrer"
        elif tag.name == "img":
            src = str(tag.get("src") or "").strip()
            if src.startswith("./assets/"):
                fname = src.removeprefix("./assets/")
                tag["src"] = f"/api/articles/{uid}/assets/{fname}"
            elif src.startswith("assets/"):
                fname = src.removeprefix("assets/")
                tag["src"] = f"/api/articles/{uid}/assets/{fname}"
            tag["loading"] = "lazy"

    return "".join(str(child) for child in body.contents).strip()


def _mask_api_key(key: str) -> str:
    cleaned = (key or "").strip()
    if not cleaned:
        return ""
    if len(cleaned) <= 10:
        return "***"
    return f"{cleaned[:6]}...{cleaned[-4:]}"


def _update_local_env(env_path: Path, updates: dict[str, str]) -> None:
    """Update specific keys in local `zhihu/.env` while preserving comments and other keys."""
    lines: list[str] = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    remaining = dict(updates)
    new_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k = stripped.split("=", 1)[0].strip()
            if k in remaining:
                new_lines.append(f"{k}={remaining.pop(k)}")
                continue
        new_lines.append(line)

    for k, v in remaining.items():
        new_lines.append(f"{k}={v}")

    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")


# ------------------------------------------------------------------
# Request payloads
# ------------------------------------------------------------------


class StarPayload(BaseModel):
    starred: bool


class OpenPayload(BaseModel):
    scroll_progress: float | None = Field(default=None, ge=0.0, le=1.0)


class CreateSessionPayload(BaseModel):
    title: str = "新对话"
    model: str | None = None


class RenameSessionPayload(BaseModel):
    title: str = Field(min_length=1, max_length=80)


class ChatTurnPayload(BaseModel):
    message: str = Field(min_length=1)
    quote: str = ""
    model: str | None = None


class DeepSeekSettingsPayload(BaseModel):
    api_key: str | None = None
    base_url: str | None = None
    model: str | None = None
    reasoner_model: str | None = None


def create_app(
    settings: Settings | None = None,
    *,
    ai_client: DeepSeekClient | None = None,
) -> FastAPI:
    """Construct the FastAPI local server application."""
    cfg = settings or load_settings()
    cfg.ensure_runtime_dirs()

    resource_store = ResourceStore(cfg.resource_dir)
    topic_store = TopicStore(cfg.topic_dir)
    conversation_store = ConversationStore(cfg.conversations_dir)
    reading_meta_store = ReadingMetaStore(cfg.data_dir / "reading_meta.json")
    search_index = SearchIndex(cfg.search_db_path)

    # Ensure search index is populated on first startup
    if search_index.article_count() == 0 and len(resource_store.registry.articles) > 0:
        search_index.rebuild(resource_store, topic_store)

    chat_service = ArticleChatService(cfg, conversation_store, ai_client=ai_client)

    app = FastAPI(
        title="Zhihu Local Knowledge Base Reader",
        version=__version__,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            f"http://{cfg.server_host}:{cfg.server_port}",
            f"http://localhost:{cfg.server_port}",
        ],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ------------------------------------------------------------------
    # Overview, taxonomy & settings
    # ------------------------------------------------------------------

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"status": "ok", "version": __version__}

    @app.get("/api/overview")
    def get_overview() -> dict[str, Any]:
        stats = resource_store.get_stats()
        taxonomy = topic_store.load_taxonomy()
        cls_index = topic_store.load_article_index()
        meta_items = reading_meta_store.all_items()
        session_counts = conversation_store.count_sessions_by_article()

        # Aggregate domain, subdomain, tag, content_type, and depth distributions
        domain_counts: Counter[str] = Counter()
        sub_counts: Counter[tuple[str, str]] = Counter()
        tag_counts: Counter[str] = Counter()
        ctype_counts: Counter[str] = Counter()
        depth_counts: Counter[str] = Counter()

        for cls in cls_index.articles.values():
            domain_counts[cls.primary_domain_id] += 1
            sub_counts[(cls.primary_domain_id, cls.primary_subdomain_id)] += 1
            if cls.secondary_domain_id and cls.secondary_subdomain_id:
                if cls.secondary_domain_id != cls.primary_domain_id:
                    domain_counts[cls.secondary_domain_id] += 1
                sub_counts[(cls.secondary_domain_id, cls.secondary_subdomain_id)] += 1
            for t in cls.tags:
                tag_counts[t] += 1
            ctype_counts[cls.content_type.value] += 1
            depth_counts[cls.depth.value] += 1

        domains_tree: list[dict[str, Any]] = []
        if taxonomy:
            for d in taxonomy.domains:
                subs = [
                    {
                        "id": s.id,
                        "name": s.name,
                        "description": s.description,
                        "count": sub_counts.get((d.id, s.id), 0),
                    }
                    for s in d.subdomains
                ]
                domains_tree.append(
                    {
                        "id": d.id,
                        "name": d.name,
                        "description": d.description,
                        "count": domain_counts.get(d.id, 0),
                        "subdomains": subs,
                    }
                )

        collections_out = [
            {
                "collection_id": c.collection_id,
                "title": c.title,
                "local_item_count": c.local_item_count,
                "remote_item_count": c.remote_item_count,
                "is_public": c.is_public,
                "is_following": c.is_following,
            }
            for c in sorted(
                resource_store.registry.collections.values(),
                key=lambda x: x.local_item_count,
                reverse=True,
            )
        ]

        return {
            "version": __version__,
            "stats": {
                "total_collections": stats["total_collections"],
                "total_articles": stats["total_unique_articles"],
                "classified_articles": len(cls_index.articles),
                "unclassified_articles": max(0, stats["total_unique_articles"] - len(cls_index.articles)),
                "total_images": stats["total_localized_images"],
                "starred_articles": sum(1 for m in meta_items.values() if m.starred),
                "articles_with_chats": len(session_counts),
                "total_chat_sessions": sum(session_counts.values()),
                "has_taxonomy": taxonomy is not None,
            },
            "ai": {
                "configured": bool(cfg.deepseek_api_key.strip()),
                "masked_key": _mask_api_key(cfg.deepseek_api_key),
                "base_url": cfg.deepseek_base_url,
                "default_model": cfg.deepseek_model,
                "reasoner_model": cfg.deepseek_reasoner_model,
            },
            "collections": collections_out,
            "domains": domains_tree,
            "tags": [{"tag": t, "count": cnt} for t, cnt in tag_counts.most_common(80)],
            "facets": {
                "content_types": [
                    {"value": ct.value, "count": ctype_counts.get(ct.value, 0)}
                    for ct in ContentType
                ],
                "depths": [
                    {"value": d.value, "count": depth_counts.get(d.value, 0)}
                    for d in ReadingDepth
                ],
            },
        }

    @app.get("/api/taxonomy")
    def get_taxonomy() -> dict[str, Any]:
        taxonomy = topic_store.load_taxonomy()
        engine = TaxonomyEngine(cfg, resource_store, topic_store, ai_client=ai_client)
        audit = engine.audit_taxonomy()
        return {
            "taxonomy": taxonomy.model_dump(mode="json") if taxonomy else None,
            "audit": asdict(audit),
        }

    @app.post("/api/index/rebuild")
    def rebuild_search_index() -> dict[str, Any]:
        # Reload registry & search index from disk
        fresh_store = ResourceStore(cfg.resource_dir)
        resource_store._registry = fresh_store.registry
        resource_store._sync_state = fresh_store.sync_state
        indexed = search_index.rebuild(resource_store, topic_store)
        return {"indexed_articles": indexed}

    @app.get("/api/settings")
    def get_settings_api() -> dict[str, Any]:
        return {
            "configured": bool(cfg.deepseek_api_key.strip()),
            "masked_key": _mask_api_key(cfg.deepseek_api_key),
            "base_url": cfg.deepseek_base_url,
            "model": cfg.deepseek_model,
            "reasoner_model": cfg.deepseek_reasoner_model,
        }

    @app.post("/api/settings/deepseek")
    def update_deepseek_settings(payload: DeepSeekSettingsPayload) -> dict[str, Any]:
        updates: dict[str, str] = {}
        if payload.api_key is not None:
            cfg.deepseek_api_key = payload.api_key.strip()
            updates["DEEPSEEK_API_KEY"] = cfg.deepseek_api_key
        if payload.base_url is not None and payload.base_url.strip():
            cfg.deepseek_base_url = payload.base_url.strip()
            updates["DEEPSEEK_BASE_URL"] = cfg.deepseek_base_url
        if payload.model is not None and payload.model.strip():
            cfg.deepseek_model = payload.model.strip()
            updates["DEEPSEEK_MODEL"] = cfg.deepseek_model
        if payload.reasoner_model is not None and payload.reasoner_model.strip():
            cfg.deepseek_reasoner_model = payload.reasoner_model.strip()
            updates["DEEPSEEK_REASONER_MODEL"] = cfg.deepseek_reasoner_model

        if updates:
            _update_local_env(cfg.project_root / ".env", updates)

        return {
            "configured": bool(cfg.deepseek_api_key.strip()),
            "masked_key": _mask_api_key(cfg.deepseek_api_key),
            "base_url": cfg.deepseek_base_url,
            "model": cfg.deepseek_model,
            "reasoner_model": cfg.deepseek_reasoner_model,
        }

    # ------------------------------------------------------------------
    # Articles browse, search, detail & offline assets
    # ------------------------------------------------------------------

    @app.get("/api/articles")
    def list_articles(
        q: str = "",
        collection_id: str | None = None,
        domain_id: str | None = None,
        subdomain_id: str | None = None,
        tag: str | None = None,
        content_type: str | None = None,
        depth: str | None = None,
        article_type: str | None = None,
        classified: str | None = None,
        starred: bool = False,
        sort: str = "default",
        page: int = Query(default=1, ge=1),
        page_size: int = Query(default=24, ge=1, le=100),
    ) -> dict[str, Any]:
        resp = search_index.search(
            q=q,
            collection_id=collection_id,
            domain_id=domain_id,
            subdomain_id=subdomain_id,
            tag=tag,
            content_type=content_type,
            depth=depth,
            article_type=article_type,
            classified_filter=classified,
            starred_only=starred,
            sort=sort,
            page=page,
            page_size=page_size,
            reading_meta_store=reading_meta_store,
            session_counts=conversation_store.count_sessions_by_article(),
        )
        col_name_map = {cid: c.title for cid, c in resource_store.registry.collections.items()}
        items_out = []
        for hit in resp.items:
            row = asdict(hit)
            row["collection_names"] = [col_name_map.get(cid, cid) for cid in hit.collections]
            items_out.append(row)

        return {
            "total": resp.total,
            "page": resp.page,
            "page_size": resp.page_size,
            "items": items_out,
        }

    @app.get("/api/articles/{uid}")
    def get_article_detail(uid: str) -> dict[str, Any]:
        article = resource_store.get_article(uid)
        if article is None:
            raise HTTPException(status_code=404, detail=f"未找到文章：{uid}")

        cls_index = topic_store.load_article_index()
        classification = cls_index.articles.get(uid)
        reg_entry = resource_store.registry.articles.get(uid)
        col_name_map = {cid: c.title for cid, c in resource_store.registry.collections.items()}
        collections = [
            {"collection_id": cid, "title": col_name_map.get(cid, cid)}
            for cid in (reg_entry.collections if reg_entry else [])
        ]

        reader_html = _prepare_reader_html(article.local_html or article.content_html, uid)
        reading_meta = reading_meta_store.get(uid)
        sessions = conversation_store.list_sessions(uid)

        return {
            "uid": article.uid,
            "source_id": article.source_id,
            "article_type": article.article_type.value,
            "title": article.title,
            "author": article.author.model_dump(mode="json"),
            "question": article.question.model_dump(mode="json") if article.question else None,
            "column_title": article.column_title,
            "source_url": article.source_url,
            "voteup_count": article.voteup_count,
            "comment_count": article.comment_count,
            "word_count": len(article.content_markdown or ""),
            "created_time": article.created_time.isoformat() if article.created_time else None,
            "updated_time": article.updated_time.isoformat() if article.updated_time else None,
            "fetched_at": article.fetched_at.isoformat() if article.fetched_at else None,
            "reader_html": reader_html,
            "content_markdown": article.content_markdown,
            "native_topics": article.topics,
            "collections": collections,
            "classification": classification.model_dump(mode="json") if classification else None,
            "reading_meta": reading_meta.model_dump(mode="json"),
            "sessions": [s.model_dump(mode="json") for s in sessions],
            "asset_failures": [f.model_dump(mode="json") for f in article.asset_failures],
        }

    @app.get("/api/articles/{uid}/assets/{filename}")
    def get_article_asset(uid: str, filename: str) -> FileResponse:
        if not _SAFE_ASSET_NAME.match(filename) or ".." in filename or "/" in filename or "\\" in filename:
            raise HTTPException(status_code=400, detail="非法资源文件名")
        asset_path = (resource_store.article_dir(uid) / "assets" / filename).resolve()
        expected_parent = (resource_store.article_dir(uid) / "assets").resolve()
        if asset_path.parent != expected_parent or not asset_path.is_file():
            raise HTTPException(status_code=404, detail="图片资源不存在")
        return FileResponse(asset_path, headers={"Cache-Control": "public, max-age=31536000, immutable"})

    @app.post("/api/articles/{uid}/star")
    def toggle_article_star(uid: str, payload: StarPayload) -> dict[str, Any]:
        if not resource_store.has_article(uid):
            raise HTTPException(status_code=404, detail=f"未找到文章：{uid}")
        meta = reading_meta_store.set_starred(uid, payload.starred)
        return meta.model_dump(mode="json")

    @app.post("/api/articles/{uid}/open")
    def record_article_open(uid: str, payload: OpenPayload) -> dict[str, Any]:
        if not resource_store.has_article(uid):
            raise HTTPException(status_code=404, detail=f"未找到文章：{uid}")
        meta = reading_meta_store.record_open(uid, scroll_progress=payload.scroll_progress)
        return meta.model_dump(mode="json")

    # ------------------------------------------------------------------
    # Strictly Single-Article Isolated Multi-Session AI Chat
    # ------------------------------------------------------------------

    @app.get("/api/articles/{uid}/sessions")
    def list_article_sessions(uid: str) -> dict[str, Any]:
        if not resource_store.has_article(uid):
            raise HTTPException(status_code=404, detail=f"未找到文章：{uid}")
        sessions = conversation_store.list_sessions(uid)
        return {"article_uid": uid, "sessions": [s.model_dump(mode="json") for s in sessions]}

    @app.post("/api/articles/{uid}/sessions")
    def create_article_session(uid: str, payload: CreateSessionPayload) -> dict[str, Any]:
        article = resource_store.get_article(uid)
        if article is None:
            raise HTTPException(status_code=404, detail=f"未找到文章：{uid}")
        session = conversation_store.create_session(
            article_uid=uid,
            article_title=article.title,
            title=payload.title,
            model=payload.model or cfg.deepseek_model,
        )
        return session.model_dump(mode="json")

    @app.get("/api/articles/{uid}/sessions/{session_id}")
    def get_article_session(uid: str, session_id: str) -> dict[str, Any]:
        try:
            session = conversation_store.get_session(uid, session_id)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if session is None:
            raise HTTPException(status_code=404, detail="对话会话不存在")
        return session.model_dump(mode="json")

    @app.patch("/api/articles/{uid}/sessions/{session_id}")
    def rename_article_session(uid: str, session_id: str, payload: RenameSessionPayload) -> dict[str, Any]:
        try:
            session = conversation_store.rename_session(uid, session_id, payload.title)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if session is None:
            raise HTTPException(status_code=404, detail="对话会话不存在")
        return session.model_dump(mode="json")

    @app.delete("/api/articles/{uid}/sessions/{session_id}")
    def delete_article_session(uid: str, session_id: str) -> dict[str, Any]:
        try:
            deleted = conversation_store.delete_session(uid, session_id)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="对话会话不存在")
        return {"deleted": True, "session_id": session_id}

    @app.post("/api/articles/{uid}/sessions/{session_id}/chat")
    async def stream_article_chat(uid: str, session_id: str, payload: ChatTurnPayload) -> StreamingResponse:
        article = resource_store.get_article(uid)
        if article is None:
            raise HTTPException(status_code=404, detail=f"未找到文章：{uid}")
        try:
            session = conversation_store.get_session(uid, session_id)
        except ValueError as exc:
            raise HTTPException(status_code=403, detail=str(exc)) from exc
        if session is None:
            raise HTTPException(status_code=404, detail="对话会话不存在")

        return StreamingResponse(
            chat_service.stream_turn_sse(
                article=article,
                session=session,
                user_content=payload.message,
                quote=payload.quote,
                model=payload.model,
            ),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    # ------------------------------------------------------------------
    # Static frontend hosting (`zhihu/render/dist/`) with SPA fallback
    # ------------------------------------------------------------------

    dist_dir = cfg.render_dir / "dist"

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str) -> Any:
        if full_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="API endpoint not found")
        if not dist_dir.exists():
            return JSONResponse(
                {
                    "message": "阅读器前端尚未构建，请在 `zhihu/render` 中执行 `npm install && npm run build`，或使用 Vite 开发模式访问。",
                    "api_health": "/api/health",
                },
                status_code=200,
            )

        candidate = (dist_dir / full_path).resolve()
        dist_resolved = dist_dir.resolve()
        if full_path and str(candidate).startswith(str(dist_resolved)) and candidate.is_file():
            return FileResponse(candidate)

        index_html = dist_dir / "index.html"
        if index_html.is_file():
            return FileResponse(index_html)
        raise HTTPException(status_code=404, detail="index.html not found")

    return app
