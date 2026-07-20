"""
FastAPI entrypoint (v1.2 - production anti-ban hardened).
"""
import atexit
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from src.cache.factory import cache
from src.config import settings
from src.routes import shopee, tiktok
from src.scrapers.base import BaseScraper
from src.scrapers.shopee_scraper import ShopeeScraper
from src.scrapers.tiktok_scraper import TiktokScraper
from src.utils.auth import verify_api_key
from src.utils.logger import log


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("=" * 60)
    log.info("Scraper service starting up...")

    # Startup banner with warnings
    if settings.API_KEY or settings.API_KEYS_ALLOWED:
        log.info(f"API Key auth ENABLED")
    else:
        log.warning("SECURITY: API Key auth DISABLED (dev mode only!)")

    if settings.get_proxy_config():
        log.info(f"Proxy: {settings.get_proxy_config()['server']}")
        if settings.PROXY_POOL:
            log.info(f"Proxy pool size: {len(settings.PROXY_POOL)}")
    else:
        log.warning("No proxy configured! Will likely be blocked on VPS.")

    if settings.SCHEDULE_ENABLED:
        log.info(f"Active hours: {settings.SCHEDULE_ACTIVE_HOUR_START}:00 - {settings.SCHEDULE_ACTIVE_HOUR_END}:00")

    try:
        await BaseScraper.start()
    except Exception as e:
        log.error(f"Failed to launch Playwright: type={type(e).__name__} msg={e!r}", exc_info=True)

    log.info(f"Listening on {settings.HOST}:{settings.PORT}")
    log.info("=" * 60)
    yield
    log.info("Shutting down...")
    try:
        await ShopeeScraper.stop()
        await TiktokScraper.stop()
    except Exception:
        pass
    cache.close()
    log.info("Shutdown complete.")


app = FastAPI(
    title="Marketplace Scraper Service",
    description="Production-grade scraper for Shopee & TikTok Shop with full anti-ban protections",
    version="1.2.0",
    lifespan=lifespan,
)

# Register routes (protected by API key)
app.include_router(shopee.router, dependencies=[Depends(verify_api_key)])
app.include_router(tiktok.router, dependencies=[Depends(verify_api_key)])


# ---------- global exception handler ----------
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    log.error(f"Unhandled exception: {exc}",
              extra={"url": str(request.url), "error_message": str(exc)}, exc_info=True)
    cache.record_error()
    return JSONResponse(
        status_code=500,
        content={"success": False, "error": {"code": "INTERNAL_ERROR", "message": str(exc)}},
    )


# ---------- meta endpoints ----------
@app.get("/health", tags=["meta"])
async def health():
    from src.utils.rate_limiter import limiter
    last_error = None
    cb_info = {}
    for p in ("shopee", "tiktok"):
        until = limiter.circuit_open_until(p)
        if until:
            last_error = f"{p} circuit breaker open until {int(until)}"
            cb_info[p] = {"open_until": int(until)}

    return {
        "status": "healthy",
        "uptime_seconds": int(time.time() - cache.start_time()),
        "cache_size": cache.cache_size(),
        "playwright_ready": BaseScraper.is_ready(),
        "last_error": last_error,
        "circuit_breakers": cb_info,
        "proxy_configured": bool(settings.get_proxy_config()),
        "api_key_auth": bool(settings.API_KEY or settings.API_KEYS_ALLOWED),
        "schedule_active_hours": (
            f"{settings.SCHEDULE_ACTIVE_HOUR_START:02d}:00-{settings.SCHEDULE_ACTIVE_HOUR_END:02d}:00"
            if settings.SCHEDULE_ENABLED else "disabled (24/7 - NOT recommended)"
        ),
    }


@app.get("/stats", tags=["meta"], dependencies=[Depends(verify_api_key)])
async def stats():
    base = cache.stats()
    base["requests_by_platform"] = cache.platform_counts()
    return base


