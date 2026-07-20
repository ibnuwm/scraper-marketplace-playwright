"""
Base scraper class (production anti-ban hardened).

Provides:
- Shared Playwright browser lifecycle (one browser, fresh context per request)
- Proxy rotation (supports PROXY_POOL comma-separated list)
- Stealth init script (webdriver, plugins, languages, WebGL, permissions, etc.)
- Optional playwright-stealth plugin integration
- Rotating persistent browser profiles (cookies/localStorage pool)
- Human-like warmup: random scroll + mouse movement
- Random read-pauses (simulate reading content)
- Response interception helper (captures XHR JSON)
- Captcha detection:
    * Keyword sniff in HTML
    * iframe[src*=recaptcha|hcaptcha|turnstile|arkoselabs|funcaptcha]
    * Title keywords
- Retry with exponential backoff + jitter
- Records outcomes (success/captcha/block/error) to rate limiter for metrics & circuit breaker
- Screenshot-on-error (optional)
"""
import asyncio
import json
import platform
import random
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Pattern

from playwright.async_api import (
    Browser,
    BrowserContext,
    Page,
    Playwright,
    Response,
    TimeoutError as PlaywrightTimeout,
    async_playwright,
)

from src.config import settings
from src.utils.alerts import send_alert
from src.utils.logger import log


# Custom exceptions
class ScraperError(Exception):
    pass


class CaptchaError(ScraperError):
    pass


class BlockedError(ScraperError):
    pass


class RateLimitedError(ScraperError):
    pass


class ParseError(ScraperError):
    pass


class OutOfHoursError(ScraperError):
    pass


