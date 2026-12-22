"""Local Scheme A1 storage, SQLite FTS5 search index, reading metadata, and isolated chat storage."""

from zhihu_kb.storage.asset_downloader import AssetDownloadResult, AssetDownloader
from zhihu_kb.storage.conversation_store import ConversationStore
from zhihu_kb.storage.html_processor import (
    ImageCandidateGroup,
    ProcessedHtml,
    extract_image_candidates,
    extract_image_urls,
    process_zhihu_html,
    render_article_markdown,
)
from zhihu_kb.storage.reading_meta_store import ArticleReadingMeta, ReadingMetaStore
from zhihu_kb.storage.resource_store import ResourceStore, sanitize_collection_dirname
from zhihu_kb.storage.search_index import (
    SearchHit,
    SearchIndex,
    SearchResponse,
    build_fts_query,
    tokenize_cjk_hybrid,
)

__all__ = [
    "ArticleReadingMeta",
    "AssetDownloadResult",
    "AssetDownloader",
    "ConversationStore",
    "ImageCandidateGroup",
    "ProcessedHtml",
    "ReadingMetaStore",
    "ResourceStore",
    "SearchHit",
    "SearchIndex",
    "SearchResponse",
    "build_fts_query",
    "extract_image_candidates",
    "extract_image_urls",
    "process_zhihu_html",
    "render_article_markdown",
    "sanitize_collection_dirname",
    "tokenize_cjk_hybrid",
]
