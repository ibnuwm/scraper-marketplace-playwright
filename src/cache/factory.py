"""
Cache factory. Selects SQLite or MySQL backend based on DB_TYPE env var.

Usage (in any module):
    from src.cache.factory import cache
    cache.get_product(...)
"""
from src.cache.base_cache import BaseCache
from src.config import settings
from src.utils.logger import log


_cache: BaseCache | None = None


def _build_mysql_url() -> str:
    """Build SQLAlchemy MySQL URL from env vars."""
    user = settings.MYSQL_USER
    password = settings.MYSQL_PASSWORD
    host = settings.MYSQL_HOST
    port = settings.MYSQL_PORT
    db = settings.MYSQL_DATABASE
    # Add charset + timezone params for reliability
    return (
        f"mysql+pymysql://{user}:{password}@{host}:{port}/{db}"
        f"?charset=utf8mb4&use_unicode=1"
    )


def get_cache() -> BaseCache:
    """Return the configured cache singleton (lazy init)."""
    global _cache
    if _cache is not None:
        return _cache

    db_type = settings.DB_TYPE.lower().strip()

    if db_type == "mysql" or db_type == "mariadb":
        from src.cache.mysql_cache import MysqlCache
        url = settings.MYSQL_URL or _build_mysql_url()
        _cache = MysqlCache(url)
    elif db_type == "sqlite":
        from src.cache.sqlite_cache import SqliteCache
        _cache = SqliteCache(settings.SQLITE_PATH)
    else:
        log.warning(f"Unknown DB_TYPE={db_type!r}; falling back to sqlite")
        from src.cache.sqlite_cache import SqliteCache
        _cache = SqliteCache(settings.SQLITE_PATH)

    return _cache


# Import-time singleton
cache = get_cache()
