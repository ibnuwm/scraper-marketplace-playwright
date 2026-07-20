"""
Quick smoke test.

Usage:
    1. playwright install chromium
    2. cp .env.example .env  # dan set API_KEY (atau biarkan kosong untuk dev)
    3. python test_api.py

Test endpoint yang tersedia:
    - /, /health, /stats
    - /api/shopee/list (keyword=rak piring, page=1)
    - /api/tiktok/list (keyword=rak, page=1)
    - Caching: request kedua harus hit cache
"""
import asyncio
import os
import sys

# Load env
from dotenv import load_dotenv
load_dotenv()

API_KEY = os.getenv("API_KEY", "")
HEADERS = {"X-API-Key": API_KEY} if API_KEY else {}


async def main() -> None:
    sys.path.insert(0, ".")
    from httpx import AsyncClient, ASGITransport
    from src.main import app

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", timeout=120) as c:
        def call(path, **params):
            return c.get(path, params=params, headers=HEADERS)

        print("=" * 60)
        print("1) GET /  (root)")
        r = await call("/")
        print("   status:", r.status_code)
        print("   body:", r.json())

        print("\n" + "=" * 60)
        print("2) GET /health")
        r = await call("/health")
        print("   status:", r.status_code)
        print("   body:", r.json())

        print("\n" + "=" * 60)
        print("3) GET /stats (before traffic)")
        r = await call("/stats")
        print("   status:", r.status_code)
        print("   body:", r.json() if r.status_code == 200 else r.text)

        print("\n" + "=" * 60)
        print("4) GET /api/shopee/list?seed_type=keyword&keyword=rak piring&page=1")
        r = await call("/api/shopee/list", seed_type="keyword", keyword="rak piring", page=1)
        data = r.json()
        print("   status:", r.status_code, "success:", data.get("success"),
              "items:", len(data.get("items", [])))
        if data.get("items"):
            p = data["items"][0]
            print(f"   first: {p['title']} - price {p['price_min']} - rating {p['rating']}")
        elif data.get("error"):
            print("   error:", data["error"])

        print("\n" + "=" * 60)
        print("5) GET /api/tiktok/list?seed_type=keyword&keyword=rak&page=1")
        r = await call("/api/tiktok/list", seed_type="keyword", keyword="rak", page=1)
        data = r.json()
        print("   status:", r.status_code, "success:", data.get("success"),
              "items:", len(data.get("items", [])))
        if data.get("items"):
            p = data["items"][0]
            print(f"   first: {p['title']} - price {p['price_min']}")
        elif data.get("error"):
            print("   error:", data["error"])

        print("\n" + "=" * 60)
        print("6) GET /stats (after traffic)")
        r = await call("/stats")
        print("   status:", r.status_code)
        print("   body:", r.json() if r.status_code == 200 else r.text)

        print("\n" + "=" * 60)
        print("NOTE: Jika Playwright belum ter-install, jalankan:")
        print("      playwright install chromium && playwright install-deps chromium")
        print("NOTE: Jika kena CAPTCHA_REQUIRED/RATE_LIMITED, set PROXY_SERVER di .env")


if __name__ == "__main__":
    asyncio.run(main())
