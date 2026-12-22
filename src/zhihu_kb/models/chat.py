"""Models for strictly single-article isolated multi-session AI conversations."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from zhihu_kb.models.article import utc_now


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class ChatMessage(BaseModel):
    id: str = Field(default_factory=lambda: _new_id("msg"))
    role: Literal["user", "assistant"]
    content: str
    reasoning_content: str = ""
    quote: str = ""
    model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0
    created_at: datetime = Field(default_factory=utc_now)


class ChatSession(BaseModel):
    """Persisted at `zhihu/conversations/<article_uid>/<session_id>.json`.

    Hard-bound to a single `article_uid` to guarantee topic isolation across articles.
    """

    schema_version: int = 1
    session_id: str = Field(default_factory=lambda: _new_id("sess"))
    article_uid: str
    article_title: str = ""
    title: str = "新对话"
    model: str = "deepseek-chat"
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)
    messages: list[ChatMessage] = Field(default_factory=list)


class ChatSessionSummary(BaseModel):
    session_id: str
    article_uid: str
    title: str
    model: str
    message_count: int
    last_message_preview: str = ""
    created_at: datetime
    updated_at: datetime
