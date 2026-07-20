"""
TikTok Shop scraper.

Strategy:
1. Navigate to TikTok Shop's web search / category / shop / product page.
2. Intercept XHR responses matching internal TikTok Shop API patterns (e.g.
   `/api/shop/recommend/product/list/`, `/api/shop/product/detail/`).
3. Map JSON into our standard schema.
4. Fallback: parse embedded __UNIVERSAL_DATA_FOR_REHYDRATION__ from HTML.
5. Heavily stealth'd context (UA, viewport, web driver override, plugins/langs).

Note: TikTok Shop aggressively blocks datacenter IPs. Residential proxy is
strongly recommended. When we see a captcha/challenge we return CAPTCHA_REQUIRED
rather than retrying forever.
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
    safe_float,
    safe_int,
)


# TikTok Shop API patterns (broad match — shape shifts often)
_LIST_FEED_RE: Pattern = re.compile(r"api/shop/(recommend|search|feed|category)/product", re.I)
_LIST_GLOBAL_RE: Pattern = re.compile(r"api/(shop|search|product)/[^/]+/product/list", re.I)
_LIST_GENERAL_RE: Pattern = re.compile(r"product/search|search/product", re.I)
_DETAIL_RE: Pattern = re.compile(r"api/shop/product/detail", re.I)
_DETAIL_RE2: Pattern = re.compile(r"/product/detail|/product/get", re.I)
_DETAIL_RE3: Pattern = re.compile(r"product_id=", re.I)


class TiktokScraper(BaseScraper):
    PLATFORM = "tiktok"
    LIST_API_PATTERNS = [_LIST_FEED_RE, _LIST_GLOBAL_RE, _LIST_GENERAL_RE]
    DETAIL_API_PATTERNS = [_DETAIL_RE, _DETAIL_RE2, _DETAIL_RE3]

    BASE = "https://www.tiktok.com"
    SHOP_BASE = "https://shop.tiktok.com"

    # -------- URL builders --------
    def _shop_search_url(self, keyword: str, page: int) -> str:
        return (
            f"https://shop.tiktok.com/shop/search?keyword={quote_plus(keyword)}"
            f"&page={page}"
        )

    # -------- public entrypoints --------
    async def list_keyword(self, keyword: str, page: int = 1) -> Dict[str, Any]:
        url = self._shop_search_url(keyword, page)
        return await self._scrape_list(
            seed_type="keyword",
            seed_value=keyword,
            page=page,
            url=url,
        )

    async def list_category_url(self, url: str, page: int = 1) -> Dict[str, Any]:
        return await self._scrape_list(
            seed_type="category_url",
            seed_value=url,
            page=page,
            url=url,
        )

    async def list_shop_url(self, url: str, page: int = 1) -> Dict[str, Any]:
        return await self._scrape_list(
            seed_type="shop_url",
            seed_value=url,
            page=page,
            url=url,
        )

    async def detail(self, product_url: str) -> Dict[str, Any]:
        start = time.monotonic() * 1000.0
        url = product_url if product_url.startswith("http") else self.SHOP_BASE + product_url
        data = await self._scrape_detail_raw(url)
        mapped = self._map_detail(data, url)
        fetch_ms = int(time.monotonic() * 1000.0 - start)
        return build_detail_response(
            platform=self.PLATFORM,
            data=mapped,
            cached=False,
            fetch_time_ms=fetch_ms,
        )

    # -------- core flows --------
    async def _scrape_list(
        self, seed_type: str, seed_value: str, page: int, url: str
    ) -> Dict[str, Any]:
        log.info(
            f"[tiktok] list seed={seed_type}:{seed_value} page={page} url={url}",
            extra={
                "platform": "tiktok",
                "endpoint": "list",
                "seed_type": seed_type,
                "seed_value": seed_value,
            },
        )
        context: BrowserContext = await self._new_context()
        try:
            page_obj: Page = await context.new_page()
            await self._apply_stealth(page_obj)

            api_future = self._wait_for_json_response(
                page_obj,
                patterns=self.LIST_API_PATTERNS,
                timeout_ms=settings.BROWSER_TIMEOUT_MS,
            )

            await self._goto(page_obj, url)

            api_data = await api_future
            items: List[Dict[str, Any]] = []
            total = 0

            if api_data is None:
                log.warning("[tiktok] JSON intercept failed; falling back to HTML rehydration",
                            extra={"platform": "tiktok"})
                api_data = await self._extract_rehydration(page_obj)

            if api_data:
                items, total = self._map_list_items(api_data)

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
                total_items=total or len(items),
                cached=False,
            )
        finally:
            await context.close()

    async def _scrape_detail_raw(self, url: str) -> Dict[str, Any]:
        context = await self._new_context()
        try:
            page = await context.new_page()
            await self._apply_stealth(page)

            api_future = self._wait_for_json_response(
                page,
                patterns=self.DETAIL_API_PATTERNS,
                timeout_ms=settings.BROWSER_TIMEOUT_MS,
            )

            await self._goto(page, url)

            api_data = await api_future
            if api_data is None:
                api_data = await self._extract_rehydration(page)
            if not api_data:
                raise ParseError(f"Could not retrieve TikTok product data from {url}")

            self._save_profile(context, self.PLATFORM)
            return api_data
        finally:
            await context.close()

    # -------- recursive walker --------
    def _walk(self, obj: Any, keys: tuple) -> Optional[Dict[str, Any]]:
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

    def _walk_all(self, obj: Any, keys: tuple) -> List[Dict[str, Any]]:
        """Recursively find ALL dicts matching keys (useful for multiple products)."""
        results: List[Dict[str, Any]] = []
        if isinstance(obj, dict):
            if all(k in obj for k in keys):
                results.append(obj)
            for v in obj.values():
                results.extend(self._walk_all(v, keys))
        elif isinstance(obj, list):
            for v in obj:
                results.extend(self._walk_all(v, keys))
        return results

    # -------- mappers --------
    def _map_list_items(self, data: Dict[str, Any]):
        items: List[Dict[str, Any]] = []
        total = safe_int(
            data.get("total") or data.get("total_count") or data.get("total_product") or 0, 0
        )

        # Look for product-shaped objects anywhere in the tree (TikTok nests deeply)
        candidates = self._walk_all(data, ("product_id", "title"))
        if not candidates:
            candidates = self._walk_all(data, ("id", "name"))
        # Also try explicit containers
        for key in ("products", "product_list", "items", "data", "product_list_v2"):
            v = data.get(key)
            if isinstance(v, list):
                candidates.extend([x for x in v if isinstance(x, dict)])

        seen_pids = set()
        for it in candidates:
            try:
                mapped = self._map_product_item(it)
                if mapped and mapped["product_id"] not in seen_pids:
                    items.append(mapped)
                    seen_pids.add(mapped["product_id"])
            except Exception as e:
                log.debug(f"[tiktok] item map failed: {e}", extra={"platform": "tiktok"})
                continue

        if total == 0:
            total = len(items)
        return items, total

    def _map_product_item(self, it: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        pid_raw = it.get("product_id") or it.get("id") or it.get("pid")
        if pid_raw is None:
            return None
        pid = str(pid_raw)
        title = it.get("title") or it.get("name") or ""
        if not title:
            return None

        price_raw = (
            it.get("price")
            or it.get("sale_price")
            or it.get("min_price")
            or it.get("price_range", {}).get("min_price")
            or 0
        )
        price_min = self._price_to_int(price_raw)
        price_max_raw = (
            it.get("max_price")
            or it.get("price_max")
            or it.get("price_range", {}).get("max_price")
            or price_raw
        )
        price_max = self._price_to_int(price_max_raw)

        rating = safe_float(
            it.get("rating")
            or it.get("product_rating")
            or it.get("rating_star")
            or (it.get("rating_info") or {}).get("average_rating")
            or 0.0,
            0.0,
        )
        review_count = safe_int(
            it.get("review_count")
            or it.get("product_review_count")
            or it.get("reviews")
            or (it.get("rating_info") or {}).get("review_count")
            or 0,
            0,
        )
        sold = safe_int(
            it.get("sold_count") or it.get("sales") or it.get("sold")
            or it.get("sales_count") or it.get("sold_count_text")
            or 0,
            0,
        )

        shop = it.get("shop") or it.get("seller") or it.get("shop_info") or {}
        shop_id = str(shop.get("id") or shop.get("shop_id") or it.get("shop_id") or "")
        shop_name = shop.get("name") or shop.get("shop_name") or it.get("shop_name") or ""

        thumb = (
            it.get("image")
            or it.get("cover")
            or it.get("thumbnail")
            or it.get("cover_url")
            or it.get("product_image")
            or ""
        )
        if isinstance(thumb, dict):
            ul = thumb.get("url_list") or thumb.get("urls") or thumb.get("url")
            thumb = ul[0] if isinstance(ul, list) and ul else (ul or "")
        elif isinstance(thumb, list) and thumb:
            t0 = thumb[0]
            thumb = t0.get("url", "") if isinstance(t0, dict) else str(t0)

        product_url = it.get("product_url") or it.get("url") or it.get("product_link") or ""
        if not product_url:
            product_url = f"{self.SHOP_BASE}/view/product/{pid}"

        return {
            "platform": self.PLATFORM,
            "product_id": pid,
            "product_url": product_url,
            "title": title,
            "price_min": price_min,
            "price_max": price_max if price_max >= price_min else price_min,
            "rating": round(rating, 2),
            "review_count": review_count,
            "sold_count": sold,
            "shop_id": shop_id,
            "shop_name": shop_name,
            "thumb_image": thumb,
        }

    def _price_to_int(self, value: Any) -> int:
        if value is None:
            return 0
        if isinstance(value, dict):
            return self._price_to_int(value.get("value") or value.get("amount") or value.get("price") or 0)
        if isinstance(value, list) and value:
            return self._price_to_int(value[0])
        if isinstance(value, str):
            # Handle e.g. "Rp19.900", "IDR 19900", "19.9K"
            s = value.replace("Rp", "").replace("IDR", "").replace("rp", "").strip()
            multiplier = 1
            s_lower = s.lower()
            if "k" in s_lower:
                multiplier = 1000
                s = s_lower.replace("k", "")
            elif "jt" in s_lower or "m" in s_lower:
                multiplier = 1_000_000
                s = s_lower.replace("jt", "").replace("m", "")
            digits = re.sub(r"[^\d]", "", s)
            if not digits:
                return 0
            v = int(digits) * multiplier
        else:
            v = safe_int(value, 0)
        # Heuristic scaling
        if v >= 10_000_000:  # likely subunits * 100
            v = v // 100
        if v >= 1_000_000_000:  # absurdly large, divide again
            v = v // 1000
        return v

    def _map_detail(self, data: Dict[str, Any], url: str) -> Dict[str, Any]:
        # Try multiple locations for the product object
        item = (
            self._walk(data, ("product_id", "title"))
            or self._walk(data, ("product_id", "name"))
            or data.get("product")
            or data.get("data")
            or data.get("product_detail")
            or data
        )
        if not item:
            raise ParseError("Empty TikTok detail payload")

        base = self._map_product_item(item)
        if base is None:
            # Try deeper: TikTok sometimes nests under "product" or "sookie_product"
            for key in ("product", "sookie_product", "product_info", "item"):
                if isinstance(item, dict) and key in item:
                    cand = self._map_product_item(item[key])
                    if cand:
                        base = cand
                        item = item[key]
                        break
        if base is None:
            raise ParseError("Could not map TikTok product")

        # Collect all images
        image_urls: List[str] = []
        imgs = (
            item.get("images")
            or item.get("product_image")
            or item.get("image_list")
            or item.get("images_list")
            or item.get("cover_images")
            or []
        )
        if isinstance(imgs, dict):
            imgs = imgs.get("url_list") or imgs.get("images") or []
        for img in imgs or []:
            if isinstance(img, str):
                image_urls.append(img)
            elif isinstance(img, dict):
                ul = img.get("url_list") or img.get("urls") or [img.get("url")]
                for u in ul:
                    if u:
                        image_urls.append(u)
        # Deduplicate
        image_urls = list(dict.fromkeys(image_urls))
        if not image_urls and base.get("thumb_image"):
            image_urls = [base["thumb_image"]]

        # Videos
        video_urls: List[str] = []
        videos = item.get("videos") or item.get("video_list") or item.get("product_video") or item.get("video") or []
        if isinstance(videos, dict):
            videos = videos.get("video_list") or [videos]
        for v in videos or []:
            if isinstance(v, str):
                video_urls.append(v)
            elif isinstance(v, dict):
                vu = v.get("url") or v.get("play_url") or v.get("play_addr") or ""
                if isinstance(vu, list):
                    vu = vu[0] if vu else ""
                if isinstance(vu, dict):
                    vu = vu.get("url_list", [""])[0] if vu.get("url_list") else vu.get("url", "")
                if vu:
                    video_urls.append(vu)

        desc = clean_description(item.get("description") or item.get("desc") or item.get("product_desc") or "")

        category = ""
        for cat_key in ("category", "categories", "category_path", "cat_name"):
            c = item.get(cat_key)
            if isinstance(c, list) and c:
                last = c[-1]
                category = last.get("name", "") if isinstance(last, dict) else str(last)
                if category:
                    break
            elif isinstance(c, dict):
                category = c.get("name", "") or c.get("category_name", "")
                if category:
                    break
            elif isinstance(c, str) and c:
                category = c
                break

        return {
            **base,
            "product_url": url or base["product_url"],
            "image_urls": image_urls,
            "video_urls": video_urls,
            "has_video": len(video_urls) > 0,
            "description_snippet": desc,
            "category": category,
        }

    # -------- fallback HTML parsing --------
    async def _extract_rehydration(self, page: Page) -> Optional[Dict[str, Any]]:
        try:
            raw = await page.evaluate(
                """
                () => {
                    if (window.__UNIVERSAL_DATA_FOR_REHYDRATION__)
                        return JSON.stringify(window.__UNIVERSAL_DATA_FOR_REHYDRATION__);
                    if (window.SIGI_STATE) return JSON.stringify(window.SIGI_STATE);
                    if (window.__NEXT_DATA__)  return JSON.stringify(window.__NEXT_DATA__);
                    if (window.__pace_f) return JSON.stringify(window.__pace_f);
                    const el = document.getElementById('SIGI_STATE');
                    if (el) return el.textContent;
                    const el2 = document.getElementById('__UNIVERSAL_DATA_FOR_REHYDRATION__');
                    if (el2) return el2.textContent;
                    return null;
                }
                """
            )
            if raw:
                return json.loads(raw)
        except Exception as e:
            log.warning(f"[tiktok] rehydration parse failed: {e}", extra={"platform": "tiktok"})

        try:
            html = await page.content()
            for pattern in (
                r'<script[^>]*id="__UNIVERSAL_DATA_FOR_REHYDRATION__"[^>]*>(.*?)</script>',
                r'<script[^>]*id="SIGI_STATE"[^>]*>(.*?)</script>',
                r"window\.__UNIVERSAL_DATA_FOR_REHYDRATION__\s*=\s*(\{.*?\});",
                r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>',
            ):
                m = re.search(pattern, html, re.S)
                if m:
                    return json.loads(m.group(1))
        except Exception:
            pass
        return None