class BaseScraper:
    """
    Abstract base scraper. Concrete subclasses implement list() and detail()
    for a specific marketplace.
    """

    PLATFORM: str = "base"
    LIST_API_PATTERNS: List[Pattern] = []
    DETAIL_API_PATTERNS: List[Pattern] = []

    CAPTCHA_KEYWORDS = [
        "captcha", "challenge", "verify you are human", "perimeterx",
        "security check", "access denied", "just a moment", "checking your browser",
        "attention required!", "please verify", "robot or human", "are you a robot",
        "recaptcha", "hcaptcha", "turnstile", "unusual traffic", "unusual activity",
        "bot detection", "anti-robot", "too many requests",
    ]

    # iframe src patterns that indicate captcha
    CAPTCHA_IFRAME_PATTERNS = [
        re.compile(r"recaptcha", re.I),
        re.compile(r"hcaptcha", re.I),
        re.compile(r"turnstile", re.I),
        re.compile(r"arkoselabs|funcaptcha", re.I),
        re.compile(r"captcha", re.I),
        re.compile(r"/challenge/", re.I),
    ]

    _pw: Optional[Playwright] = None
    _browser: Optional[Browser] = None
    _start_lock: asyncio.Lock = asyncio.Lock()
    _stealth_available: bool = False

    _profile_counters: Dict[str, int] = {}

    # ---------- browser lifecycle ----------
    @classmethod
    async def start(cls) -> None:
        async with cls._start_lock:
            if cls._browser is not None:
                return
            log.info(f"Launching Playwright (headless={settings.HEADLESS}, old={settings.USE_HEADLESS_OLD})")
            try:
                cls._pw = await async_playwright().start()
            except Exception as e:
                log.error(f"async_playwright().start() failed: type={type(e).__name__} msg={e!r}", exc_info=True)
                raise

            proxy_cfg = settings.get_proxy_config()
            if proxy_cfg:
                log.info(f"Using proxy: {proxy_cfg.get('server')}")
            else:
                log.warning("No proxy configured - scraping from VPS IP will likely be blocked!")

            launch_args = [
                "--no-sandbox",
                "--disable-blink-features=AutomationControlled",
                "--disable-dev-shm-usage",
                "--disable-web-security",
                "--disable-features=IsolateOrigins,site-per-process,AutomationControlled",
                "--disable-infobars",
                "--disable-background-networking",
                "--disable-breakpad",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-component-extensions-with-background-pages",
                "--disable-default-apps",
                "--no-pings",
            ]

            if settings.HEADLESS and settings.USE_HEADLESS_OLD:
                cls._append_headless_old(launch_args)

            cls._browser = await cls._pw.chromium.launch(
                headless=settings.HEADLESS,
                args=launch_args,
            )

            # Try to load playwright-stealth
            if settings.USE_STEALTH_PLUGIN:
                try:
                    import playwright_stealth  # noqa: F401
                    cls._stealth_available = True
                    log.info("playwright-stealth plugin enabled")
                except ImportError:
                    log.warning("playwright-stealth is NOT installed. Install: pip install playwright-stealth")

            Path(settings.PROFILE_DIR).mkdir(parents=True, exist_ok=True)
            log.info("Playwright browser launched")

    @classmethod
    async def stop(cls) -> None:
        async with cls._start_lock:
            if cls._browser is not None:
                try:
                    await cls._browser.close()
                except Exception:
                    pass
                cls._browser = None
            if cls._pw is not None:
                try:
                    await cls._pw.stop()
                except Exception:
                    pass
                cls._pw = None
            log.info("Playwright browser closed")

    @classmethod
    def is_ready(cls) -> bool:
        return cls._browser is not None

    @staticmethod
    def _append_headless_old(launch_args: list) -> None:
        system = platform.system()
        if system == "Windows":
            pattern = "chromium-*/chrome-win64/chrome.exe"
        elif system == "Darwin":
            pattern = "chromium-*/chrome-mac/Chromium.app/Contents/MacOS/Chromium"
        else:
            pattern = "chromium-*/chrome-linux/chrome"
        browser_glob = Path.home() / ".cache" / "ms-playwright"
        for f in browser_glob.glob(pattern):
            if f.exists():
                launch_args.append("--headless=old")
                break

    # ---------- profiles ----------
    def _pick_profile_path(self) -> Optional[str]:
        if settings.NUM_PROFILES <= 0:
            return None
        # Random selection weighted toward least-used profiles
        idx = random.randrange(settings.NUM_PROFILES)
        key = f"{self.PLATFORM}_{idx}"
        self._profile_counters[key] = self._profile_counters.get(key, 0) + 1
        p = Path(settings.PROFILE_DIR) / f"profile_{key}.json"
        return str(p) if p.exists() else None

    def _save_profile(self, context: BrowserContext, platform: str) -> None:
        if settings.NUM_PROFILES <= 0:
            return
        async def _do_save():
            try:
                slot = random.randrange(settings.NUM_PROFILES)
                key = f"{platform}_{slot}"
                p = Path(settings.PROFILE_DIR) / f"profile_{key}.json"
                await context.storage_state(path=str(p))
            except Exception as e:
                log.debug(f"save_profile failed: {e}")
        asyncio.create_task(_do_save())

    # ---------- new context & page (with pool) ----------
    async def _acquire_context(self) -> BrowserContext:
        """Create a fresh stealth'd browser context. Caller must close it."""
        if self._browser is None:
            await self.start()
        assert self._browser is not None

        user_agent = random.choice(settings.USER_AGENTS)
        viewport = random.choice(settings.VIEWPORTS)
        storage_state = self._pick_profile_path()

        # If proxy pool is in use, pick a non-burnt proxy randomly
        proxy_cfg = settings.get_proxy_config()
        from src.utils.browser_pool import pool
        if settings.PROXY_POOL and proxy_cfg:
            # Try a few times to avoid burnt proxies
            for _ in range(3):
                if not pool.is_burnt(proxy_cfg.get("server")):
                    break
                proxy_cfg = settings.get_proxy_config()  # re-roll (random)

        ctx_kwargs: Dict[str, Any] = dict(
            user_agent=user_agent,
            viewport=viewport,
            locale="id-ID",
            timezone_id="Asia/Jakarta",
            color_scheme=random.choice(["light", "light", "dark"]),
            proxy=proxy_cfg,
            extra_http_headers={
                "Accept-Language": "id-ID,id;q=0.9,en-US;q=0.8,en;q=0.7",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
                "Accept-Encoding": "gzip, deflate, br",
                "sec-ch-ua": '"Google Chrome";v="129", "Not=A?Brand";v="8", "Chromium";v="129"',
                "sec-ch-ua-mobile": "?0",
                "sec-ch-ua-platform": '"Windows"',
                "sec-fetch-dest": "document",
                "sec-fetch-mode": "navigate",
                "sec-fetch-site": "none",
                "sec-fetch-user": "?1",
                "upgrade-insecure-requests": "1",
                "dnt": "1",
            },
        )
        if storage_state:
            ctx_kwargs["storage_state"] = storage_state

        context = await self._browser.new_context(**ctx_kwargs)
        await self._apply_stealth_init(context)
        return context

    async def _new_context(self) -> BrowserContext:
        """Backwards-compatible alias."""
        return await self._acquire_context()

    async def _apply_stealth_init(self, context: BrowserContext) -> None:
        """Apply the stealth init script to a new context."""
        await context.add_init_script(
            """
            // Webdriver
            Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
            try { delete navigator.__proto__.webdriver; } catch(e) {}

            // Chrome runtime
            window.chrome = {
                runtime: { connect: () => {}, sendMessage: () => {}, onMessage: { addListener: () => {} } },
                loadTimes: () => ({ commitLoadTime: Date.now()/1000 }),
                csi: () => ({ onloadT: Date.now() }),
                app: { isInstalled: false, getDetails: () => null, runningState: 'running' },
            };

            // Permissions
            const originalQuery = window.navigator.permissions.query;
            window.navigator.permissions.query = (parameters) => (
                parameters.name === 'notifications'
                    ? Promise.resolve({ state: Notification.permission })
                    : originalQuery(parameters)
            );

            // Plugins & mime types (non-empty)
            Object.defineProperty(navigator, 'plugins', {
                get: () => {
                    const p = [
                        { 0: { type: 'application/x-google-chrome-pdf', suffixes: 'pdf', description: 'Portable Document Format' },
                          name: 'Chrome PDF Plugin', filename: 'internal-pdf-viewer', description: 'Portable Document Format', length: 1 },
                        { name: 'Chrome PDF Viewer', filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai', description: '', length: 0 },
                        { name: 'Native Client', filename: 'internal-nacl-plugin', description: '', length: 0 },
                    ];
                    p.refresh = () => {};
                    return p;
                }
            });
            Object.defineProperty(navigator, 'mimeTypes', {
                get: () => [
                    { type: 'application/pdf', suffixes: 'pdf', description: '' },
                    { type: 'application/x-google-chrome-pdf', suffixes: 'pdf', description: '' },
                ]
            });

            // Languages
            Object.defineProperty(navigator, 'languages', { get: () => ['id-ID', 'id', 'en-US', 'en'] });

            // Platform / hardware
            Object.defineProperty(navigator, 'platform', { get: () => 'Win32' });
            Object.defineProperty(navigator, 'hardwareConcurrency', { get: () => 8 });
            Object.defineProperty(navigator, 'deviceMemory', { get: () => 8 });
            Object.defineProperty(navigator, 'maxTouchPoints', { get: () => 0 });

            // WebGL vendor
            const getParameter = WebGLRenderingContext.prototype.getParameter;
            WebGLRenderingContext.prototype.getParameter = function(param) {
                if (param === 37445) return 'Intel Inc.';
                if (param === 37446) return 'Intel Iris OpenGL Engine';
                return getParameter.call(this, param);
            };

            // Canvas noise to prevent trivial fingerprinting
            const origGetImageData = CanvasRenderingContext2D.prototype.getImageData;
            CanvasRenderingContext2D.prototype.getImageData = function(sx, sy, sw, sh) {
                const data = origGetImageData.call(this, sx, sy, sw, sh);
                // Add tiny random noise (not visible to human eye)
                for (let i = 0; i < data.data.length; i += 4) {
                    const noise = Math.floor(Math.random() * 2) - 1;
                    data.data[i]   = Math.max(0, Math.min(255, data.data[i]   + noise));
                    data.data[i+1] = Math.max(0, Math.min(255, data.data[i+1] + noise));
                    data.data[i+2] = Math.max(0, Math.min(255, data.data[i+2] + noise));
                }
                return data;
            };

            // Avoid iframe permission leakage
            HTMLIFrameElement.prototype.__lookupGetter__('contentWindow');
            """
        )

    async def _new_page(self, context: BrowserContext) -> Page:
        page = await context.new_page()
        await self._apply_stealth(page)
        return page

    async def _apply_stealth(self, page: Page) -> None:
        if not self._stealth_available:
            return
        try:
            from playwright_stealth import stealth_async
            await stealth_async(page)
        except Exception as e:
            log.debug(f"playwright-stealth apply failed: {e}")

    # ---------- human-like behavior ----------
    async def _human_warmup(self, page: Page) -> None:
        """Human-like warmup: scroll around, move mouse, small pauses."""
        if not settings.WARMUP_ENABLED:
            return
        try:
            await asyncio.sleep(random.uniform(settings.WARMUP_MIN_S, settings.WARMUP_MAX_S))

            # Scroll down gradually like a user scanning the page
            scrolls = random.randint(2, 6)
            for _ in range(scrolls):
                dy = random.randint(200, 900)
                # Sometimes scroll up too
                if random.random() < 0.2:
                    dy = -dy
                await page.mouse.wheel(0, dy)
                await asyncio.sleep(random.uniform(0.5, 2.0))

            # Mouse movements
            moves = random.randint(3, 10)
            vp = page.viewport_size or {"width": 1366, "height": 768}
            for _ in range(moves):
                x = random.randint(50, max(100, vp["width"] - 50))
                y = random.randint(50, max(100, vp["height"] - 50))
                await page.mouse.move(x, y, steps=random.randint(8, 30))
                await asyncio.sleep(random.uniform(0.1, 0.5))

            # Read-pause (simulate actually reading content before scraping)
            await asyncio.sleep(random.uniform(settings.READ_PAUSE_MIN_S, settings.READ_PAUSE_MAX_S))
        except Exception:
            pass

    async def _random_delay(self, min_s: Optional[float] = None, max_s: Optional[float] = None) -> None:
        await asyncio.sleep(random.uniform(
            min_s if min_s is not None else settings.MIN_DELAY_S,
            max_s if max_s is not None else settings.MAX_DELAY_S,
        ))

    # ---------- captcha / block detection ----------
    async def _check_captcha(self, page: Page) -> None:
        """Raise CaptchaError/BlockedError based on page content."""
        try:
            # 1. Check for captcha iframes first (most reliable)
            frames = page.frames
            for fr in frames:
                try:
                    src = fr.url
                    for pat in self.CAPTCHA_IFRAME_PATTERNS:
                        if src and pat.search(src):
                            msg = f"Captcha iframe detected: {src}"
                            await self._save_error_screenshot(page, "captcha_iframe")
                            if settings.ALERT_ON_CAPTCHA:
                                await send_alert("Captcha detected", {"platform": self.PLATFORM, "url": page.url, "indicator": src}, color="danger")
                            raise CaptchaError(msg)
                except CaptchaError:
                    raise
                except Exception:
                    continue

            # 2. Check page content for captcha keywords (skip huge html)
            content = await page.content()
            if len(content) < 500_000:
                content_lc = content.lower()
                for kw in self.CAPTCHA_KEYWORDS:
                    # To avoid false positives on long product description pages
                    # that contain the word "captcha" in text, we require the
                    # keyword to appear near the beginning or in a form/title area.
                    head = content_lc[:20_000]
                    if kw in head:
                        await self._save_error_screenshot(page, f"captcha_kw_{kw[:20]}")
                        if settings.ALERT_ON_CAPTCHA:
                            await send_alert("Captcha detected", {"platform": self.PLATFORM, "url": page.url, "keyword": kw}, color="danger")
                        raise CaptchaError(f"Captcha detected (keyword={kw})")

            # 3. Check title
            try:
                title = (await page.title() or "").lower()
            except Exception:
                title = ""
            bad_titles = ["captcha", "verify", "just a moment", "attention required", "blocked", "access denied", "unusual traffic"]
            if any(t in title for t in bad_titles):
                await self._save_error_screenshot(page, "captcha_title")
                self._mark_current_proxy_burnt()
                raise CaptchaError(f"Captcha/suspicious title: {title}")

            # 4. Check HTTP status via navigation response (handled in _goto)
        except CaptchaError:
            raise
        except Exception:
            return

    async def _save_error_screenshot(self, page: Page, name: str) -> None:
        if not settings.SCREENSHOT_ON_ERROR:
            return
        try:
            ts = int(time.time())
            Path(settings.LOG_DIR).mkdir(parents=True, exist_ok=True)
            path = f"{settings.LOG_DIR}/{name}_{self.PLATFORM}_{ts}.png"
            await page.screenshot(path=path, full_page=True, timeout=5000)
        except Exception:
            pass

    @staticmethod
    def _status_is_rate_limited(status: int) -> bool:
        return status in (403, 429, 503)

    # ---------- response interception ----------
    async def _wait_for_json_response(
        self,
        page: Page,
        patterns: List[Pattern],
        timeout_ms: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Wait for a network response matching any pattern and return parsed JSON.
        Must be attached BEFORE page.goto() so we don't miss early responses.
        """
        timeout_ms = timeout_ms or settings.BROWSER_TIMEOUT_MS
        captured: asyncio.Future = asyncio.get_running_loop().create_future()

        def _on_response(response: Response) -> None:
            if captured.done():
                return
            url = response.url
            if not any(p.search(url) for p in patterns):
                return
            ct = response.headers.get("content-type", "")
            if "json" not in ct and "javascript" not in ct and "text/plain" not in ct:
                return
            status = response.status
            if status >= 400:
                return
            async def _consume():
                try:
                    data = await response.json()
                    if not captured.done():
                        captured.set_result(data)
                except Exception:
                    pass
            asyncio.create_task(_consume())

        page.on("response", _on_response)
        try:
            return await asyncio.wait_for(captured, timeout=timeout_ms / 1000.0)
        except asyncio.TimeoutError:
            return None
        finally:
            page.remove_listener("response", _on_response)

    # ---------- retry ----------
    async def with_retry(self, fn: Callable, *args, **kwargs) -> Any:
        from src.utils.rate_limiter import limiter
        last_exc: Optional[BaseException] = None
        for attempt in range(1, settings.MAX_RETRIES + 1):
            try:
                result = await fn(*args, **kwargs)
                return result
            except CaptchaError as e:
                limiter.record_captcha(self.PLATFORM)
                raise
            except (RateLimitedError, BlockedError) as e:
                # These trip the hard circuit breaker; don't retry
                raise
            except PlaywrightTimeout as e:
                last_exc = e
                wait_s = settings.BACKOFF_BASE_S ** attempt * random.uniform(0.8, 1.2)
                log.warning(f"[{self.PLATFORM}] timeout attempt {attempt}: type={type(e).__name__} msg={e!r}; retry in {wait_s:.1f}s",
                            extra={"platform": self.PLATFORM, "error_message": str(e)})
                await asyncio.sleep(wait_s)
            except Exception as e:
                last_exc = e
                wait_s = settings.BACKOFF_BASE_S ** attempt * random.uniform(0.8, 1.2)
                log.warning(f"[{self.PLATFORM}] attempt {attempt} failed: type={type(e).__name__} msg={e!r}; retry in {wait_s:.1f}s",
                            extra={"platform": self.PLATFORM, "error_message": str(e)})
                await asyncio.sleep(wait_s)
        assert last_exc is not None
        raise last_exc

    # ---------- goto helper ----------
    async def _goto(self, page: Page, url: str, wait_until: str = "domcontentloaded") -> Response:
        resp = await page.goto(url, wait_until=wait_until, timeout=settings.BROWSER_TIMEOUT_MS)
        if resp is not None:
            status = resp.status
            if status in (429, 503):
                from src.utils.rate_limiter import limiter
                limiter.record_rate_limited(self.PLATFORM)
                self._mark_current_proxy_burnt()
                raise RateLimitedError(f"HTTP {status} on {url}")
            if status in (403, 451):
                self._mark_current_proxy_burnt()
                raise BlockedError(f"HTTP {status} blocked: {url}")
        await self._human_warmup(page)
        await self._check_captcha(page)
        return resp

    def _mark_current_proxy_burnt(self) -> None:
        """Mark the proxy used for the current context as burnt (best-effort)."""
        try:
            cfg = settings.get_proxy_config()
            if cfg and cfg.get("server"):
                from src.utils.browser_pool import pool
                pool.mark_proxy_burnt(cfg["server"])
        except Exception:
            pass

    # ---------- abstract methods ----------
    async def list_keyword(self, keyword: str, page: int = 1) -> Dict[str, Any]: raise NotImplementedError
    async def list_category_url(self, url: str, page: int = 1) -> Dict[str, Any]: raise NotImplementedError
    async def list_shop_url(self, url: str, page: int = 1) -> Dict[str, Any]: raise NotImplementedError
    async def detail(self, product_url: str) -> Dict[str, Any]: raise NotImplementedError

    @staticmethod
    def build_product_url(product_url: str, base: str) -> str:
        return product_url if product_url.startswith("http") else base.rstrip("/") + "/" + product_url.lstrip("/")
