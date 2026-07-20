"""
Configuration module.
Loads settings from environment variables with sensible defaults.
"""
import os
from pathlib import Path
from dotenv import load_dotenv

# Load .env file if present
load_dotenv()


def _parse_int_list(value: str) -> list:
    if not value:
        return []
    return [v.strip() for v in value.split(",") if v.strip()]


class Settings:
    """Application settings sourced from environment variables."""

    # Server
    PORT: int = int(os.getenv("PORT", "3000"))
    HOST: str = os.getenv("HOST", "0.0.0.0")

    # Security - API Key
    API_KEY: str = os.getenv("API_KEY", "")
    API_KEYS_ALLOWED: list = [
        k.strip() for k in os.getenv("API_KEYS_ALLOWED", "").split(",") if k.strip()
    ]

    # Playwright / browser
    HEADLESS: bool = os.getenv("HEADLESS", "true").lower() == "true"
    USE_HEADLESS_OLD: bool = os.getenv("USE_HEADLESS_OLD", "true").lower() == "true"
    BROWSER_TIMEOUT_MS: int = int(os.getenv("BROWSER_TIMEOUT_MS", "45000"))
    SCREENSHOT_ON_ERROR: bool = os.getenv("SCREENSHOT_ON_ERROR", "false").lower() == "true"

    # Stealth
    USE_STEALTH_PLUGIN: bool = os.getenv("USE_STEALTH_PLUGIN", "true").lower() == "true"
    PROFILE_DIR: str = os.getenv("PROFILE_DIR", "./data/profiles")
    NUM_PROFILES: int = int(os.getenv("NUM_PROFILES", "5"))
    REQUESTS_PER_PROFILE: int = int(os.getenv("REQUESTS_PER_PROFILE", "15"))

    # -------------------------------------------------------------------------
    # SMART RATE LIMITER (Anti-Ban)
    # -------------------------------------------------------------------------
    # Min/max random delay between requests (milliseconds)
    RATE_LIMIT_SHOPEE_MIN_MS: int = int(os.getenv("RATE_LIMIT_SHOPEE_MIN_MS", "3000"))  # 3s
    RATE_LIMIT_SHOPEE_MAX_MS: int = int(os.getenv("RATE_LIMIT_SHOPEE_MAX_MS", "7000"))  # 7s
    RATE_LIMIT_TIKTOK_MIN_MS: int = int(os.getenv("RATE_LIMIT_TIKTOK_MIN_MS", "5000"))   # 5s
    RATE_LIMIT_TIKTOK_MAX_MS: int = int(os.getenv("RATE_LIMIT_TIKTOK_MAX_MS", "10000"))  # 10s

    # Hourly quotas (auto-pause if exceeded until next hour)
    HOURLY_LIMIT_SHOPEE: int = int(os.getenv("HOURLY_LIMIT_SHOPEE", "20"))
    HOURLY_LIMIT_TIKTOK: int = int(os.getenv("HOURLY_LIMIT_TIKTOK", "10"))

    # Natural schedule: only run between these hours (server local time / Asia/Jakarta)
    SCHEDULE_ACTIVE_HOUR_START: int = int(os.getenv("SCHEDULE_ACTIVE_HOUR_START", "6"))   # 06:00
    SCHEDULE_ACTIVE_HOUR_END: int = int(os.getenv("SCHEDULE_ACTIVE_HOUR_END", "23"))      # 23:00
    SCHEDULE_ENABLED: bool = os.getenv("SCHEDULE_ENABLED", "true").lower() == "true"

    # Longer "sleep" windows - percentage chance to take a long break (simulate human rest)
    LONG_BREAK_CHANCE: float = float(os.getenv("LONG_BREAK_CHANCE", "0.05"))  # 5% chance after each req
    LONG_BREAK_MIN_S: float = float(os.getenv("LONG_BREAK_MIN_S", "30"))
    LONG_BREAK_MAX_S: float = float(os.getenv("LONG_BREAK_MAX_S", "180"))

    # Human-like behavior timings
    WARMUP_ENABLED: bool = os.getenv("WARMUP_ENABLED", "true").lower() == "true"
    WARMUP_MIN_S: float = float(os.getenv("WARMUP_MIN_S", "2.0"))
    WARMUP_MAX_S: float = float(os.getenv("WARMUP_MAX_S", "5.0"))
    READ_PAUSE_MIN_S: float = float(os.getenv("READ_PAUSE_MIN_S", "1.0"))
    READ_PAUSE_MAX_S: float = float(os.getenv("READ_PAUSE_MAX_S", "3.0"))
    MIN_DELAY_S: float = float(os.getenv("MIN_DELAY_S", "1.0"))
    MAX_DELAY_S: float = float(os.getenv("MAX_DELAY_S", "3.0"))

    # -------------------------------------------------------------------------
    # CIRCUIT BREAKER
    # -------------------------------------------------------------------------
    # Block platform for this many seconds after a hard 403/429
    CIRCUIT_BREAKER_SECONDS: int = int(os.getenv("CIRCUIT_BREAKER_SECONDS", "600"))
    # Failure-window circuit breaker: block for this long if FAILURE_WINDOW_THRESHOLD failures happen in FAILURE_WINDOW_SECONDS
    CIRCUIT_WINDOW_SECONDS: int = int(os.getenv("CIRCUIT_WINDOW_SECONDS", "600"))   # 10 min window
    CIRCUIT_WINDOW_THRESHOLD: int = int(os.getenv("CIRCUIT_WINDOW_THRESHOLD", "3"))  # 3 failures
    CIRCUIT_BLOCK_SECONDS: int = int(os.getenv("CIRCUIT_BLOCK_SECONDS", "3600"))     # block 1 hour

    # Retry
    MAX_RETRIES: int = int(os.getenv("MAX_RETRIES", "3"))
    BACKOFF_BASE_S: float = float(os.getenv("BACKOFF_BASE_S", "2.0"))

    # Safety
    MAX_PAGES_PER_SEED: int = int(os.getenv("MAX_PAGES_PER_SEED", "3"))
    # Async concurrency: max number of simultaneous in-flight scrape pages per platform
    MAX_CONCURRENT_PAGES: int = int(os.getenv("MAX_CONCURRENT_PAGES", "2"))

    # -------------------------------------------------------------------------
    # Proxy (pool supported - comma separated list for rotation)
    # -------------------------------------------------------------------------
    PROXY_SERVER: str = os.getenv("PROXY_SERVER", "")
    PROXY_USERNAME: str = os.getenv("PROXY_USERNAME", "")
    PROXY_PASSWORD: str = os.getenv("PROXY_PASSWORD", "")
    PROXY_POOL: list = _parse_int_list(os.getenv("PROXY_POOL", ""))  # comma-separated proxy URLs

    # -------------------------------------------------------------------------
    # SMART CACHE (dynamic TTL based on product popularity)
    # -------------------------------------------------------------------------
    # TTL in hours per tier:
    CACHE_TTL_HOT_HOURS: int = int(os.getenv("CACHE_TTL_HOT_HOURS", "2"))       # sold > HOT_THRESHOLD
    CACHE_TTL_MEDIUM_HOURS: int = int(os.getenv("CACHE_TTL_MEDIUM_HOURS", "6"))  # sold > MEDIUM_THRESHOLD
    CACHE_TTL_COLD_HOURS: int = int(os.getenv("CACHE_TTL_COLD_HOURS", "24"))     # sold <= MEDIUM_THRESHOLD
    CACHE_HOT_THRESHOLD: int = int(os.getenv("CACHE_HOT_THRESHOLD", "1000"))
    CACHE_MEDIUM_THRESHOLD: int = int(os.getenv("CACHE_MEDIUM_THRESHOLD", "100"))
    # Legacy/default (used for list items without sold info)
    CACHE_TTL_HOURS: int = int(os.getenv("CACHE_TTL_HOURS", "6"))

    # SQLite path
    SQLITE_PATH: str = os.getenv("SQLITE_PATH", str(Path(__file__).parent.parent / "data" / "cache.db"))

    # Database type: "sqlite" (default) or "mysql"
    DB_TYPE: str = os.getenv("DB_TYPE", "sqlite").lower()
    # MySQL/MariaDB connection settings (only used when DB_TYPE=mysql)
    MYSQL_HOST: str = os.getenv("MYSQL_HOST", "127.0.0.1")
    MYSQL_PORT: int = int(os.getenv("MYSQL_PORT", "3306"))
    MYSQL_USER: str = os.getenv("MYSQL_USER", "scraper")
    MYSQL_PASSWORD: str = os.getenv("MYSQL_PASSWORD", "")
    MYSQL_DATABASE: str = os.getenv("MYSQL_DATABASE", "scraper_cache")
    # Full SQLAlchemy URL (overrides the above if set)
    MYSQL_URL: str = os.getenv("MYSQL_URL", "")

    # -------------------------------------------------------------------------
    # CAPTCHA solving (optional, e.g. 2captcha / capsolver)
    # -------------------------------------------------------------------------
    CAPTCHA_SOLVER_API_KEY: str = os.getenv("CAPTCHA_SOLVER_API_KEY", "")
    CAPTCHA_SOLVER_PROVIDER: str = os.getenv("CAPTCHA_SOLVER_PROVIDER", "2captcha")  # 2captcha/capsolver
    CAPTCHA_MAX_BUDGET_PER_DAY: float = float(os.getenv("CAPTCHA_MAX_BUDGET_PER_DAY", "0"))  # USD, 0 = disabled

    # -------------------------------------------------------------------------
    # Alerting
    # -------------------------------------------------------------------------
    ALERT_WEBHOOK_URL: str = os.getenv("ALERT_WEBHOOK_URL", "")
    ALERT_ON_CAPTCHA: bool = os.getenv("ALERT_ON_CAPTCHA", "true").lower() == "true"
    ALERT_ON_CIRCUIT_OPEN: bool = os.getenv("ALERT_ON_CIRCUIT_OPEN", "true").lower() == "true"
    ALERT_ON_HOURLY_LIMIT: bool = os.getenv("ALERT_ON_HOURLY_LIMIT", "true").lower() == "true"
    ALERT_ON_LOW_SUCCESS_RATE: bool = os.getenv("ALERT_ON_LOW_SUCCESS_RATE", "true").lower() == "true"
    SUCCESS_RATE_WARN_THRESHOLD: float = float(os.getenv("SUCCESS_RATE_WARN_THRESHOLD", "0.7"))

    # Logging
    LOG_LEVEL: str = os.getenv("LOG_LEVEL", "info").upper()
    LOG_DIR: str = os.getenv("LOG_DIR", str(Path(__file__).parent.parent / "logs"))

    # User agents pool (realistic Chrome/Firefox/Safari - updated regularly)
    USER_AGENTS = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/127.0.0.0 Safari/537.36",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.6 Safari/605.1.15",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:130.0) Gecko/20100101 Firefox/130.0",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36 Edg/126.0.0.0",
    ]

    VIEWPORTS = [
        {"width": 1920, "height": 1080},
        {"width": 1366, "height": 768},
        {"width": 1536, "height": 864},
        {"width": 1440, "height": 900},
        {"width": 1680, "height": 1050},
        {"width": 1280, "height": 720},
    ]

    # Marketplace base URLs
    SHOPEE_BASE_URL = "https://shopee.co.id"
    TIKTOK_SHOP_BASE_URL = "https://shop.tiktok.com"
    TIKTOK_SEARCH_URL = "https://www.tiktok.com/search/video"

    def get_proxy_config(self) -> dict | None:
        """Return Playwright-compatible proxy config, or None if not set."""
        server = self.PROXY_SERVER
        # Rotate from pool if configured
        if self.PROXY_POOL:
            import random
            server = random.choice(self.PROXY_POOL)
        if not server:
            return None
        cfg = {"server": server}
        if self.PROXY_USERNAME and self.PROXY_PASSWORD:
            cfg["username"] = self.PROXY_USERNAME
            cfg["password"] = self.PROXY_PASSWORD
        return cfg

    def rate_limit_range_ms(self, platform: str) -> tuple[int, int]:
        """Return (min_ms, max_ms) between-request range for a platform."""
        if platform == "shopee":
            return self.RATE_LIMIT_SHOPEE_MIN_MS, self.RATE_LIMIT_SHOPEE_MAX_MS
        if platform == "tiktok":
            return self.RATE_LIMIT_TIKTOK_MIN_MS, self.RATE_LIMIT_TIKTOK_MAX_MS
        return 3000, 7000

    def hourly_limit(self, platform: str) -> int:
        if platform == "shopee":
            return self.HOURLY_LIMIT_SHOPEE
        if platform == "tiktok":
            return self.HOURLY_LIMIT_TIKTOK
        return 20

    def cache_ttl_for_sold(self, sold_count: int) -> int:
        """Return cache TTL in seconds based on sold_count."""
        hours = self.CACHE_TTL_HOURS  # default
        if sold_count is not None:
            if sold_count >= self.CACHE_HOT_THRESHOLD:
                hours = self.CACHE_TTL_HOT_HOURS
            elif sold_count >= self.CACHE_MEDIUM_THRESHOLD:
                hours = self.CACHE_TTL_MEDIUM_HOURS
            else:
                hours = self.CACHE_TTL_COLD_HOURS
        return hours * 3600


settings = Settings()
