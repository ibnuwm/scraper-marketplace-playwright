"""
Shopee Indonesia scraper.

Strategy:
1. Navigate to the target (search / category / shop / product) URL.
2. Intercept XHR responses matching the internal Shopee API patterns
   (/api/v4/search/search_items, /api/v4/item/get, etc.).
3. Map the returned JSON into our standard schema.
4. If the interception fails (network blocked, bot-check page), fall back to
   parsing the embedded `window.__INITIAL_STATE__` / `__NEXT_DATA__` blob in HTML.
5. Map prices: Shopee stores IDR multiplied by 100_000.
"""
import json
import re
import time
from typing import Any, Dict, List, Optional, Pattern
from urllib.parse import quote_plus

from playwright.async_api import BrowserContext, Page

from src.config import settings
from src.scrapers.base import (
    BaseScraper,
    CaptchaError,
    ParseError,
    RateLimitedError,
)
from src.utils.logger import log
from src.utils.response_parser import (
    build_detail_response,
    build_list_response,
    clean_description,
    normalize_price,
    safe_float,
    safe_int,
)


# API endpoints we intercept
_LIST_SEARCH_RE: Pattern = re.compile(r"api/v4/search/search_items", re.I)
_LIST_RECS_RE: Pattern = re.compile(r"api/v4/recommend/recommend", re.I)
_LIST_SHOP_RE: Pattern = re.compile(r"api/v4/recommend/shop_tab_feed", re.I)
_DETAIL_RE: Pattern = re.compile(r"api/v4/item/get", re.I)
_CATEGORY_RE: Pattern = re.compile(r"api/v4/search/search_items", re.I)


class ShopeeScraper(BaseScraper):
    PLATFORM = "shopee"
    LIST_API_PATTERNS = [_LIST_SEARCH_RE, _LIST_RECS_RE, _LIST_SHOP_RE, _CATEGORY_RE]
    DETAIL_API_PATTERNS = [_DETAIL_RE]

    BASE = settings.SHOPEE_BASE_URL

    # -------- list builders --------
    def _search_url(self, keyword: str, page: int) -> str:
        newest = max(0, (page - 1)) * 50
        return (
            f"{self.BASE}/search?keyword={quote_plus(keyword)}"
            f"&page={page-1}&newest={newest}&sortBy=sales"
        )

    def _shop_url(self, url: str, page: int) -> str:
        sep = "&" if "?" in url else "?"
        if "page" not in url:
            return f"{url}{sep}page={page-1}&sortBy=pop"
        return url

    def _category_url(self, url: str, page: int) -> str:
        sep = "&" if "?" in url else "?"
        if "page" not in url:
            newest = max(0, (page - 1)) * 50
            return f"{url}{sep}page={page-1}&newest={newest}"
        return url

    # -------- public list entrypoints --------
    async def list_keyword(self, keyword: str, page: int = 1) -> Dict[str, Any]:
        url = self._search_url(keyword, page)
        return await self._scrape_list(
            seed_type="keyword",
            seed_value=keyword,
            page=page,
            url=url,
        )

    async def list_category_url(self, url: str, page: int = 1) -> Dict[str, Any]:
        target = self._category_url(url, page)
        return await self._scrape_list(
            seed_type="category_url",
            seed_value=url,
            page=page,
            url=target,
        )

    async def list_shop_url(self, url: str, page: int = 1) -> Dict[str, Any]:
        target = self._shop_url(url, page)
        return await self._scrape_list(
            seed_type="shop_url",
            seed_value=url,
            page=page,
            url=target,
        )

    # -------- detail --------
    async def detail(self, product_url: str) -> Dict[str, Any]:
        start = time.monotonic() * 1000.0
        url = product_url if product_url.startswith("http") else self.BASE + product_url
        parsed = await self._scrape_detail_raw(url)
        data = self._map_detail(parsed, url)
        fetch_ms = int(time.monotonic() * 1000.0 - start)
        return build_detail_response(
            platform=self.PLATFORM,
            data=data,
            cached=False,
            fetch_time_ms=fetch_ms,
        )

    # -------- core listing flow --------
    async def _scrape_list(
        self, seed_type: str, seed_value: str, page: int, url: str
    ) -> Dict[str, Any]:
        log.info(
            f"[shopee] list seed={seed_type}:{seed_value} page={page} url={url}",
            extra={
                "platform": "shopee",
                "endpoint": "list",
                "seed_type": seed_type,
                "seed_value": seed_value,
            },
        )

        context: BrowserContext = await self._new_context()
        try:
            page_obj: Page = await context.new_page()
            await self._apply_stealth(page_obj)

            # Register response interceptor BEFORE navigation
            api_data = await self._wait_for_json_response(
                page_obj,
                patterns=self.LIST_API_PATTERNS,
                timeout_ms=settings.BROWSER_TIMEOUT_MS,
            )

            # Navigate + warmup + captcha check
            await self._goto(page_obj, url)

            items: List[Dict[str, Any]] = []
            total_count = 0

            if api_data is None:
                log.warning("[shopee] JSON intercept failed; using fallback HTML parse",
                            extra={"platform": "shopee", "endpoint": "list"})
                api_data = await self._extract_initial_state(page_obj)

            if api_data:
                items, total_count = self._map_list_items(api_data)

            # Save profile for future reuse
            self._save_profile(context, self.PLATFORM)

            has_more = len(items) > 0 and page < settings.MAX_PAGES_PER_SEED
            next_page = page + 1 if has_more else None

            return build_list_response(
                platform=self.PLATFORM,
                seed_type=seed_type,
                seed_value=seed_value,
                page=page,
                items=items,
                next_page=next_page,
                has_more=has_more,
                total_items=total_count if total_count else len(items),
                cached=False,
            )
        finally:
            await context.close()

    async def _scrape_detail_raw(self, url: str) -> Dict[str, Any]:
        context = await self._new_context()
        try:
            page = await context.new_page()
            await self._apply_stealth(page)

            api_data = await self._wait_for_json_response(
                page,
                patterns=self.DETAIL_API_PATTERNS,
                timeout_ms=settings.BROWSER_TIMEOUT_MS,
            )

            await self._goto(page, url)

            if api_data is None:
                api_data = await self._extract_initial_state(page)
            if not api_data:
                raise ParseError(f"Could not retrieve product data from {url}")

            self._save_profile(context, self.PLATFORM)
            return api_data
        finally:
            await context.close()

    # -------- mappers --------
    def _map_list_items(self, data: Dict[str, Any]):
        items: List[Dict[str, Any]] = []
        total = safe_int(data.get("total_count", 0), 0)
        raw_items = data.get("items") or []
        for entry in raw_items:
            it = entry.get("item_basic") or entry.get("item") or entry
            if not it:
                continue
            try:
                product_id = str(it.get("itemid") or it.get("id"))
                shop_id = str(it.get("shopid") or it.get("shop_id") or "")
                title = it.get("name") or ""
                price_min = normalize_price(it.get("price_min") or it.get("price"))
                price_max = normalize_price(it.get("price_max") or it.get("price"))
                rating = safe_float((it.get("item_rating") or {}).get("rating_star", 0), 0.0)
                review_arr = (it.get("item_rating") or {}).get("rating_count", [0])
                review_count = safe_int(review_arr[0] if review_arr else 0)
                sold = safe_int(it.get("historical_sold") or it.get("sold") or 0)
                shop_name = it.get("shop_name") or ""
                image = it.get("image") or ""
                if image and not image.startswith("http"):
                    image = f"https://down-id.img.susercontent.com/file/{image}"
                product_url = f"{self.BASE}/product-i.{shop_id}.{product_id}"
                items.append({
                    "platform": self.PLATFORM,
                    "product_id": product_id,
                    "product_url": product_url,
                    "title": title,
                    "price_min": price_min,
                    "price_max": price_max if price_max >= price_min else price_min,
                    "rating": round(rating, 2),
                    "review_count": review_count,
                    "sold_count": sold,
                    "shop_id": shop_id,
                    "shop_name": shop_name,
                    "thumb_image": image,
                })
            except Exception as e:
                log.warning(f"[shopee] failed to map item: {e}", extra={"platform": "shopee"})
                continue
        return items, total

    def _map_detail(self, data: Dict[str, Any], url: str) -> Dict[str, Any]:
        # data may be wrapped like {error:0, item:{...}} or be the item directly
        item = data.get("item") if isinstance(data, dict) and "item" in data else data
        # Also try to locate inside nested __INITIAL_STATE__
        if not item or (isinstance(item, dict) and "itemid" not in item and "name" not in item):
            found = self._walk(item, ("itemid", "name"))
            if found:
                item = found
        if not item:
            raise ParseError("Empty detail payload")

        product_id = str(item.get("itemid") or item.get("id") or "")
        shop_id = str(item.get("shopid") or "")
        title = item.get("name") or ""
        price_min = normalize_price(item.get("price_min") or item.get("price"))
        price_max = normalize_price(item.get("price_max") or item.get("price"))
        rating = safe_float((item.get("item_rating") or {}).get("rating_star", 0), 0.0)
        rc_arr = (item.get("item_rating") or {}).get("rating_count", [0])
        review_count = safe_int(rc_arr[0] if rc_arr else 0)
        sold = safe_int(item.get("historical_sold") or item.get("sold") or 0)
        shop_name = item.get("shop_name") or ""
        desc = clean_description(item.get("description") or "")

        cats = item.get("categories") or []
        category = cats[-1].get("display_name", "") if cats and isinstance(cats[-1], dict) else (item.get("catname") or "")

        images = item.get("images") or []
        image_urls = [
            f"https://down-id.img.susercontent.com/file/{img}" if not img.startswith("http") else img
            for img in images if img
        ]

        video_urls: List[str] = []
        video_info = item.get("video_info") or {}
        for v in video_info.get("video_list") or []:
            vurl = v.get("default_format") or v.get("url")
            if vurl:
                video_urls.append(vurl)
        has_video = len(video_urls) > 0

        return {
            "platform": self.PLATFORM,
            "product_id": product_id,
            "product_url": url,
            "title": title,
            "price_min": price_min,
            "price_max": price_max if price_max >= price_min else price_min,
            "rating": round(rating, 2),
            "review_count": review_count,
            "sold_count": sold,
            "shop_id": shop_id,
            "shop_name": shop_name,
            "image_urls": image_urls,
            "video_urls": video_urls,
            "has_video": has_video,
            "description_snippet": desc,
            "category": category,
        }

    def _walk(self, obj: Any, keys: tuple) -> Optional[Dict[str, Any]]:
        """Recursively find a dict that contains all given keys."""
        if isinstance(obj, dict):
            if all(k in obj for k in keys):
                return obj
            for v in obj.values():
                r = self._walk(v, keys)
                if r is not None:
                    return r
        elif isinstance(obj, list):
            for v in obj:
                r = self._walk(v, keys)
                if r is not None:
                    return r
        return None

    # -------- fallback HTML parsing --------
    async def _extract_initial_state(self, page: Page) -> Optional[Dict[str, Any]]:
        try:
            raw = await page.evaluate(
                """
                () => {
                    if (window.__INITIAL_STATE__) return JSON.stringify(window.__INITIAL_STATE__);
                    if (window.__NEXT_DATA__)    return JSON.stringify(window.__NEXT_DATA__);
                    const el = document.getElementById('__NEXT_DATA__');
                    if (el) return el.textContent;
                    return null;
                }
                """
            )
            if raw:
                return json.loads(raw)
        except Exception as e:
            log.warning(f"[shopee] initial_state parse failed: {e}", extra={"platform": "shopee"})

        try:
            html = await page.content()
            for pat in (
                r"window\.__INITIAL_STATE__\s*=\s*(\{.*?\});\s*</script>",
                r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>',
            ):
                m = re.search(pat, html, re.S)
                if m:
                    return json.loads(m.group(1))
        except Exception:
            pass
        return None
