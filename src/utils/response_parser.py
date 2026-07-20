"""
Shared response-mapping helpers.

Converts raw marketplace payloads into the standard response schema consumed by
the API layer.
"""
import re
from typing import Any, Dict, List, Optional


def safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None:
            return default
        return int(float(value))
    except (ValueError, TypeError):
        return default


def safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        return float(value)
    except (ValueError, TypeError):
        return default


def normalize_price(price_raw: Any, divisor: int = 100000) -> int:
    """
    Many SEA marketplaces return prices in the smallest currency unit with extra
    scaling (e.g. Shopee stores IDR * 100000).
    """
    val = safe_int(price_raw, 0)
    return val // divisor if divisor > 1 else val


def clean_description(text: Optional[str], max_len: int = 500) -> str:
    if not text:
        return ""
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]


def pick_first(*values: Any, default: Any = None) -> Any:
    for v in values:
        if v is not None and v != "":
            return v
    return default


def build_list_response(
    platform: str,
    seed_type: str,
    seed_value: str,
    page: int,
    items: List[Dict[str, Any]],
    next_page: Optional[int],
    has_more: bool,
    total_items: int,
    cached: bool,
) -> Dict[str, Any]:
    return {
        "success": True,
        "seed": {
            "platform": platform,
            "seed_type": seed_type,
            "seed_value": seed_value,
            "page": page,
        },
        "items": items,
        "meta": {
            "next_page": next_page,
            "has_more": has_more,
            "total_items": total_items,
            "cached": cached,
        },
    }


def build_detail_response(
    platform: str,
    data: Dict[str, Any],
    cached: bool,
    fetch_time_ms: int,
) -> Dict[str, Any]:
    return {
        "success": True,
        "data": data,
        "meta": {
            "cached": cached,
            "fetch_time_ms": fetch_time_ms,
        },
    }


def error_response(message: str, error_code: str = "SCRAPE_ERROR", **extra: Any) -> Dict[str, Any]:
    resp: Dict[str, Any] = {
        "success": False,
        "error": {
            "code": error_code,
            "message": message,
        },
    }
    resp["error"].update(extra)
    return resp
