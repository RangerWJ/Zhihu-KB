"""Strictly single-article isolated multi-session AI conversation storage (`zhihu/conversations/`)."""

from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path

from zhihu_kb.models.article import utc_now
from zhihu_kb.models.chat import ChatMessage, ChatSession, ChatSessionSummary

_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9_-]{1,120}$")


def _validate_segment(value: str, label: str) -> str:
    cleaned = (value or "").strip()
    if not _SAFE_SEGMENT.match(cleaned):
        raise ValueError(f"非法的 {label}：{value!r}")
    return cleaned


def _atomic_write_json(path: Path, payload: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


class ConversationStore:
    """Stores per-article chat sessions at `conversations/<article_uid>/<session_id>.json`.

    Hard-enforces single-article isolation: every read/write verifies `session.article_uid == article_uid`.
    """

    def __init__(self, conversations_dir: Path) -> None:
        self.conversations_dir = conversations_dir
        self.conversations_dir.mkdir(parents=True, exist_ok=True)

    def _article_dir(self, article_uid: str) -> Path:
        safe_uid = _validate_segment(article_uid, "article_uid")
        return self.conversations_dir / safe_uid

    def _session_path(self, article_uid: str, session_id: str) -> Path:
        safe_sid = _validate_segment(session_id, "session_id")
        return self._article_dir(article_uid) / f"{safe_sid}.json"

    def list_sessions(self, article_uid: str) -> list[ChatSessionSummary]:
        art_dir = self._article_dir(article_uid)
        if not art_dir.exists():
            return []

        summaries: list[ChatSessionSummary] = []
        for path in art_dir.glob("*.json"):
            try:
                session = ChatSession.model_validate_json(path.read_text(encoding="utf-8"))
                if session.article_uid != article_uid:
                    continue
                preview = ""
                if session.messages:
                    preview = " ".join(session.messages[-1].content.split())[:80]
                summaries.append(
                    ChatSessionSummary(
                        session_id=session.session_id,
                        article_uid=session.article_uid,
                        title=session.title,
                        model=session.model,
                        message_count=len(session.messages),
                        last_message_preview=preview,
                        created_at=session.created_at,
                        updated_at=session.updated_at,
                    )
                )
            except Exception:  # noqa: BLE001
                continue

        summaries.sort(key=lambda s: s.updated_at, reverse=True)
        return summaries

    def create_session(
        self,
        article_uid: str,
        article_title: str,
        *,
        title: str = "新对话",
        model: str = "deepseek-chat",
    ) -> ChatSession:
        safe_uid = _validate_segment(article_uid, "article_uid")
        session = ChatSession(
            article_uid=safe_uid,
            article_title=article_title,
            title=title.strip() or "新对话",
            model=model,
        )
        self.save_session(session)
        return session

    def get_session(self, article_uid: str, session_id: str) -> ChatSession | None:
        path = self._session_path(article_uid, session_id)
        if not path.exists():
            return None
        session = ChatSession.model_validate_json(path.read_text(encoding="utf-8"))
        if session.article_uid != article_uid:
            raise ValueError(
                f"对话隔离校验失败：会话 {session_id} 归属 {session.article_uid}，禁止跨文章访问 {article_uid}。"
            )
        return session

    def save_session(self, session: ChatSession) -> None:
        session.updated_at = utc_now()
        path = self._session_path(session.article_uid, session.session_id)
        payload = json.dumps(session.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n"
        _atomic_write_json(path, payload)

    def append_turn(
        self,
        article_uid: str,
        session_id: str,
        user_msg: ChatMessage,
        assistant_msg: ChatMessage,
        *,
        model: str | None = None,
    ) -> ChatSession:
        session = self.get_session(article_uid, session_id)
        if session is None:
            raise FileNotFoundError(f"未找到文章 {article_uid} 的对话会话 {session_id}")
        if not session.messages and session.title == "新对话":
            raw_title = " ".join(user_msg.content.split()).strip()
            if raw_title:
                session.title = raw_title[:32] + ("…" if len(raw_title) > 32 else "")
        session.messages.append(user_msg)
        session.messages.append(assistant_msg)
        if model:
            session.model = model
        self.save_session(session)
        return session

    def rename_session(self, article_uid: str, session_id: str, new_title: str) -> ChatSession | None:
        session = self.get_session(article_uid, session_id)
        if session is None:
            return None
        cleaned = new_title.strip()
        if cleaned:
            session.title = cleaned[:80]
            self.save_session(session)
        return session

    def delete_session(self, article_uid: str, session_id: str) -> bool:
        path = self._session_path(article_uid, session_id)
        if not path.exists():
            return False
        path.unlink()
        return True

    def count_sessions_by_article(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        if not self.conversations_dir.exists():
            return counts
        for sub in self.conversations_dir.iterdir():
            if sub.is_dir():
                cnt = sum(1 for f in sub.glob("*.json") if f.is_file())
                if cnt > 0:
                    counts[sub.name] = cnt
        return counts
