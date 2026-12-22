"""Playwright persistent browser context manager & interactive Zhihu login helper."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from playwright.async_api import BrowserContext, Page, Playwright, async_playwright

from zhihu_kb.config import Settings
from zhihu_kb.models.collection import AccountInfo
from zhihu_kb.scraper.parser import parse_account_info

_CHROME_CANDIDATES_WIN = [
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
]
_EDGE_CANDIDATES_WIN = [
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
]


def _has_chrome() -> bool:
    if sys.platform == "win32":
        local_app = os.environ.get("LOCALAPPDATA", "")
        candidates = list(_CHROME_CANDIDATES_WIN)
        if local_app:
            candidates.append(Path(local_app) / r"Google\Chrome\Application\chrome.exe")
        return any(p.exists() for p in candidates)
    return bool(shutil.which("google-chrome") or shutil.which("chrome"))


def _has_msedge() -> bool:
    if sys.platform == "win32":
        return any(p.exists() for p in _EDGE_CANDIDATES_WIN)
    return bool(shutil.which("microsoft-edge") or shutil.which("msedge"))


def resolve_browser_channel(configured: str) -> str | None:
    """Resolve Playwright channel (`chrome`, `msedge`, or `None` for bundled Chromium)."""
    mode = (configured or "auto").lower().strip()
    if mode == "chromium":
        return None
    if mode in ("chrome", "msedge"):
        return mode
    # Auto mode: prefer system Chrome -> system Edge -> Playwright bundled Chromium
    if _has_chrome():
        return "chrome"
    if _has_msedge():
        return "msedge"
    return None


async def fetch_logged_in_account(page: Page) -> AccountInfo | None:
    """Check whether the current Zhihu browser session is logged in via `/api/v4/me`."""
    try:
        if not page.url.startswith("https://www.zhihu.com"):
            await page.goto("https://www.zhihu.com/", wait_until="domcontentloaded", timeout=30_000)

        payload: dict[str, Any] = await page.evaluate(
            """async () => {
                try {
                    const resp = await fetch('/api/v4/me', {
                        credentials: 'include',
                        headers: {
                            'x-requested-with': 'fetch',
                            'accept': 'application/json, text/plain, */*'
                        }
                    });
                    const text = await resp.text();
                    let json = null;
                    try { json = JSON.parse(text); } catch (_) {}
                    return { ok: resp.ok, status: resp.status, json };
                } catch (err) {
                    return { ok: false, status: 0, error: String(err) };
                }
            }"""
        )
        if payload.get("ok") and isinstance(payload.get("json"), dict):
            data = payload["json"]
            if data.get("url_token") and not data.get("error"):
                return parse_account_info(data)
    except Exception:  # noqa: BLE001
        return None
    return None


class ZhihuBrowserSession:
    """Async context manager managing a persistent local Playwright browser profile."""

    def __init__(self, settings: Settings, *, headless: bool | None = None) -> None:
        self.settings = settings
        self.headless = settings.zhihu_headless if headless is None else headless
        self._pw: Playwright | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None

    async def __aenter__(self) -> "ZhihuBrowserSession":
        self.settings.ensure_runtime_dirs()
        self.settings.browser_profile_dir.mkdir(parents=True, exist_ok=True)
        self._pw = await async_playwright().start()

        channel = resolve_browser_channel(self.settings.zhihu_browser_channel)
        launch_kwargs: dict[str, Any] = {
            "user_data_dir": str(self.settings.browser_profile_dir),
            "headless": self.headless,
            "locale": "zh-CN",
            "viewport": {"width": 1280, "height": 860},
        }
        if channel is not None:
            launch_kwargs["channel"] = channel

        self._context = await self._pw.chromium.launch_persistent_context(**launch_kwargs)
        self._page = self._context.pages[0] if self._context.pages else await self._context.new_page()
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._context is not None:
            try:
                await self._context.close()
            except Exception:  # noqa: BLE001
                pass
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:  # noqa: BLE001
                pass

    @property
    def context(self) -> BrowserContext:
        if self._context is None:
            raise RuntimeError("Browser session has not been started.")
        return self._context

    @property
    def page(self) -> Page:
        if self._page is None:
            raise RuntimeError("Browser page has not been initialized.")
        return self._page

    def save_account_meta(self, account: AccountInfo) -> None:
        self.settings.auth_dir.mkdir(parents=True, exist_ok=True)
        self.settings.account_meta_path.write_text(
            json.dumps(account.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )

    def load_account_meta(self) -> AccountInfo | None:
        path = self.settings.account_meta_path
        if not path.exists():
            return None
        try:
            return AccountInfo.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return None

    async def verify_login(self) -> AccountInfo | None:
        """Verify whether the saved browser profile currently holds an active Zhihu login."""
        account = await fetch_logged_in_account(self.page)
        if account is not None:
            self.save_account_meta(account)
        return account

    async def interactive_login(self, timeout_seconds: int = 300) -> AccountInfo:
        """Open Zhihu in a visible browser window and wait until the user finishes signing in."""
        await self.page.goto("https://www.zhihu.com/", wait_until="domcontentloaded", timeout=45_000)

        existing = await fetch_logged_in_account(self.page)
        if existing is not None:
            self.save_account_meta(existing)
            return existing

        # Navigate explicitly to sign-in page if not already there
        if "/signin" not in self.page.url:
            await self.page.goto("https://www.zhihu.com/signin", wait_until="domcontentloaded", timeout=45_000)

        deadline = asyncio.get_running_loop().time() + timeout_seconds
        while asyncio.get_running_loop().time() < deadline:
            await asyncio.sleep(2.0)
            # Only probe `/api/v4/me` when on zhihu.com origin
            if "zhihu.com" in (self.page.url or ""):
                account = await fetch_logged_in_account(self.page)
                if account is not None:
                    self.save_account_meta(account)
                    return account

        raise TimeoutError(f"等待登录超时（{timeout_seconds} 秒），请重新执行 `zhihu login`。")
