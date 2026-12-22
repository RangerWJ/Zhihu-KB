"""Zhihu authentication, scraping client, payload parser, and incremental sync engine."""

from zhihu_kb.scraper.browser import ZhihuBrowserSession, resolve_browser_channel
from zhihu_kb.scraper.parser import ParsedCollectionItem, parse_account_info, parse_collection_info, parse_collection_item
from zhihu_kb.scraper.sync_engine import (
    ArticleRepairDetail,
    AssetRepairReport,
    CollectionSyncReport,
    SyncEngine,
    SyncSummary,
)
from zhihu_kb.scraper.zhihu_client import (
    CollectionItemsPage,
    PlaywrightZhihuClient,
    ZhihuApiError,
    ZhihuAuthError,
    ZhihuDataSource,
    ZhihuRiskControlError,
)

__all__ = [
    "ArticleRepairDetail",
    "AssetRepairReport",
    "CollectionItemsPage",
    "CollectionSyncReport",
    "ParsedCollectionItem",
    "PlaywrightZhihuClient",
    "SyncEngine",
    "SyncSummary",
    "ZhihuApiError",
    "ZhihuAuthError",
    "ZhihuBrowserSession",
    "ZhihuDataSource",
    "ZhihuRiskControlError",
    "parse_account_info",
    "parse_collection_info",
    "parse_collection_item",
    "resolve_browser_channel",
]
