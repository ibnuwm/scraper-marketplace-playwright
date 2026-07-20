"""
Simple alerting via HTTP webhook (Discord/Slack/Telegram-compatible).

- Used to notify when circuit breaker trips or persistent captcha occurs.
- Fire-and-forget (never blocks the scrape path).
"""
import asyncio
from typing import Any, Dict

import httpx

from src.config import settings
from src.utils.logger import log


async def send_alert(title: str, fields: Dict[str, Any], color: str = "warning") -> None:
    """
    Send an alert webhook. Best effort - failures are logged but never raised.

    Supports Discord-style webhook payloads out of the box. For Slack/Teams/Telegram
    the payload shape differs; users can swap this to their format as needed.
    """
    if not settings.ALERT_WEBHOOK_URL:
        return

    # Discord embed payload
    payload = {
        "content": None,
        "embeds": [
            {
                "title": f"🚨 Scraper Alert: {title}",
                "color": 0xFF9900 if color == "warning" else 0xCC0000,
                "fields": [{"name": k, "value": str(v)[:1000], "inline": False} for k, v in fields.items()],
                "footer": {"text": "marketplace-scraper-service"},
            }
        ],
    }

    async def _send():
        try:
            async with httpx.AsyncClient(timeout=5.0) as client:
                r = await client.post(settings.ALERT_WEBHOOK_URL, json=payload)
                if r.status_code >= 400:
                    log.warning(f"Alert webhook returned {r.status_code}: {r.text[:200]}")
        except Exception as e:
            log.warning(f"Failed to send alert webhook: {e}")

    # Fire and forget
    try:
        asyncio.create_task(_send())
    except Exception:
        pass  # don't crash on alert failure
