"""
Cache interface (abstract).

Semua backend cache (SQLite, MySQL, Postgres, dll) harus meng-implement
method-method ini. Modul lain (scrapers, routes, main) hanya memanggil method
ini, jadi mengganti backend tidak berdampak ke manapun.
"""
from abc import ABC, abstractmethod
from typing import Any, Dict, Optional


class BaseCache(ABC):
    """Abstract cache interface for product caching + metrics."""

    # ---- Product cache ----
    @abstractmethod
    def get_product(self, platform: str, product_id: str) -> Optional[Dict[str, Any]]:
        """Return cached product data if present & not expired; else None."""
        ...

    @abstractmethod
    def upsert_product(self, platform: str, product_id: str, data: Dict[str, Any], is_detail: bool = False) -> None:
        """Insert or update a cached product."""
        ...

    @abstractmethod
    def cache_size(self) -> int:
        """Return total number of cached products."""
        ...

    @abstractmethod
    def vacuum_old(self, max_age_days: int = 30) -> int:
        """Delete entries older than max_age_days. Returns deleted count."""
        ...

    @abstractmethod
    def start_time(self) -> float:
        """Service start epoch (for uptime calculation)."""
        ...

    # ---- Metrics ----
    @abstractmethod
    def record_request(self, cache_hit: bool, duration_ms: float, success: bool) -> None:
        ...

    @abstractmethod
    def record_error(self) -> None:
        ...

    @abstractmethod
    def record_platform_request(self, platform: str) -> None:
        ...

    @abstractmethod
    def stats(self) -> Dict[str, Any]:
        ...

    @abstractmethod
    def platform_counts(self) -> Dict[str, int]:
        ...

    @abstractmethod
    def close(self) -> None:
        """Cleanup connection(s)."""
        ...
