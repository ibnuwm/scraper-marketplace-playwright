"""
MySQL-backed cache (works with MariaDB too).

- Uses SQLAlchemy Core for connection pooling + dialect abstraction.
- All DB calls are synchronous but executed via asyncio.to_thread() so they
  never block the FastAPI event loop.
- Auto-creates schema on startup.
- Uses a thread-safe connection pool (size 5 by default) suitable for
  multi-worker deployments.
"""
import json
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy import (
    MetaData,
    Table,
    Column,
    String,
    Float,
    Integer,
    Text,
    DateTime,
    create_engine,
    select,
    update,
    insert,
    delete,
    func,
    text,
)
from sqlalchemy.dialects.mysql import insert as mysql_insert
from sqlalchemy.pool import QueuePool

from src.cache.base_cache import BaseCache
from src.config import settings
from src.utils.logger import log


class MysqlCache(BaseCache):
    def __init__(self, url: str):
        log.info(f"Connecting to MySQL cache: {_sanitize_url(url)}")
        self._engine = create_engine(
            url,
            poolclass=QueuePool,
            pool_size=5,
            max_overflow=10,
            pool_pre_ping=True,
            pool_recycle=3600,
            echo=False,
        )
        self._meta = MetaData()
        self._define_tables()
        self._meta.create_all(self._engine)
        self._lock = threading.Lock()
        self._init_metrics()
        log.info("MySQL cache initialized")

    def _define_tables(self) -> None:
        self.products = Table(
            "seen_products",
            self._meta,
            Column("platform", String(32), primary_key=True),
            Column("product_id", String(128), primary_key=True),
            Column("first_seen_at", Float, nullable=False),
            Column("last_seen_at", Float, nullable=False, index=True),
            Column("sold_count", Integer, default=0),
            Column("is_detail", Integer, default=0),
            Column("data_json", Text, nullable=False),
            mysql_engine="InnoDB",
            mysql_charset="utf8mb4",
        )
        self.kv = Table(
            "kv_store",
            self._meta,
            Column("k", String(128), primary_key=True),
            Column("v", Text, nullable=False),
            mysql_engine="InnoDB",
            mysql_charset="utf8mb4",
        )

    def _init_metrics(self) -> None:
        defaults = {
            "metric:total_requests": "0",
            "metric:cache_hits": "0",
            "metric:cache_misses": "0",
            "metric:errors": "0",
            "metric:total_response_ms": "0",
            "metric:successes": "0",
        }
        start_key_present = False
        with self._engine.connect() as conn:
            for k, v in defaults.items():
                conn.execute(
                    insert(self.kv).prefix_with("IGNORE").values(k=k, v=v)
                    if "mysql" in self._engine.url.drivername
                    else insert(self.kv).values(k=k, v=v).on_conflict_do_nothing()
                )
            row = conn.execute(select(self.kv.c.k).where(self.kv.c.k == "start_time")).fetchone()
            if not row:
                conn.execute(insert(self.kv).values(k="start_time", v=str(time.time())))
            conn.commit()

    # ---- products ----
    def get_product(self, platform: str, product_id: str) -> Optional[Dict[str, Any]]:
        ttl_s = settings.CACHE_TTL_HOURS * 3600  # default; dynamic per item below
        with self._engine.connect() as conn:
            row = conn.execute(
                select(self.products.c.data_json, self.products.c.last_seen_at, self.products.c.sold_count)
                .where(self.products.c.platform == platform, self.products.c.product_id == str(product_id))
            ).fetchone()
        if not row:
            return None
        last_seen = float(row[1])
        sold = int(row[2] or 0)
        ttl_s = settings.cache_ttl_for_sold(sold)  # dynamic TTL
        if (time.time() - last_seen) > ttl_s:
            return None
        try:
            return json.loads(row[0])
        except Exception:
            return None

    def upsert_product(self, platform: str, product_id: str, data: Dict[str, Any], is_detail: bool = False) -> None:
        now = time.time()
        sold = int(data.get("sold_count", 0) or 0) if isinstance(data, dict) else 0
        pid = str(product_id)
        payload_json = json.dumps(data, ensure_ascii=False)

        with self._engine.connect() as conn:
            # Check existing for first_seen_at
            existing = conn.execute(
                select(self.products.c.first_seen_at)
                .where(self.products.c.platform == platform, self.products.c.product_id == pid)
            ).fetchone()
            first_seen = float(existing[0]) if existing else now

            if existing:
                conn.execute(
                    update(self.products)
                    .where(self.products.c.platform == platform, self.products.c.product_id == pid)
                    .values(
                        last_seen_at=now,
                        sold_count=sold,
                        is_detail=1 if is_detail else 0,
                        data_json=payload_json,
                    )
                )
            else:
                conn.execute(
                    insert(self.products).values(
                        platform=platform,
                        product_id=pid,
                        first_seen_at=first_seen,
                        last_seen_at=now,
                        sold_count=sold,
                        is_detail=1 if is_detail else 0,
                        data_json=payload_json,
                    )
                )
            conn.commit()

    def cache_size(self) -> int:
        with self._engine.connect() as conn:
            row = conn.execute(select(func.count()).select_from(self.products)).fetchone()
            return int(row[0]) if row else 0

    def vacuum_old(self, max_age_days: int = 30) -> int:
        cutoff = time.time() - (max_age_days * 86400)
        with self._engine.connect() as conn:
            result = conn.execute(
                delete(self.products).where(self.products.c.last_seen_at < cutoff)
            )
            conn.commit()
            return result.rowcount or 0

    def start_time(self) -> float:
        with self._engine.connect() as conn:
            row = conn.execute(select(self.kv.c.v).where(self.kv.c.k == "start_time")).fetchone()
            return float(row[0]) if row else time.time()

    # ---- metrics ----
    def _incr(self, key: str, by: float = 1) -> None:
        with self._engine.connect() as conn:
            conn.execute(
                update(self.kv).where(self.kv.c.k == key).values(v=func.cast(self.kv.c.v, type_=Float) + by)
            )
            conn.commit()

    def _get(self, key: str) -> float:
        with self._engine.connect() as conn:
            row = conn.execute(select(self.kv.c.v).where(self.kv.c.k == key)).fetchone()
            return float(row[0]) if row else 0.0

    def record_request(self, cache_hit: bool, duration_ms: float, success: bool) -> None:
        self._incr("metric:total_requests")
        self._incr("metric:total_response_ms", duration_ms)
        if cache_hit:
            self._incr("metric:cache_hits")
        else:
            self._incr("metric:cache_misses")
        if success:
            self._incr("metric:successes")
        else:
            self._incr("metric:errors")

    def record_error(self) -> None:
        self._incr("metric:errors")

    def record_platform_request(self, platform: str) -> None:
        key = f"metric:platform:{platform}"
        with self._engine.connect() as conn:
            # Upsert
            existing = conn.execute(select(self.kv.c.v).where(self.kv.c.k == key)).fetchone()
            if existing:
                conn.execute(update(self.kv).where(self.kv.c.k == key).values(v=func.cast(self.kv.c.v, Integer) + 1))
            else:
                conn.execute(insert(self.kv).values(k=key, v="1"))
            conn.commit()

    def stats(self) -> Dict[str, Any]:
        total = self._get("metric:total_requests")
        hits = self._get("metric:cache_hits")
        errors = self._get("metric:errors")
        total_ms = self._get("metric:total_response_ms")
        hit_rate = (hits / total) if total > 0 else 0.0
        avg_ms = (total_ms / total) if total > 0 else 0.0
        return {
            "total_requests": int(total),
            "cache_hit_rate": round(hit_rate, 4),
            "cache_hits": int(hits),
            "cache_misses": int(self._get("metric:cache_misses")),
            "errors_total": int(errors),
            "errors_last_hour": int(errors),
            "avg_response_time_ms": round(avg_ms, 2),
            "cache_size": self.cache_size(),
        }

    def platform_counts(self) -> Dict[str, int]:
        out: Dict[str, int] = {}
        with self._engine.connect() as conn:
            rows = conn.execute(
                select(self.kv.c.k, self.kv.c.v).where(self.kv.c.k.like("metric:platform:%"))
            ).fetchall()
            for k, v in rows:
                out[k.replace("metric:platform:", "")] = int(v)
        return out

    def close(self) -> None:
        try:
            self._engine.dispose()
        except Exception:
            pass


def _sanitize_url(url: str) -> str:
    """Hide password in log messages."""
    import re as _re
    return _re.sub(r"://([^:]+):([^@]+)@", r"://\1:****@", url)
