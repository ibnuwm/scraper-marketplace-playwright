"""
TikTok Shop API routes.
"""
import re
import time
from typing import Optional
from urllib.parse import unquote

from fastapi import APIRouter, Query, Request

from src.cache.factory import cache
from src.config import settings
from src.scrapers.base import BlockedError, CaptchaError, ParseError, RateLimitedError
from src.scrapers.tiktok_scraper import TiktokScraper
from src.utils.logger import log, time_ms
from src.utils.rate_limiter import limiter
from src.utils.response_parser import build_list_response, build_detail_response, error_response

router = APIRouter(prefix="/api/tiktok", tags=["tiktok"])
scraper = TiktokScraper()


@router.get("/list")
async def list_products(
    request: Request,
    seed_type: str = Query(..., pattern="^(keyword|category_url|shop_url)$"),
    keyword: Optional[str] = Query(None),
    url: Optional[str] = Query(None),
    page: int = Query(1, ge=1, le=10),
):
    start = time_ms()
    seed_value = keyword or (unquote(url) if url else "")

    if seed_type == "keyword" and not keyword:
        return error_response("keyword is required when seed_type=keyword", "BAD_REQUEST")
    if seed_type in ("category_url", "shop_url") and not url:
        return error_response("url is required for this seed_type", "BAD_REQUEST")
    if page > settings.MAX_PAGES_PER_SEED:
        return error_response(f"max page={settings.MAX_PAGES_PER_SEED} for safety", "BAD_REQUEST")

    try:
        await limiter.acquire("tiktok")
        cache.record_platform_request("tiktok")

        if seed_type == "keyword":
            result = await scraper.with_retry(scraper.list_keyword, keyword, page)
        elif seed_type == "category_url":
            result = await scraper.with_retry(scraper.list_category_url, unquote(url), page)
        else:
            result = await scraper.with_retry(scraper.list_shop_url, unquote(url), page)

        limiter.record_success("tiktok")

        for item in result.get("items", []):
            cache.upsert_product("tiktok", item["product_id"], item, is_detail=False)

        duration = time_ms() - start
        log.info(f"[tiktok] list ok items={len(result.get('items', []))}",
                 extra={"platform": "tiktok", "endpoint": "list", "seed_type": seed_type,
                        "seed_value": seed_value, "duration_ms": duration, "cache_hit": False,
                        "item_count": len(result.get("items", []))})
        cache.record_request(cache_hit=False, duration_ms=duration, success=True)
        return result

    except CaptchaError as e:
        duration = time_ms() - start
        log.error(f"[tiktok] captcha: {e}", extra={"platform": "tiktok", "endpoint": "list", "error_message": str(e)})
        cache.record_request(cache_hit=False, duration_ms=duration, success=False)
        return error_response(str(e), "CAPTCHA_REQUIRED")

    except (RateLimitedError, BlockedError) as e:
        duration = time_ms() - start
        code = "RATE_LIMITED" if isinstance(e, RateLimitedError) else "BLOCKED"
        log.error(f"[tiktok] {code}: {e}", extra={"platform": "tiktok", "endpoint": "list", "error_message": str(e)})
        cache.record_request(cache_hit=False, duration_ms=duration, success=False)
        return error_response(str(e), code)

    except ParseError as e:
        duration = time_ms() - start
        log.warning(f"[tiktok] parse error: {e}", extra={"platform": "tiktok", "endpoint": "list", "error_message": str(e)})
        cache.record_request(cache_hit=False, duration_ms=duration, success=False)
        return build_list_response("tiktok", seed_type, seed_value or "", page, [], None, False, 0, False)

    except Exception as e:
        duration = time_ms() - start
        limiter.record_error("tiktok")
        log.error(f"[tiktok] list error: type={type(e).__name__} msg={e!r}", extra={"platform": "tiktok", "endpoint": "list",
                                                       "error_message": str(e)}, exc_info=True)
        cache.record_request(cache_hit=False, duration_ms=duration, success=False)
        return error_response(f"scrape failed: {e!r}", "SCRAPE_ERROR")


@router.get("/detail")
async def detail(request: Request, product_url: str = Query(...)):
    start = time_ms()
    product_url = unquote(product_url)
    pid = _extract_tiktok_pid(product_url)
    cache_key = f"detail:{pid}" if pid else None

    if cache_key:
        cached = cache.get_product("tiktok", cache_key)
        if cached:
            duration = time_ms() - start
            log.info("[tiktok] detail cache hit",
                     extra={"platform": "tiktok", "endpoint": "detail", "product_url": product_url,
                            "duration_ms": duration, "cache_hit": True})
            cache.record_request(cache_hit=True, duration_ms=duration, success=True)
            cache.record_platform_request("tiktok")
            return build_detail_response("tiktok", cached, cached=True, fetch_time_ms=int(duration))

    try:
        await limiter.acquire("tiktok")
        cache.record_platform_request("tiktok")
        result = await scraper.with_retry(scraper.detail, product_url)
        limiter.record_success("tiktok")

        data = result["data"]
        if data.get("product_id"):
            cache.upsert_product("tiktok", f"detail:{data['product_id']}", data, is_detail=True)

        duration = time_ms() - start
        log.info("[tiktok] detail ok", extra={"platform": "tiktok", "endpoint": "detail",
                                               "product_url": product_url, "duration_ms": duration, "cache_hit": False})
        cache.record_request(cache_hit=False, duration_ms=duration, success=True)
        result["meta"]["cached"] = False
        result["meta"]["fetch_time_ms"] = int(duration)
        return result

    except CaptchaError as e:
        duration = time_ms() - start
        log.error(f"[tiktok] captcha: {e}", extra={"platform": "tiktok", "endpoint": "detail",
                                                    "product_url": product_url, "error_message": str(e)})
        cache.record_request(cache_hit=False, duration_ms=duration, success=False)
        return error_response(str(e), "CAPTCHA_REQUIRED")

    except (RateLimitedError, BlockedError) as e:
        duration = time_ms() - start
        code = "RATE_LIMITED" if isinstance(e, RateLimitedError) else "BLOCKED"
        log.error(f"[tiktok] {code}: {e}", extra={"platform": "tiktok", "endpoint": "detail",
                                                    "product_url": product_url, "error_message": str(e)})
        cache.record_request(cache_hit=False, duration_ms=duration, success=False)
        return error_response(str(e), code)

    except Exception as e:
        duration = time_ms() - start
        limiter.record_error("tiktok")
        log.error(f"[tiktok] detail error: type={type(e).__name__} msg={e!r}", extra={"platform": "tiktok", "endpoint": "detail",
                                                         "product_url": product_url, "error_message": str(e)}, exc_info=True)
        cache.record_request(cache_hit=False, duration_ms=duration, success=False)
        return error_response(f"detail failed: {e!r}", "SCRAPE_ERROR")


def _extract_tiktok_pid(url: str) -> Optional[str]:
    for pat in (r"/product/(\d+)", r"/view/product/(\d+)", r"[?&]product_id=(\d+)", r"[?&]pid=(\d+)"):
        m = re.search(pat, url)
        if m:
            return m.group(1)
    return None
