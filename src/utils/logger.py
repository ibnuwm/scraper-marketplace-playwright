"""
Structured JSON logger.
Outputs one JSON object per line so it's easy to ingest into ELK/Loki/Datadog/etc.
Also writes to a rotating file in the logs/ directory.
"""
import json
import logging
import sys
import time
from pathlib import Path
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

from src.config import settings


class JsonFormatter(logging.Formatter):
    """Formats each log record as a single-line JSON object."""

    def format(self, record: logging.LogRecord) -> str:
        log_obj = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(),
            "level": record.levelname.lower(),
            "message": record.getMessage(),
        }
        # Attach any extra fields passed via logger.info(..., extra={...})
        for key in (
            "platform",
            "endpoint",
            "seed_type",
            "seed_value",
            "product_url",
            "duration_ms",
            "cache_hit",
            "item_count",
            "status_code",
            "error_message",
            "error_stack",
            "url",
        ):
            if hasattr(record, key):
                log_obj[key] = getattr(record, key)
        if record.exc_info:
            log_obj["error_stack"] = self.formatException(record.exc_info)
        return json.dumps(log_obj, ensure_ascii=False)


def get_logger(name: str = "scraper") -> logging.Logger:
    """Return a singleton JSON logger configured for both console and file."""
    logger = logging.getLogger(name)
    if getattr(logger, "_configured", False):
        return logger

    logger.setLevel(getattr(logging, settings.LOG_LEVEL, logging.INFO))
    logger.propagate = False

    formatter = JsonFormatter()

    # Console handler (stdout so Docker/K8s can capture)
    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setFormatter(formatter)
    logger.addHandler(stream_handler)

    # File handler (rotating)
    log_dir = Path(settings.LOG_DIR)
    log_dir.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        log_dir / "scraper.log",
        maxBytes=10 * 1024 * 1024,  # 10 MB
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    logger._configured = True  # type: ignore[attr-defined]
    return logger


log = get_logger()


def time_ms() -> float:
    """Current monotonic time in milliseconds."""
    return time.monotonic() * 1000.0