@app.get("/metrics", tags=["meta"], dependencies=[Depends(verify_api_key)])
async def metrics():
    """
    Detailed anti-ban / reliability metrics.
    Useful for Prometheus/Grafana or n8n monitoring.
    """
    from src.utils.rate_limiter import limiter
    base = cache.stats()
    platform_metrics = limiter.metrics()
    alerts = []
    for p, m in platform_metrics.items():
        if m["success_rate"] < settings.SUCCESS_RATE_WARN_THRESHOLD and m["total_requests"] >= 10:
            alerts.append(f"{p} success rate {m['success_rate']:.0%} below threshold")
        if m["circuit_open_until"] is not None:
            alerts.append(f"{p} circuit breaker open until {m['circuit_open_until']}")
        if m["block_count"] > 0:
            alerts.append(f"{p} blocked {m['block_count']} times")
    return {
        "global": base,
        "per_platform": platform_metrics,
        "alerts": alerts,
        "success_rate_threshold": settings.SUCCESS_RATE_WARN_THRESHOLD,
        "config": {
            "hourly_limit_shopee": settings.HOURLY_LIMIT_SHOPEE,
            "hourly_limit_tiktok": settings.HOURLY_LIMIT_TIKTOK,
            "rate_limits": {
                "shopee_ms": [settings.RATE_LIMIT_SHOPEE_MIN_MS, settings.RATE_LIMIT_SHOPEE_MAX_MS],
                "tiktok_ms": [settings.RATE_LIMIT_TIKTOK_MIN_MS, settings.RATE_LIMIT_TIKTOK_MAX_MS],
            },
            "proxy_pool_size": len(settings.PROXY_POOL) + (1 if settings.PROXY_SERVER else 0),
        },
    }


@app.post("/admin/reset", tags=["admin"], dependencies=[Depends(verify_api_key)])
async def admin_reset(platform: str | None = None, clear_burnt_proxies: bool = True, reset_circuits: bool = True):
    """
    Admin helper: reset circuit breakers and/or clear burnt proxy list.
    Useful after solving a captcha manually, switching proxy IPs, or recovering
    from a temporary ban.
    """
    from src.utils.browser_pool import pool
    from src.utils.rate_limiter import limiter
    platforms = [platform] if platform else ["shopee", "tiktok"]
    reset_circuits_list = []
    for p in platforms:
        state = limiter._state(p)
        if reset_circuits:
            state.circuit_open_until = 0.0
            state.window_circuit_open_until = 0.0
            state.failure_timestamps.clear()
            reset_circuits_list.append(p)
    burnt_cleared = 0
    if clear_burnt_proxies:
        burnt_cleared = pool.burnt_count()
        pool._burnt_proxies.clear()
    return {
        "success": True,
        "reset_circuits": reset_circuits_list,
        "burnt_proxies_cleared": burnt_cleared,
    }


@app.post("/admin/playwright/restart", tags=["admin"], dependencies=[Depends(verify_api_key)])
async def admin_restart_browser():
    """Force restart the Playwright browser (useful if it gets into a bad state)."""
    try:
        await BaseScraper.stop()
        await BaseScraper.start()
        return {"success": True, "message": "Browser restarted"}
    except Exception as e:
        return {"success": False, "error": str(e)}


@app.get("/", tags=["meta"])
async def root():
    return {
        "service": "marketplace-scraper",
        "version": "1.2.0",
        "auth_required": bool(settings.API_KEY or settings.API_KEYS_ALLOWED),
        "anti_ban_features": [
            "smart_random_delay",
            "user_agent_rotation",
            "viewport_randomization",
            "playwright_stealth",
            "human_warmup_scroll_mouse",
            "realistic_headers",
            "natural_schedule",
            "hourly_quotas",
            "circuit_breakers",
            "dynamic_cache_ttl",
            "proxy_pool_support",
            "captcha_detection_iframe_keyword",
        ],
        "endpoints": [
            "GET /api/shopee/list",
            "GET /api/shopee/detail",
            "GET /api/tiktok/list",
            "GET /api/tiktok/detail",
            "GET /health",
            "GET /stats (X-API-Key)",
            "GET /metrics (X-API-Key)",
        ],
    }


def _atexit_cleanup():
    try:
        cache.close()
    except Exception:
        pass


atexit.register(_atexit_cleanup)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("src.main:app", host=settings.HOST, port=settings.PORT, reload=False)
