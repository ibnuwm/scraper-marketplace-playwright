# Marketplace Scraper Service (Shopee & TikTok Shop) v1.1

Production-ready HTTP scraping service built with **FastAPI + Playwright (Python)** for scraping Shopee Indonesia and TikTok Shop. Comes with SQLite caching, per-platform rate limiting, exponential-backoff retry, circuit breaker, API key auth, proxy support, human-like warmup, cookie persistence, and structured JSON logging.

Designed to be called from automation tools like **n8n**.

```
n8n  ──►  HTTP API (+ X-API-Key) ──►  Scraper Service  ──►  Playwright (stealth + proxy)
                                                 │
                                                 └──► SQLite cache (dedup + TTL)
                                                 │
                                                 └──► Webhook Alerts (Discord/Slack/Telegram)
```

---

## 🧱 Tech Stack

| Component | Choice |
|-----------|--------|
| Backend | FastAPI (Python) |
| Browser | Playwright (Chromium, old headless mode for stealth) |
| Stealth | `playwright-stealth` plugin + custom init script overrides |
| Fallback | Embedded JSON parsing (`__INITIAL_STATE__` / `__NEXT_DATA__` / `SIGI_STATE`) |
| Database | SQLite (WAL mode) for cache + metrics |
| Rate Limit | Per-platform async token bucket with jitter |
| Circuit Breaker | Auto-pause platform 10 min on 403/429 + webhook alert |
| Auth | API Key header (`X-API-Key`) |
| Proxy | HTTP/SOCKS5 support for residential/mobile proxies |
| Profiles | Rotating cookie/localStorage pools |
| Logging | Structured JSON (stdout + rotating file) |
| Deploy | systemd unit + cleanup cron script |

---

## 📁 Project Structure

```
scraper-service/
├── src/
│   ├── main.py                    # FastAPI app + lifespan (Playwright start/stop)
│   ├── config.py                  # Settings from env vars (API keys, proxy, stealth, etc.)
│   ├── routes/
│   │   ├── shopee.py              # GET /api/shopee/list & /api/shopee/detail
│   │   └── tiktok.py              # GET /api/tiktok/list & /api/tiktok/detail
│   ├── scrapers/
│   │   ├── base.py                # Browser lifecycle, stealth, warmup, retry, captcha, alerts
│   │   ├── shopee_scraper.py      # Intercept /api/v4/search + fallback __INITIAL_STATE__
│   │   └── tiktok_scraper.py      # Intercept /api/shop/... + fallback SIGI_STATE + recursive walker
│   ├── cache/sqlite_cache.py      # SQLite cache (seen_products) + metrics store
│   └── utils/
│       ├── auth.py                # API Key verification dependency
│       ├── alerts.py              # Discord/Slack-compatible webhook alerts
│       ├── rate_limiter.py        # Per-platform rate limiter + circuit breaker + jitter
│       ├── logger.py              # Structured JSON logger
│       └── response_parser.py     # Standardized response builders & price mappers
├── data/
│   ├── cache.db                   # Auto-created SQLite
│   └── profiles/                  # Auto-created persistent browser profiles
├── logs/                          # Auto-created rotating JSON logs
├── deploy/
│   ├── scraper.service            # systemd unit file (production)
│   └── cleanup_cron.sh            # Zombie/cron cleanup script
├── requirements.txt
├── .env.example
├── .gitignore
├── Dockerfile
├── test_api.py                    # Smoke test
└── README.md
```

---

## 🚀 Installation

### Prerequisites
- Python 3.11+ (3.12/3.13 recommended)
- Playwright Chromium browser
- **VPS minimum: 2 vCPU, 4 GB RAM** (Chromium membutuhkan ~300MB per context)
- **SANGAT DIREKOMENDASIKAN**: Residential/Mobile proxy (tanpa ini 90% akan kena captcha di VPS)

### Local dev setup

```bash
cd scraper-service

# 1. Virtual environment
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

# 2. Install deps
pip install -r requirements.txt

# 3. Install Playwright browsers
playwright install chromium
playwright install-deps chromium   # Linux only (libnss3, libatk, etc.)

# 4. Configure env
cp .env.example .env
# Edit .env: set API_KEY, PROXY_SERVER (jika pakai proxy)
# Untuk local dev: HEADLESS=false agar bisa lihat browser

# 5. Run dev
uvicorn src.main:app --host 0.0.0.0 --port 3000 --reload
```

