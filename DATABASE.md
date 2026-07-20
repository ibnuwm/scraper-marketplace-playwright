# Database Configuration (SQLite ↔ MySQL)

Scraper service mendukung **dual backend** database untuk cache: SQLite (default, zero-config) atau MySQL/MariaDB (untuk production multi-worker).

## Perbandingan

| Fitur | SQLite | MySQL |
|-------|--------|-------|
| Setup | Zero-config, file-based | Butuh server MySQL/MariaDB |
| Cocok untuk | Single-instance, dev, VPS kecil | Multi-worker, cluster, HA |
| Concurrency | 1 writer pada satu waktu (cukup untuk 1-2 worker) | Connection pool (5+ concurrent) |
| Performance | Bagus untuk < 100k products | Lebih bagus untuk > 100k products |
| Multi-VPS / cluster | ❌ Tidak | ✅ Bisa sharing 1 DB dari beberapa instance |
| Backup | Copy file `.db` | `mysqldump` |

## Konfigurasi

### SQLite (default)
```env
DB_TYPE=sqlite
SQLITE_PATH=./data/cache.db
```
Cukup jalankan aplikasi — database file otomatis terbuat.

### MySQL / MariaDB

#### 1. Setup database & user
```sql
CREATE DATABASE scraper_cache CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'scraper'@'%' IDENTIFIED BY 'password-kuat-anda';
GRANT ALL PRIVILEGES ON scraper_cache.* TO 'scraper'@'%';
FLUSH PRIVILEGES;
```

Atau gunakan file schema yang sudah disediakan:
```bash
mysql -u root -p scraper_cache < schema_mysql.sql
```

> **Catatan:** Aplikasi bisa juga **auto-create table** saat startup (tidak wajib jalankan schema_mysql.sql).

#### 2. Konfigurasi `.env`
```env
DB_TYPE=mysql
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_USER=scraper
MYSQL_PASSWORD=password-kuat-anda
MYSQL_DATABASE=scraper_cache
```

Atau pakai URL penuh (overrides host/port/user/pass):
```env
DB_TYPE=mysql
MYSQL_URL=mysql+pymysql://scraper:password-kuat-anda@127.0.0.1:3306/scraper_cache?charset=utf8mb4
```

#### 3. Restart service
```bash
sudo systemctl restart scraper
```
Cek log: `sudo journalctl -u scraper -f`

## Connection Pool

MySQL backend menggunakan SQLAlchemy QueuePool dengan:
- `pool_size=5` — 5 koneksi persistent
- `max_overflow=10` — 10 koneksi tambahan saat beban tinggi
- `pool_pre_ping=True` — deteksi koneksi mati otomatis
- `pool_recycle=3600` — recycle koneksi tiap 1 jam (menghindari `MySQL server has gone away`)

Cocok untuk deploy dengan `MAX_CONCURRENT_PAGES=4` atau beberapa worker uvicorn.

## Migrasi dari SQLite ke MySQL

Tidak ada tool migrasi otomatis built-in, tapi kamu bisa export-import manual dengan script sederhana:

```python
# migrate.py
import asyncio, json, sys
sys.path.insert(0, '.')
from src.cache.sqlite_cache import SqliteCache
from src.cache.mysql_cache import MysqlCache

src = SqliteCache('./data/cache.db')
dst = MysqlCache('mysql+pymysql://scraper:pass@127.0.0.1/scraper_cache')

import sqlite3
conn = sqlite3.connect('./data/cache.db')
rows = conn.execute("SELECT platform, product_id, first_seen_at, last_seen_at, sold_count, is_detail, data_json FROM seen_products").fetchall()
for r in rows:
    platform, pid, fsa, lsa, sold, detail, djson = r
    dst.upsert_product(platform, pid, json.loads(djson), is_detail=bool(detail))
    # Bisa tambah progress counter
print(f'✅ Migrated {len(rows)} products')
```

## Dampak ke modul lain

**TIDAK ADA perubahan** yang perlu dilakukan di file lain. Semua modul (routes, scrapers, main) memanggil interface `BaseCache` yang sama melalui `src.cache.factory.cache` — backend SQLite/MySQL bisa di-swap hanya dengan mengubah env var `DB_TYPE`.

Interface yang dijamin konsisten:
- `cache.get_product(platform, pid)`
- `cache.upsert_product(platform, pid, data, is_detail=False)`
- `cache.record_request(cache_hit, duration_ms, success)`
- `cache.record_error()`
- `cache.record_platform_request(platform)`
- `cache.stats()` → `dict`
- `cache.platform_counts()` → `dict`
- `cache.cache_size()` → `int`
- `cache.start_time()` → `float`
- `cache.vacuum_old(days=30)` → `int` (deleted count)
- `cache.close()`

## Multi-Worker dengan MySQL

Jika kamu mau jalan beberapa worker uvicorn untuk concurrency lebih tinggi:
```bash
# /etc/systemd/system/scraper.service
ExecStart=/path/to/.venv/bin/uvicorn src.main:app --host 0.0.0.0 --port 3000 --workers 4
```
**Catatan penting untuk multi-worker:**
- Setiap worker akan launch browser Playwright sendiri. 4 worker = 4 browser ≈ 1.2-1.6 GB RAM.
- Pastikan VPS punya **minimal 8 GB RAM** untuk 4 worker.
- Shared state (hourly counters, circuit breaker) akan tersimpan per-worker (tidak shared di DB) karena rate limiter ada di memory. Untuk koordinasi antar-worker kamu butuh Redis (bisa ditambahkan nanti).
- SQLite **TIDAK BISA** dipakai dengan `--workers > 1` (akan `database is locked`).
