"""Application configuration powered by pydantic-settings."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def _default_project_root() -> Path:
    """Resolve the `zhihu/` root directory reliably regardless of CWD."""
    # .../zhihu/src/zhihu_kb/config.py -> parents[2] == .../zhihu
    return Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    """Runtime settings loaded from environment variables and `.env`."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    project_root: Path = Field(default_factory=_default_project_root)

    # Browser & scraper settings
    zhihu_browser_channel: Literal["auto", "chrome", "msedge", "chromium"] = "auto"
    zhihu_headless: bool = False
    zhihu_request_delay_min: float = Field(default=1.5, ge=0.0)
    zhihu_request_delay_max: float = Field(default=3.2, ge=0.0)
    zhihu_early_stop_consecutive: int = Field(default=5, ge=1)
    zhihu_download_images: bool = True
    zhihu_fetch_question_topics: bool = True
    zhihu_page_size: int = Field(default=20, ge=1, le=20)
    zhihu_image_timeout_seconds: float = Field(default=25.0, gt=0.0)
    zhihu_image_concurrency: int = Field(default=4, ge=1, le=16)

    # DeepSeek AI settings (Milestones 2 & 3)
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com"
    deepseek_model: str = "deepseek-chat"
    deepseek_reasoner_model: str = "deepseek-reasoner"

    # Controlled taxonomy & classification settings (Milestone 2)
    taxonomy_min_cluster_size: int = Field(default=3, ge=2)
    taxonomy_max_chars_per_article: int = Field(default=2800, ge=500)
    taxonomy_concurrency: int = Field(default=4, ge=1, le=16)

    # Local reader & single-article chat settings (Milestone 3)
    chat_max_article_chars: int = Field(default=48000, ge=4000)
    server_host: str = "127.0.0.1"
    server_port: int = Field(default=8765, ge=1024, le=65535)

    @property
    def auth_dir(self) -> Path:
        return self.project_root / ".auth"

    @property
    def browser_profile_dir(self) -> Path:
        return self.auth_dir / "browser_profile"

    @property
    def account_meta_path(self) -> Path:
        return self.auth_dir / "account.json"

    @property
    def resource_dir(self) -> Path:
        return self.project_root / "resource"

    @property
    def topic_dir(self) -> Path:
        return self.project_root / "topic"

    @property
    def render_dir(self) -> Path:
        return self.project_root / "render"

    @property
    def conversations_dir(self) -> Path:
        return self.project_root / "conversations"

    @property
    def data_dir(self) -> Path:
        return self.project_root / "data"

    @property
    def search_db_path(self) -> Path:
        return self.data_dir / "search.db"

    def ensure_runtime_dirs(self) -> None:
        """Create required local directories if they do not exist."""
        self.auth_dir.mkdir(parents=True, exist_ok=True)
        self.resource_dir.mkdir(parents=True, exist_ok=True)
        self.topic_dir.mkdir(parents=True, exist_ok=True)
        self.conversations_dir.mkdir(parents=True, exist_ok=True)
        self.data_dir.mkdir(parents=True, exist_ok=True)


def load_settings(project_root: Path | None = None) -> Settings:
    """Load settings using the `.env` inside the resolved project root."""
    root = project_root.resolve() if project_root is not None else _default_project_root()
    env_path = root / ".env"
    if env_path.exists():
        return Settings(_env_file=env_path, project_root=root)
    return Settings(project_root=root)