API tersedia di <http://localhost:3000>.

### Production deploy (VPS / Ubuntu)

```bash
# 1. Setup di /opt/scraper-service
sudo mkdir -p /opt/scraper-service
sudo chown -R $USER:$USER /opt/scraper-service
cp -r . /opt/scraper-service/
cd /opt/scraper-service

# 2. Python venv + deps
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
playwright install-deps chromium

# 3. Config
cp .env.example .env
nano .env
# WAJIB: API_KEY, PROXY_SERVER, HEADLESS=true
# Disarankan: ALERT_WEBHOOK_URL untuk Discord/Slack

# 4. Buat user service & install systemd unit
sudo useradd -r -s /bin/bash scraper
sudo chown -R scraper:scraper /opt/scraper-service
sudo cp deploy/scraper.service /etc/systemd/system/scraper.service
sudo systemctl daemon-reload
sudo systemctl enable --now scraper

# 5. Install cleanup cron (zombie + memory watchdog)
sudo chmod +x deploy/cleanup_cron.sh
sudo bash -c '(crontab -l 2>/dev/null; echo "*/5 * * * * /opt/scraper-service/deploy/cleanup_cron.sh") | crontab -'

# 6. Cek status
sudo systemctl status scraper
sudo journalctl -u scraper -f    # Live logs
```

### Docker

```bash
docker build -t scraper-service .
docker run -p 3000:3000 \
           -v $(pwd)/data:/app/data \
           -v $(pwd)/logs:/app/logs \
           --env-file .env \
           --memory=3g \
           scraper-service
```

---

## 🔐 Authentication

Semua endpoint scrape dan stats **membutuhkan header `X-API-Key`** (kecuali `/` dan `/health`):

```bash
curl -H "X-API-Key: your-secret-key" \
     "http://localhost:3000/api/shopee/list?seed_type=keyword&keyword=rak&page=1"
```

Jika `API_KEY` tidak di-set di `.env`, auth akan **dibypass** untuk kemudahan development (akan ada warning di log).

---

## 🔌 Endpoints

### 1. List products

```http
GET /api/shopee/list?seed_type=keyword&keyword=rak%20piring&page=1
GET /api/shopee/list?seed_type=category_url&url=<encoded_url>&page=1
GET /api/shopee/list?seed_type=shop_url&url=<encoded_url>&page=1

GET /api/tiktok/list?seed_type=keyword&keyword=rak&page=1
GET /api/tiktok/list?seed_type=category_url&url=<encoded_url>&page=1
GET /api/tiktok/list?seed_type=shop_url&url=<encoded_url>&page=1
```

Response:
```json
{
  "success": true,
  "seed": { "platform": "shopee", "seed_type": "keyword", "seed_value": "rak piring", "page": 1 },
  "items": [
    {
      "platform": "shopee",
      "product_id": "12345",
      "product_url": "https://shopee.co.id/product-i.6789.12345",
      "title": "Rak piring stainless steel",
      "price_min": 19900,
      "price_max": 25900,
      "rating": 4.8,
      "review_count": 321,
      "sold_count": 1200,
      "shop_id": "6789",
      "shop_name": "Toko ABC",
      "thumb_image": "https://down-id.img.susercontent.com/file/..."
    }
  ],
  "meta": { "next_page": 2, "has_more": true, "total_items": 50, "cached": false }
}
```

### 2. Product detail

```http
GET /api/shopee/detail?product_url=<encoded_url>
GET /api/tiktok/detail?product_url=<encoded_url>
```

### 3. Health & stats

```http
GET /health           # Public, untuk monitoring/load balancer
GET /stats            # Requires X-API-Key
```

Health response:
```json
{
  "status": "healthy",
  "uptime_seconds": 12345,
  "cache_size": 1500,
  "playwright_ready": true,
  "last_error": null,
  "proxy_configured": true,
  "api_key_auth": true
}
```

Stats response:
```json
{
  "total_requests": 5000,
  "cache_hit_rate": 0.65,
  "cache_hits": 3250,
  "cache_misses": 1750,
  "errors_total": 12,
  "errors_last_hour": 2,
  "avg_response_time_ms": 1234.56,
  "requests_by_platform": { "shopee": 3000, "tiktok": 2000 }
}
```

