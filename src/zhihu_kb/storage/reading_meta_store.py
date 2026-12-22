"""Local reading metadata (starred articles, recent history, scroll position)."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from zhihu_kb.models.article import utc_now


class ArticleReadingMeta(BaseModel):
    uid: str
    starred: bool = False
    last_opened_at: datetime | None = None
    open_count: int = 0
    scroll_progress: float = 0.0


class ReadingMetaFile(BaseModel):
    schema_version: int = 1
    updated_at: datetime = Field(default_factory=utc_now)
    items: dict[str, ArticleReadingMeta] = Field(default_factory=dict)


class ReadingMetaStore:
    """Persists personal reader state separately from rebuildable `search.db`."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._data = self._load()

    def _load(self) -> ReadingMetaFile:
        if not self.path.exists():
            return ReadingMetaFile()
        try:
            return ReadingMetaFile.model_validate_json(self.path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return ReadingMetaFile()

    def _save(self) -> None:
        self._data.updated_at = utc_now()
        tmp = self.path.parent / f".{self.path.name}.{uuid.uuid4().hex[:8]}.tmp"
        try:
            tmp.write_text(
                json.dumps(self._data.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp, self.path)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    def get(self, uid: str) -> ArticleReadingMeta:
        return self._data.items.get(uid) or ArticleReadingMeta(uid=uid)

    def all_items(self) -> dict[str, ArticleReadingMeta]:
        return dict(self._data.items)

    def set_starred(self, uid: str, starred: bool) -> ArticleReadingMeta:
        meta = self._data.items.get(uid) or ArticleReadingMeta(uid=uid)
        meta.starred = starred
        self._data.items[uid] = meta
        self._save()
        return meta

    def record_open(self, uid: str, scroll_progress: float | None = None) -> ArticleReadingMeta:
        meta = self._data.items.get(uid) or ArticleReadingMeta(uid=uid)
        meta.last_opened_at = utc_now()
        meta.open_count += 1
        if scroll_progress is not None:
            meta.scroll_progress = max(0.0, min(1.0, float(scroll_progress)))
        self._data.items[uid] = meta
        self._save()
        return meta
