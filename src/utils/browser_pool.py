"""
Async concurrency pool for Playwright contexts/pages.

Instead of running multiple worker processes (which blows up memory and causes
SQLite contention), we use a SEMAPHORE-bounded pool within a single process.
Multiple requests can be in-flight concurrently as long as they stay under the
configured limit. Each concurrent request still gets its own isolated
BrowserContext (cookies, storage, proxy, fingerprint) so they don't leak state
between requests.

Usage:
    pool = BrowserPool(max_per_platform=3)
    async with pool.acquire("shopee") as (browser, page):
        ... use page ...
"""
import asyncio
from typing import AsyncIterator, Optional, Tuple

from playwright.async_api import Browser, BrowserContext, Page

from src.config import settings
from src.scrapers.base import BaseScraper
from src.utils.logger import log


class BrowserPool:
    """
    Per-platform concurrency limiter. Controls how many browser contexts are
    allowed to be open simultaneously per platform.
    """

    def __init__(self, max_per_platform: int = 2):
        self._max = max_per_platform
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        # Simple proxy rotation tracking for burnt-proxy avoidance
        self._burnt_proxies: set[str] = set()

    def _sem(self, platform: str) -> asyncio.Semaphore:
        if platform not in self._semaphores:
            self._semaphores[platform] = asyncio.Semaphore(self._max)
        return self._semaphores[platform]

    def mark_proxy_burnt(self, proxy_url: Optional[str]) -> None:
        """Mark a proxy as burnt (e.g. captcha/403 detected) so it can be skipped."""
        if proxy_url:
            self._burnt_proxies.add(proxy_url)
            log.warning(f"Proxy marked as burnt: {proxy_url} (total burnt={len(self._burnt_proxies)})")

    def burnt_count(self) -> int:
        return len(self._burnt_proxies)

    def is_burnt(self, proxy_url: Optional[str]) -> bool:
        return proxy_url in self._burnt_proxies if proxy_url else False


# Shared singleton. Default max 2 concurrent pages per platform = 4 total
# across shopee + tiktok. This keeps RAM under control (~800MB Chromium total).
from src.config import settings as _settings
pool = BrowserPool(max_per_platform=_settings.MAX_CONCURRENT_PAGES)