---

## 🧪 Contoh penggunaan dari n8n

Di n8n, gunakan node **HTTP Request**:
- Method: `GET`
- URL: `http://your-vps-ip:3000/api/shopee/list`
- Query Parameters: `seed_type=keyword`, `keyword={{ $json.keyword }}`, `page=1`
- Header: `X-API-Key: your-secret-key`
- Options: Timeout 60 detik (scraping butuh waktu)

---

## 🛡️ Fitur Anti-Deteksi (Production Grade)

1. **playwright-stealth plugin** (default aktif) - menghilangkan 50+ fingerprint bot
2. **Headless mode "old"** (bukan `--headless=new` yang mudah dideteksi)
3. **User-Agent rotation** (6 UA realistis Chrome/Firefox/Safari)
4. **Viewport randomization** (5 resolusi umum)
5. **navigator.webdriver = undefined** + plugin/languages/platform/hardwareConcurrency/deviceMemory spoof
6. **WebGL vendor spoof** (Intel Inc. / Intel Iris)
7. **Permission query spoof**
8. **Accept-Language id-ID, Timezone Asia/Jakarta**
9. **Sec-CH-UA headers** yang realistis
10. **Proxy support** (HTTP/SOCKS5) dengan auth
11. **Rotating persistent profiles** (cookies/localStorage disimpan di 5 profile pool)
12. **Human-like warmup**: delay 2.5-6 detik, random scroll, mouse movement natural
13. **Random jitter** di rate limit (+-15%) agar tidak terlihat seperti clockwork
14. **Exponential backoff + jitter** saat retry

---

## ⚙️ Environment Variables

### Wajib di-set di production
| Var | Contoh | Deskripsi |
|-----|--------|-----------|
| `API_KEY` | `supersecretlongrandomkey123` | API key untuk auth header X-API-Key |
| `PROXY_SERVER` | `http://user:pass@host:port` | Proxy (sangat disarankan residential) |

### Opsional
| Var | Default | Deskripsi |
|-----|---------|-----------|
| `PORT` | `3000` | HTTP port |
| `HOST` | `0.0.0.0` | Bind address |
| `HEADLESS` | `true` | Mode headless (true=tak terlihat, false=untuk debug) |
| `USE_HEADLESS_OLD` | `true` | Gunakan headless lama (kurang terdeteksi) |
| `BROWSER_TIMEOUT_MS` | `45000` | Timeout navigasi |
| `SCREENSHOT_ON_ERROR` | `false` | Simpan screenshot saat captcha (logs/) |
| `USE_STEALTH_PLUGIN` | `true` | Aktifkan playwright-stealth |
| `PROXY_USERNAME` / `PROXY_PASSWORD` | | Jika proxy butuh auth terpisah |
| `PROFILE_DIR` | `./data/profiles` | Folder penyimpanan browser profiles |
| `NUM_PROFILES` | `5` | Jumlah profile yang dirotasi |
| `WARMUP_ENABLED` | `true` | Aktifkan human-like warmup |
| `WARMUP_MIN_S` / `WARMUP_MAX_S` | `2.5` / `6.0` | Range delay warmup |
| `MIN_DELAY_S` / `MAX_DELAY_S` | `2.5` / `6.0` | Random delay post-page load |
| `CACHE_TTL_HOURS` | `6` | TTL cache produk |
| `RATE_LIMIT_SHOPEE_MS` | `5000` | Min ms antar req Shopee |
| `RATE_LIMIT_TIKTOK_MS` | `7000` | Min ms antar req TikTok |
| `CIRCUIT_BREAKER_SECONDS` | `600` | Pause platform setelah 403/429 |
| `MAX_RETRIES` | `3` | Jumlah retry |
| `BACKOFF_BASE_S` | `2.0` | Basis backoff (2^attempt + jitter) |
| `MAX_PAGES_PER_SEED` | `3` | Batas halaman per seed |
| `ALERT_WEBHOOK_URL` | | Webhook Discord/Slack untuk alert |
| `LOG_LEVEL` | `info` | debug/info/warning/error |

---

## 🚨 Error Codes

