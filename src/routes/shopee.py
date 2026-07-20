"""
Shopee API routes.
"""
import time
from typing import Optional
from urllib.parse import unquote

from fastapi import APIRouter, Query, Request

from src.cache.factory import cache
from src.scrapers.base import (
    BlockedError,
    CaptchaError,
    ParseError,
    RateLimitedError,
)
from src.scrapers.shopee_scraper import ShopeeScraper
from src.utils.logger import log, time_ms
from src.utils.rate_limiter import limiter
from src.utils.response_parser import build_list_response, build_detail_response, error_response

router = APIRouter(prefix="/api/shopee", tags=["shopee"])
scraper = ShopeeScraper()


def _record_and_respond(platform: str, start: float, cache_hit: bool, success: bool):
    duration = time_ms() - start
    cache.record_request(cache_hit=cache_hit, duration_ms=duration, success=success)


@router.get("/list")
async def list_products(
    request: Request,
    seed_type: str = Query(..., pattern="^(keyword|category_url|shop_url)$"),
    keyword: Optional[str] = Query(None),
    url: Optional[str] = Query(None),
    page: int = Query(1, ge=1, le=10),
):
    """List products from Shopee."""
    start = time_ms()
    seed_value = keyword or (unquote(url) if url else "")

    if seed_type == "keyword" and not keyword:
        return error_response("keyword is required when seed_type=keyword", "BAD_REQUEST")
    if seed_type in ("category_url", "shop_url") and not url:
        return error_response("url is required for this seed_type", "BAD_REQUEST")
    if page > settings_max_pages():
        return error_response(f"max page={settings_max_pages()} for safety", "BAD_REQUEST")

    try:
        await limiter.acquire("shopee")
        cache.record_platform_request("shopee")

        if seed_type == "keyword":
            result = await scraper.with_retry(scraper.list_keyword, keyword, page)
        elif seed_type == "category_url":
            result = await scraper.with_retry(scraper.list_category_url, unquote(url), page)
        else:
            result = await scraper.with_retry(scraper.list_shop_url, unquote(url), page)

        limiter.record_success("shopee")

        # Cache individual list items (dynamic TTL handled on read)
        for item in result.get("items", []):
            cache.upsert_product("shopee", item["product_id"], item, is_detail=False)

        duration = time_ms() - start
        log.info(f"[shopee] list ok items={len(result.get('items', []))}",
                 extra={"platform": "shopee", "endpoint": "list", "seed_type": seed_type,
                        "seed_value": seed_value, "duration_ms": duration,
                        "cache_hit": False, "item_count": len(result.get("items", []))})
        cache.record_request(cache_hit=False, duration_ms=duration, success=True)
        return result

    except CaptchaError as e:
        duration = time_ms() - start
        log.error(f"[shopee] captcha: {e}", extra={"platform": "shopee", "endpoint": "list", "error_message": str(e)})
        cache.record_request(cache_hit=False, duration_ms=duration, success=False)
        return error_response(str(e), error_code="CAPTCHA_REQUIRED")

    except (RateLimitedError, BlockedError) as e:
        duration = time_ms() - start
        code = "RATE_LIMITED" if isinstance(e, RateLimitedError) else "BLOCKED"
        log.error(f"[shopee] {code}: {e}", extra={"platform": "shopee", "endpoint": "list", "error_message": str(e)})
        cache.record_request(cache_hit=False, duration_ms=duration, success=False)
        return error_response(str(e), error_code=code)

    except ParseError as e:
        duration = time_ms() - start
        log.warning(f"[shopee] parse error: {e}", extra={"platform": "shopee", "endpoint": "list", "error_message": str(e)})
        cache.record_request(cache_hit=False, duration_ms=duration, success=False)
        return build_list_response("shopee", seed_type, seed_value or "", page, [], None, False, 0, False)

    except Exception as e:
        duration = time_ms() - start
        limiter.record_error("shopee")
        log.error(f"[shopee] list error: type={type(e).__name__} msg={e!r}", extra={"platform": "shopee", "endpoint": "list",
                                                       "error_message": str(e)}, exc_info=True)
        cache.record_request(cache_hit=False, duration_ms=duration, success=False)
        return error_response(f"scrape failed: {e!r}", error_code="SCRAPE_ERROR")


@router.get("/detail")
async def detail(request: Request, product_url: str = Query(...)):
    """Fetch product detail from Shopee (with dynamic cache TTL)."""
    start = time_ms()
    product_url = unquote(product_url)
    pid = _extract_shopee_pid(product_url)
    cache_key = f"detail:{pid}" if pid else None

    # Check cache (dynamic TTL based on sold_count)
    if cache_key:
        cached = cache.get_product("shopee", cache_key)
        if cached:
            duration = time_ms() - start
            log.info("[shopee] detail cache hit",
                     extra={"platform": "shopee", "endpoint": "detail", "product_url": product_url,
                            "duration_ms": duration, "cache_hit": True})
            cache.record_request(cache_hit=True, duration_ms=duration, success=True)
            cache.record_platform_request("shopee")
            return build_detail_response("shopee", cached, cached=True, fetch_time_ms=int(duration))

    try:
        await limiter.acquire("shopee")
        cache.record_platform_request("shopee")
        result = await scraper.with_retry(scraper.detail, product_url)
        limiter.record_success("shopee")

        data = result["data"]
        if data.get("product_id"):
            cache.upsert_product("shopee", f"detail:{data['product_id']}", data, is_detail=True)

        duration = time_ms() - start
        log.info("[shopee] detail ok", extra={"platform": "shopee", "endpoint": "detail",
                                               "product_url": product_url, "duration_ms": duration, "cache_hit": False})
        cache.record_request(cache_hit=False, duration_ms=duration, success=True)
        result["meta"]["cached"] = False
        result["meta"]["fetch_time_ms"] = int(duration)
        return result

    except CaptchaError as e:
        duration = time_ms() - start
        log.error(f"[shopee] captcha: {e}", extra={"platform": "shopee", "endpoint": "detail",
                                                    "product_url": product_url, "error_message": str(e)})
        cache.record_request(cache_hit=False, duration_ms=duration, success=False)
        return error_response(str(e), "CAPTCHA_REQUIRED")

    except (RateLimitedError, BlockedError) as e:
        duration = time_ms() - start
        code = "RATE_LIMITED" if isinstance(e, RateLimitedError) else "BLOCKED"
        log.error(f"[shopee] {code}: {e}", extra={"platform": "shopee", "endpoint": "detail",
                                                    "product_url": product_url, "error_message": str(e)})
        cache.record_request(cache_hit=False, duration_ms=duration, success=False)
        return error_response(str(e), code)

    except Exception as e:
        duration = time_ms() - start
        limiter.record_error("shopee")
        log.error(f"[shopee] detail error: {e}", extra={"platform": "shopee", "endpoint": "detail",
                                                         "product_url": product_url, "error_message": str(e)}, exc_info=True)
        cache.record_request(cache_hit=False, duration_ms=duration, success=False)
        return error_response(f"detail failed: {e}", "SCRAPE_ERROR")


def settings_max_pages() -> int:
    from src.config import settings
    return settings.MAX_PAGES_PER_SEED


def _extract_shopee_pid(url: str) -> Optional[str]:
    import re as _re
    m = _re.search(r"product-i\.(\d+)\.(\d+)", url)
    if m:
        return m.group(2)
    m = _re.search(r"item/(\d+)/(\d+)", url)
    if m:
        return m.group(2)
    m = _re.search(r"-i\.(\d+)\.(\d+)", url)
    if m:
        return m.group(2)
    return None
