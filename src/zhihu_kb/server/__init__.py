"""Local FastAPI server for the Google M3 Zhihu Reader and per-article AI chat."""

from zhihu_kb.server.app import create_app
from zhihu_kb.server.chat_service import ArticleChatService

__all__ = ["ArticleChatService", "create_app"]