| Code | Arti | Action |
|------|------|--------|
| `BAD_REQUEST` | Parameter salah / kurang | Perbaiki query param |
| `CAPTCHA_REQUIRED` | Kena captcha/challenge | Ganti IP/proxy, tunggu beberapa saat |
| `RATE_LIMITED` | Kena 403/429, circuit breaker terbuka | Tunggu 10 menit atau ganti IP |
| `SCRAPE_ERROR` | Error umum scraping | Cek log untuk detail |
| `INTERNAL_ERROR` | Bug/unhandled exception | Cek stack trace di log |

---

## 📊 Monitoring & Alerting

### Cek kesehatan
```bash
curl http://localhost:3000/health
```

### Alert webhook (Discord)
Buat Discord webhook di server settings → Integrations → Webhooks, lalu set:
```env
ALERT_WEBHOOK_URL=https://discord.com/api/webhooks/xxxx/yyyy
```
Kamu akan dapat notifikasi saat:
- Circuit breaker terbuka (403/429)
- Captcha terdeteksi
- Error rate tinggi

### Logs
- **stdout/stderr** → untuk `journalctl -u scraper -f` (systemd) atau Docker logs
- **file** → `logs/scraper.log` (rotating 10MB × 5)

Semua logs dalam format JSON satu baris per event, mudah di-ingest ke ELK/Grafana Loki/Datadog.

---

## 🧯 Troubleshooting

| Gejala | Solusi |
|--------|--------|
| **Semua request return `CAPTCHA_REQUIRED`** | Kamu pakai IP datacenter tanpa proxy. **WAJIB** pakai residential/mobile proxy. Set `PROXY_SERVER` di `.env`. |
| **Headless error: "expected boolean, got string"** | Sudah diperbaiki di v1.1 (pakai `--headless=old` via args flag). |
| **Memory usage membengkak / OOM** | Bersihkan zombie cron sudah disediakan (`deploy/cleanup_cron.sh`). Upgrade ke 4GB RAM. Kurangi NUM_PROFILES. |
| **`Executable doesn't exist`** | Jalankan `playwright install chromium && playwright install-deps chromium`. |
| **`database is locked`** | Jangan jalankan lebih dari 1 worker. SQLite tidak cocok untuk multi-process. |
| **Playwright timeout 30000ms** | Naikkan `BROWSER_TIMEOUT_MS=60000`. Bisa jadi koneksi proxy lambat. |
| **Alert circuit breaker di Discord terus menerus** | Proxy kamu ter-deteksi atau IP terkena ban. Rotate proxy / ganti provider. |
| **Response item kosong `[]`** | Bisa jadi intercept pattern tidak match. Aktifkan `SCREENSHOT_ON_ERROR=true` untuk lihat halaman yang dirender. |
| **API return 401** | Header `X-API-Key` tidak ada atau salah. |

---

## ⚠️ Catatan Hukum & Etika

- Scraping marketplace bisa melanggar Terms of Service Shopee/TikTok.
- Tools ini untuk tujuan **edukasi dan riset pasar skala kecil**.
- Gunakan dengan bijak, jangan spam/aggressive scraping.
- Jangan gunakan akun seller/pribadi untuk scraping (bisa kena ban permanen).
- Setiap penggunaan di luar tanggung jawab pengembang.

---

## 📝 Changelog

### v1.1 (Production Upgrade)
- ✅ API Key authentication (wajib untuk production)
- ✅ Proxy support (HTTP/SOCKS5)
- ✅ playwright-stealth integration
- ✅ Human-like warmup (scroll + mouse movement)
- ✅ Persistent profile pools (cookie rotation)
- ✅ Webhook alerts (Discord-compatible)
- ✅ Rate limit jitter (+-15%)
- ✅ Retry backoff jitter
- ✅ Fixed old-headless mode (gunakan --headless=old flag)
- ✅ Extended captcha keywords
- ✅ Improved sec-ch-ua headers (lebih realistis)
- ✅ systemd unit file (deploy/scraper.service)
- ✅ Cleanup cron script (deploy/cleanup_cron.sh)
- ✅ Memory cap & watchdog
- ✅ Health endpoint menunjukkan status proxy & auth
- ✅ Safer default rate limits (5s Shopee, 7s TikTok)
- ✅ Better TikTok recursive JSON walker (lebih robust untuk nested structures)
- ✅ Better price parser (handle "Rp19.900", "19.9K", dict values, etc.)
