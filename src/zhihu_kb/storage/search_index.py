"""Rebuildable SQLite FTS5 hybrid CJK+English full-text search & facet filtering engine."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from zhihu_kb.models.taxonomy import ArticleClassification
from zhihu_kb.storage.reading_meta_store import ReadingMetaStore
from zhihu_kb.storage.resource_store import ResourceStore
from zhihu_kb.taxonomy.store import TopicStore

_TOKEN_CHUNK_RE = re.compile(r"[\u4e00-\u9fff]+|[a-zA-Z0-9_+#.-]+")
_CJK_RUN_RE = re.compile(r"^[\u4e00-\u9fff]+$")


def tokenize_cjk_hybrid(text: str) -> str:
    """Convert mixed Chinese + English text into space-separated FTS5 tokens.

    - CJK runs of length >= 2 are expanded into overlapping bigrams (`强化学习` -> `强化 化学 学习`)
      so 2-character Chinese terms and arbitrary Chinese phrases match cleanly via SQLite FTS5!
    - ASCII words (`LLM`, `Transformer`, `C++`, `PyTorch`) are preserved lowercased.
    """
    if not text:
        return ""
    tokens: list[str] = []
    for match in _TOKEN_CHUNK_RE.finditer(text):
        seg = match.group(0)
        if _CJK_RUN_RE.match(seg):
            if len(seg) == 1:
                tokens.append(seg)
            else:
                for i in range(len(seg) - 1):
                    tokens.append(seg[i : i + 2])
        else:
            word = seg.lower().strip(".-")
            if word:
                tokens.append(word)
    return " ".join(tokens)


def build_fts_query(raw_query: str) -> tuple[str | None, list[str]]:
    """Build `(fts_match_expression, single_cjk_like_terms)` from a user search query."""
    cleaned = (raw_query or "").strip()
    if not cleaned:
        return None, []

    fts_clauses: list[str] = []
    single_cjk_terms: list[str] = []

    for match in _TOKEN_CHUNK_RE.finditer(cleaned):
        seg = match.group(0)
        if _CJK_RUN_RE.match(seg):
            if len(seg) == 1:
                single_cjk_terms.append(seg)
            else:
                bigrams = [seg[i : i + 2] for i in range(len(seg) - 1)]
                phrase = " ".join(bigrams)
                fts_clauses.append(f'"{phrase}"')
        else:
            word = seg.lower().strip(".-")
            if word:
                # Escape double quotes just in case
                safe = word.replace('"', "")
                if safe:
                    fts_clauses.append(f'"{safe}"*')

    fts_expr = " AND ".join(fts_clauses) if fts_clauses else None
    return fts_expr, single_cjk_terms


def _extract_snippet(text: str, raw_query: str, max_len: int = 160) -> str:
    """Produce a clean contextual excerpt centered around the first matching query term."""
    clean = " ".join((text or "").split())
    if not clean:
        return ""
    if not raw_query:
        return clean[:max_len] + ("…" if len(clean) > max_len else "")

    terms = [m.group(0) for m in _TOKEN_CHUNK_RE.finditer(raw_query.strip()) if m.group(0)]
    lowered = clean.lower()
    hit_pos = -1
    for term in terms:
        pos = lowered.find(term.lower())
        if pos != -1:
            hit_pos = pos
            break

    if hit_pos == -1:
        return clean[:max_len] + ("…" if len(clean) > max_len else "")

    start = max(0, hit_pos - 45)
    end = min(len(clean), start + max_len)
    prefix = "…" if start > 0 else ""
    suffix = "…" if end < len(clean) else ""
    return f"{prefix}{clean[start:end]}{suffix}"


@dataclass
class SearchHit:
    uid: str
    title: str
    author: str
    article_type: str
    source_url: str
    voteup_count: int
    comment_count: int
    word_count: int
    collections: list[str]
    primary_domain_id: str | None
    primary_domain_name: str | None
    primary_subdomain_id: str | None
    primary_subdomain_name: str | None
    secondary_domain_id: str | None
    secondary_subdomain_id: str | None
    tags: list[str]
    content_type: str | None
    depth: str | None
    one_liner: str
    memory_hooks: list[str]
    snippet: str
    created_time: str | None
    fetched_at: str | None
    starred: bool = False
    last_opened_at: str | None = None
    session_count: int = 0


@dataclass
class SearchResponse:
    total: int
    page: int
    page_size: int
    items: list[SearchHit] = field(default_factory=list)


class SearchIndex:
    """SQLite + FTS5 local search & facet index (`zhihu/data/search.db`)."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS articles (
                    uid TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    author TEXT NOT NULL DEFAULT '',
                    article_type TEXT NOT NULL DEFAULT 'answer',
                    source_url TEXT NOT NULL DEFAULT '',
                    voteup_count INTEGER NOT NULL DEFAULT 0,
                    comment_count INTEGER NOT NULL DEFAULT 0,
                    word_count INTEGER NOT NULL DEFAULT 0,
                    collections_json TEXT NOT NULL DEFAULT '[]',
                    primary_domain_id TEXT,
                    primary_domain_name TEXT,
                    primary_subdomain_id TEXT,
                    primary_subdomain_name TEXT,
                    secondary_domain_id TEXT,
                    secondary_subdomain_id TEXT,
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    content_type TEXT,
                    depth TEXT,
                    one_liner TEXT NOT NULL DEFAULT '',
                    memory_hooks_json TEXT NOT NULL DEFAULT '[]',
                    body_preview TEXT NOT NULL DEFAULT '',
                    created_time TEXT,
                    fetched_at TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_articles_domain ON articles(primary_domain_id, primary_subdomain_id);
                CREATE INDEX IF NOT EXISTS idx_articles_facet ON articles(content_type, depth);
                CREATE INDEX IF NOT EXISTS idx_articles_voteup ON articles(voteup_count DESC);

                CREATE TABLE IF NOT EXISTS article_collections (
                    uid TEXT NOT NULL,
                    collection_id TEXT NOT NULL,
                    PRIMARY KEY (uid, collection_id)
                );
                CREATE INDEX IF NOT EXISTS idx_ac_col ON article_collections(collection_id);

                CREATE TABLE IF NOT EXISTS article_tags (
                    uid TEXT NOT NULL,
                    tag TEXT NOT NULL,
                    PRIMARY KEY (uid, tag)
                );
                CREATE INDEX IF NOT EXISTS idx_at_tag ON article_tags(tag);

                CREATE VIRTUAL TABLE IF NOT EXISTS articles_fts USING fts5(
                    uid UNINDEXED,
                    title_tok,
                    tags_hooks_tok,
                    one_liner_tok,
                    author_tok,
                    body_tok,
                    tokenize = 'unicode61 remove_diacritics 2'
                );
                """
            )

    def article_count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM articles").fetchone()
            return int(row["cnt"]) if row else 0

    def rebuild(self, resource_store: ResourceStore, topic_store: TopicStore) -> int:
        """Rebuild the entire FTS5 & facet index from `resource/` and `topic/`."""
        cls_index = topic_store.load_article_index()
        count = 0

        with self._connect() as conn:
            conn.execute("DELETE FROM articles")
            conn.execute("DELETE FROM article_collections")
            conn.execute("DELETE FROM article_tags")
            conn.execute("DELETE FROM articles_fts")

            for uid, reg_entry in resource_store.registry.articles.items():
                art = resource_store.get_article(uid)
                if art is None:
                    continue
                cls: ArticleClassification | None = cls_index.articles.get(uid)
                self._insert_article(conn, uid, reg_entry.collections, art, cls)
                count += 1

            conn.commit()
        return count

    def _insert_article(
        self,
        conn: sqlite3.Connection,
        uid: str,
        collections: list[str],
        art: Any,
        cls: ArticleClassification | None,
    ) -> None:
        tags = list(cls.tags) if cls else list(art.topics)
        hooks = list(cls.memory_hooks) if cls else []
        one_liner = cls.one_liner if cls else ""
        markdown_body = art.content_markdown or art.excerpt or ""
        # Cap indexed body at 40k chars per mega-article so FTS index stays sleek & fast
        indexed_body = markdown_body[:40_000]
        preview = " ".join(markdown_body.split())[:600]

        conn.execute(
            """
            INSERT OR REPLACE INTO articles (
                uid, title, author, article_type, source_url,
                voteup_count, comment_count, word_count, collections_json,
                primary_domain_id, primary_domain_name,
                primary_subdomain_id, primary_subdomain_name,
                secondary_domain_id, secondary_subdomain_id,
                tags_json, content_type, depth, one_liner, memory_hooks_json,
                body_preview, created_time, fetched_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                uid,
                art.title,
                art.author.name,
                art.article_type.value,
                art.source_url,
                art.voteup_count,
                art.comment_count,
                len(markdown_body),
                json.dumps(collections, ensure_ascii=False),
                cls.primary_domain_id if cls else None,
                cls.primary_domain_name if cls else None,
                cls.primary_subdomain_id if cls else None,
                cls.primary_subdomain_name if cls else None,
                cls.secondary_domain_id if cls else None,
                cls.secondary_subdomain_id if cls else None,
                json.dumps(tags, ensure_ascii=False),
                cls.content_type.value if cls else None,
                cls.depth.value if cls else None,
                one_liner,
                json.dumps(hooks, ensure_ascii=False),
                preview,
                art.created_time.isoformat() if art.created_time else None,
                art.fetched_at.isoformat() if art.fetched_at else None,
            ),
        )

        for cid in collections:
            conn.execute(
                "INSERT OR IGNORE INTO article_collections (uid, collection_id) VALUES (?, ?)",
                (uid, cid),
            )
        for tag in tags:
            conn.execute(
                "INSERT OR IGNORE INTO article_tags (uid, tag) VALUES (?, ?)",
                (uid, tag),
            )

        tags_hooks_raw = " ".join([*tags, *hooks, cls.primary_domain_name if cls else "", cls.primary_subdomain_name if cls else ""])
        conn.execute(
            """
            INSERT INTO articles_fts (uid, title_tok, tags_hooks_tok, one_liner_tok, author_tok, body_tok)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                uid,
                tokenize_cjk_hybrid(art.title),
                tokenize_cjk_hybrid(tags_hooks_raw),
                tokenize_cjk_hybrid(one_liner),
                tokenize_cjk_hybrid(art.author.name),
                tokenize_cjk_hybrid(indexed_body),
            ),
        )

    def search(
        self,
        *,
        q: str = "",
        collection_id: str | None = None,
        domain_id: str | None = None,
        subdomain_id: str | None = None,
        tag: str | None = None,
        content_type: str | None = None,
        depth: str | None = None,
        article_type: str | None = None,
        classified_filter: str | None = None,  # "classified" | "unclassified" | None
        starred_only: bool = False,
        sort: str = "default",  # "default" | "voteup" | "created" | "fetched" | "recent_read"
        page: int = 1,
        page_size: int = 24,
        reading_meta_store: ReadingMetaStore | None = None,
        session_counts: dict[str, int] | None = None,
    ) -> SearchResponse:
        page = max(1, page)
        page_size = max(1, min(100, page_size))

        fts_expr, single_cjk_terms = build_fts_query(q)
        meta_map = reading_meta_store.all_items() if reading_meta_store else {}
        sess_map = session_counts or {}

        joins: list[str] = []
        wheres: list[str] = []
        params: list[Any] = []

        if fts_expr:
            joins.append("JOIN articles_fts fts ON fts.uid = a.uid")
            wheres.append("articles_fts MATCH ?")
            params.append(fts_expr)

        for ch in single_cjk_terms:
            like = f"%{ch}%"
            wheres.append("(a.title LIKE ? OR a.one_liner LIKE ? OR a.body_preview LIKE ? OR a.tags_json LIKE ? OR a.memory_hooks_json LIKE ?)")
            params.extend([like, like, like, like, like])

        if collection_id:
            joins.append("JOIN article_collections ac ON ac.uid = a.uid")
            wheres.append("ac.collection_id = ?")
            params.append(collection_id)

        if tag:
            joins.append("JOIN article_tags atg ON atg.uid = a.uid")
            wheres.append("atg.tag = ?")
            params.append(tag)

        if domain_id:
            if subdomain_id:
                wheres.append(
                    "((a.primary_domain_id = ? AND a.primary_subdomain_id = ?) "
                    "OR (a.secondary_domain_id = ? AND a.secondary_subdomain_id = ?))"
                )
                params.extend([domain_id, subdomain_id, domain_id, subdomain_id])
            else:
                wheres.append("(a.primary_domain_id = ? OR a.secondary_domain_id = ?)")
                params.extend([domain_id, domain_id])

        if content_type:
            wheres.append("a.content_type = ?")
            params.append(content_type)

        if depth:
            wheres.append("a.depth = ?")
            params.append(depth)

        if article_type:
            wheres.append("a.article_type = ?")
            params.append(article_type)

        if classified_filter == "classified":
            wheres.append("a.primary_domain_id IS NOT NULL")
        elif classified_filter == "unclassified":
            wheres.append("a.primary_domain_id IS NULL")

        if starred_only:
            starred_uids = [u for u, m in meta_map.items() if m.starred]
            if not starred_uids:
                return SearchResponse(total=0, page=page, page_size=page_size, items=[])
            placeholders = ",".join("?" for _ in starred_uids)
            wheres.append(f"a.uid IN ({placeholders})")
            params.extend(starred_uids)

        join_sql = " ".join(joins)
        where_sql = f"WHERE {' AND '.join(wheres)}" if wheres else ""

        if sort == "recent_read":
            # Restrict to recently opened articles if no explicit query/filter
            opened_uids = sorted(
                [(u, m.last_opened_at) for u, m in meta_map.items() if m.last_opened_at is not None],
                key=lambda x: x[1],  # type: ignore[arg-type]
                reverse=True,
            )
            if not opened_uids:
                return SearchResponse(total=0, page=page, page_size=page_size, items=[])
            uids_list = [u for u, _ in opened_uids]
            placeholders = ",".join("?" for _ in uids_list)
            wheres.append(f"a.uid IN ({placeholders})")
            params.extend(uids_list)
            where_sql = f"WHERE {' AND '.join(wheres)}"
            order_sql = "ORDER BY a.fetched_at DESC"
        elif sort == "voteup":
            order_sql = "ORDER BY a.voteup_count DESC, a.fetched_at DESC"
        elif sort == "created":
            order_sql = "ORDER BY COALESCE(a.created_time, a.fetched_at) DESC"
        elif sort == "fetched":
            order_sql = "ORDER BY a.fetched_at DESC"
        elif fts_expr:
            order_sql = "ORDER BY bm25(articles_fts, 10.0, 8.0, 6.0, 4.0, 1.0) ASC, a.voteup_count DESC"
        else:
            order_sql = "ORDER BY a.voteup_count DESC, a.fetched_at DESC"

        with self._connect() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(DISTINCT a.uid) AS cnt FROM articles a {join_sql} {where_sql}",
                params,
            ).fetchone()
            total = int(total_row["cnt"]) if total_row else 0

            offset = (page - 1) * page_size
            rows = conn.execute(
                f"""
                SELECT a.*
                FROM articles a
                {join_sql}
                {where_sql}
                {order_sql}
                LIMIT ? OFFSET ?
                """,
                [*params, page_size, offset],
            ).fetchall()

        hits: list[SearchHit] = []
        for row in rows:
            uid = row["uid"]
            meta = meta_map.get(uid)
            snippet_source = row["one_liner"] or row["body_preview"] or ""
            snippet = _extract_snippet(row["body_preview"] or row["one_liner"] or "", q) if q else snippet_source[:180]
            hits.append(
                SearchHit(
                    uid=uid,
                    title=row["title"],
                    author=row["author"],
                    article_type=row["article_type"],
                    source_url=row["source_url"],
                    voteup_count=int(row["voteup_count"]),
                    comment_count=int(row["comment_count"]),
                    word_count=int(row["word_count"]),
                    collections=json.loads(row["collections_json"] or "[]"),
                    primary_domain_id=row["primary_domain_id"],
                    primary_domain_name=row["primary_domain_name"],
                    primary_subdomain_id=row["primary_subdomain_id"],
                    primary_subdomain_name=row["primary_subdomain_name"],
                    secondary_domain_id=row["secondary_domain_id"],
                    secondary_subdomain_id=row["secondary_subdomain_id"],
                    tags=json.loads(row["tags_json"] or "[]"),
                    content_type=row["content_type"],
                    depth=row["depth"],
                    one_liner=row["one_liner"] or "",
                    memory_hooks=json.loads(row["memory_hooks_json"] or "[]"),
                    snippet=snippet,
                    created_time=row["created_time"],
                    fetched_at=row["fetched_at"],
                    starred=bool(meta.starred) if meta else False,
                    last_opened_at=meta.last_opened_at.isoformat() if (meta and meta.last_opened_at) else None,
                    session_count=sess_map.get(uid, 0),
                )
            )

        if sort == "recent_read":
            hits.sort(key=lambda h: h.last_opened_at or "", reverse=True)

        return SearchResponse(total=total, page=page, page_size=page_size, items=hits)
