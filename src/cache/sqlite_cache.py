"""
SQLite-backed cache with dynamic TTL based on product popularity.

Implements BaseCache interface. Single-process only (use MysqlCache for
multi-worker / distributed deployments).
"""
import json
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from threading import Lock
from typing import Any, Dict, Optional

from src.cache.base_cache import BaseCache
from src.config import settings
from src.utils.logger import log


class SqliteCache(BaseCache):
    def __init__(self, db_path: str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = Lock()
        self._conn = sqlite3.connect(
            str(self.db_path), check_same_thread=False, isolation_level=None
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._init_schema()
        self._init_metrics()
        log.info(f"SQLite cache initialized at {self.db_path}")

    @contextmanager
    def _cursor(self):
        with self._lock:
            cur = self._conn.cursor()
            try:
                yield cur
            finally:
                cur.close()

    def _init_schema(self) -> None:
        with self._cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS seen_products (
                    platform       TEXT NOT NULL,
                    product_id     TEXT NOT NULL,
                    first_seen_at  REAL NOT NULL,
                    last_seen_at   REAL NOT NULL,
                    sold_count     INTEGER DEFAULT 0,
                    is_detail      INTEGER DEFAULT 0,
                    data_json      TEXT NOT NULL,
                    PRIMARY KEY (platform, product_id)
                )
                """
            )
            # Column migrations
            cols = {r[1] for r in cur.execute("PRAGMA table_info(seen_products)").fetchall()}
            for col, ddl in (("sold_count", "INTEGER DEFAULT 0"), ("is_detail", "INTEGER DEFAULT 0")):
                if col not in cols:
                    cur.execute(f"ALTER TABLE seen_products ADD COLUMN {col} {ddl}")
            cur.execute("CREATE INDEX IF NOT EXISTS idx_seen_last_seen ON seen_products(last_seen_at);")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS kv_store (
                    k TEXT PRIMARY KEY,
                    v TEXT NOT NULL
                )
                """
            )

    METRICS_KEYS = ("total_requests", "cache_hits", "cache_misses", "errors", "total_response_ms", "successes")

    def _init_metrics(self) -> None:
        with self._cursor() as cur:
            for k in self.METRICS_KEYS:
                cur.execute("INSERT OR IGNORE INTO kv_store(k, v) VALUES (?, ?)", (f"metric:{k}", "0"))
            cur.execute(
                "INSERT OR IGNORE INTO kv_store(k, v) VALUES (?, ?)",
                ("start_time", str(time.time())),
            )

    def _incr_metric(self, key: str, by: float = 1) -> None:
        if key not in self.METRICS_KEYS:
            return
        with self._cursor() as cur:
            cur.execute("UPDATE kv_store SET v = CAST(v AS REAL) + ? WHERE k = ?", (by, f"metric:{key}"))

    def _get_metric(self, key: str) -> float:
        with self._cursor() as cur:
            row = cur.execute("SELECT v FROM kv_store WHERE k = ?", (f"metric:{key}",)).fetchone()
            return float(row["v"]) if row else 0.0

    # ---- product cache ----
    def get_product(self, platform: str, product_id: str) -> Optional[Dict[str, Any]]:
        with self._cursor() as cur:
            row = cur.execute(
                "SELECT data_json, last_seen_at, sold_count FROM seen_products WHERE platform = ? AND product_id = ?",
                (platform, str(product_id)),
            ).fetchone()
        if not row:
            return None
        last_seen = float(row["last_seen_at"])
        sold = int(row["sold_count"] or 0)
        ttl_s = settings.cache_ttl_for_sold(sold)
        if (time.time() - last_seen) > ttl_s:
            return None
        try:
            return json.loads(row["data_json"])
        except Exception:
            return None

    def upsert_product(self, platform: str, product_id: str, data: Dict[str, Any], is_detail: bool = False) -> None:
        now = time.time()
        sold = int(data.get("sold_count", 0) or 0) if isinstance(data, dict) else 0
        pid = str(product_id)
        with self._cursor() as cur:
            row = cur.execute(
                "SELECT first_seen_at FROM seen_products WHERE platform = ? AND product_id = ?",
                (platform, pid),
            ).fetchone()
            first_seen = float(row["first_seen_at"]) if row else now
            cur.execute(
                """
                INSERT INTO seen_products(platform, product_id, first_seen_at, last_seen_at, sold_count, is_detail, data_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(platform, product_id) DO UPDATE SET
                    last_seen_at = excluded.last_seen_at,
                    sold_count   = excluded.sold_count,
                    is_detail    = excluded.is_detail,
                    data_json    = excluded.data_json
                """,
                (platform, pid, first_seen, now, sold, 1 if is_detail else 0,
                 json.dumps(data, ensure_ascii=False)),
            )

    def cache_size(self) -> int:
        with self._cursor() as cur:
            return int(cur.execute("SELECT COUNT(*) as c FROM seen_products").fetchone()["c"])

    def vacuum_old(self, max_age_days: int = 30) -> int:
        cutoff = time.time() - (max_age_days * 86400)
        with self._cursor() as cur:
            cur.execute("DELETE FROM seen_products WHERE last_seen_at < ?", (cutoff,))
            return cur.rowcount or 0

    def start_time(self) -> float:
        with self._cursor() as cur:
            row = cur.execute("SELECT v FROM kv_store WHERE k = 'start_time'").fetchone()
            return float(row["v"]) if row else time.time()

    # ---- metrics ----
    def record_request(self, cache_hit: bool, duration_ms: float, success: bool) -> None:
        self._incr_metric("total_requests")
        self._incr_metric("total_response_ms", duration_ms)
        if cache_hit:
            self._incr_metric("cache_hits")
        else:
            self._incr_metric("cache_misses")
        if success:
            self._incr_metric("successes")
        else:
            self._incr_metric("errors")

    def record_error(self) -> None:
        self._incr_metric("errors")

    def record_platform_request(self, platform: str) -> None:
        key = f"metric:platform:{platform}"
        with self._cursor() as cur:
            cur.execute(
                "INSERT INTO kv_store(k, v) VALUES (?, '1') "
                "ON CONFLICT(k) DO UPDATE SET v = CAST(v AS INTEGER) + 1",
                (key,),
            )

    def stats(self) -> Dict[str, Any]:
        total = self._get_metric("total_requests")
        hits = self._get_metric("cache_hits")
        misses = self._get_metric("cache_misses")
        errors = self._get_metric("errors")
        total_ms = self._get_metric("total_response_ms")
        hit_rate = (hits / total) if total > 0 else 0.0
        avg_ms = (total_ms / total) if total > 0 else 0.0
        return {
            "total_requests": int(total),
            "cache_hit_rate": round(hit_rate, 4),
            "cache_hits": int(hits),
            "cache_misses": int(misses),
            "errors_total": int(errors),
            "errors_last_hour": int(errors),
            "avg_response_time_ms": round(avg_ms, 2),
            "cache_size": self.cache_size(),
        }

    def platform_counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        with self._cursor() as cur:
            for r in cur.execute("SELECT k, v FROM kv_store WHERE k LIKE 'metric:platform:%'").fetchall():
                out[r["k"].replace("metric:platform:", "")] = int(r["v"])
        return out

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass
