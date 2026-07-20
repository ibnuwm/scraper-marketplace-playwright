"""
API Key authentication dependency.

Protects all scrape endpoints so they aren't exposed to the public internet.
Clients must send header:  X-API-Key: <your-key>

If API_KEY is not set in env, auth is BYPASSED (with a warning logged) for
local development convenience - but in production you MUST set it.
"""
from fastapi import Depends, Header, HTTPException, status

from src.config import settings
from src.utils.logger import log


def _valid_keys() -> set:
    keys = set(settings.API_KEYS_ALLOWED)
    if settings.API_KEY:
        keys.add(settings.API_KEY)
    return keys


async def verify_api_key(x_api_key: str = Header(default="")) -> None:
    valid = _valid_keys()
    if not valid:
        # No keys configured - warn once and allow (for local dev)
        log.warning(
            "SECURITY: API_KEY is not set! Endpoints are publicly accessible. "
            "Set API_KEY in .env for production."
        )
        return
    if x_api_key not in valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key header",
        )
