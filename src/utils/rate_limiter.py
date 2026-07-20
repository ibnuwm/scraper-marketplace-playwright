"""
Smart per-platform rate limiter + circuit breaker + hourly quotas.

Features:
- Random delay between [min_ms, max_ms] per platform (not fixed = less detectable)
- Hourly request quota per platform; auto-pause until next hour if exceeded
- Natural schedule (do-not-scrape outside configured active hours)
- Long-break (30s-3min rest) with configurable probability to simulate human pause
- Circuit breaker #1: immediate trip on HTTP 403/429 (for CIRCUIT_BREAKER_SECONDS)
- Circuit breaker #2: failure-window trip (3 failures in 10 minutes -> block for 1 hour)
- Webhook alerts on circuit open / hourly limit hit
- Per-platform success/error/captcha/block counters (used by /metrics)
"""
import asyncio
import random
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Deque, Dict, Optional

from src.config import settings
from src.utils.alerts import send_alert
from src.utils.logger import log


@dataclass
class PlatformState:
    """Tracks per-platform state: rate limit, circuit breaker, counters, quotas."""
    last_request_at: float = 0.0
    min_interval_ms: int = 0
    max_interval_ms: int = 0

    # Circuit breaker (hard trip on 403/429)
    circuit_open_until: float = 0.0

    # Failure window circuit breaker
    failure_timestamps: Deque[float] = field(default_factory=deque)
    window_circuit_open_until: float = 0.0

    # Hourly quota
    hour_bucket_start: float = 0.0
    hour_request_count: int = 0

    # Metrics
    total_requests: int = 0
    success_count: int = 0
    captcha_count: int = 0
    block_count: int = 0
    error_count: int = 0

    # Low success-rate alert de-dupe
    last_low_success_alert_at: float = 0.0

    _lock: asyncio.Lock = field(default_factory=asyncio.Lock)


class RateLimiter:
    """Smart per-platform rate limiter with anti-ban heuristics."""

    def __init__(self):
        self._platforms: Dict[str, PlatformState] = {}
        for platform in ("shopee", "tiktok"):
            lo, hi = settings.rate_limit_range_ms(platform)
            self._platforms[platform] = PlatformState(
                min_interval_ms=lo,
                max_interval_ms=hi,
            )

    def _state(self, platform: str) -> PlatformState:
        if platform not in self._platforms:
            lo, hi = settings.rate_limit_range_ms(platform)
            self._platforms[platform] = PlatformState(min_interval_ms=lo, max_interval_ms=hi)
        return self._platforms[platform]

    # ---------- main acquire ----------
    async def acquire(self, platform: str) -> None:
        """Block until it is safe to make a new request to this platform."""
        state = self._state(platform)
        async with state._lock:
            # 1. Natural schedule gate
            await self._check_schedule(state, platform)

            # 2. Circuit breaker checks
            await self._check_circuit_breakers(state, platform)

            # 3. Hourly quota
            await self._check_hourly_quota(state, platform)

            # 4. Random delay between requests
            now_ms = time.monotonic() * 1000.0
            elapsed = now_ms - state.last_request_at
            needed = random.randint(state.min_interval_ms, state.max_interval_ms)
            if elapsed < needed:
                wait_s = (needed - elapsed) / 1000.0
                log.debug(
                    f"Rate limiting {platform}: sleeping {wait_s:.2f}s (random)",
                    extra={"platform": platform},
                )
                await asyncio.sleep(wait_s)
            state.last_request_at = time.monotonic() * 1000.0

            # 5. Occasional long break (simulate human rest)
            if random.random() < settings.LONG_BREAK_CHANCE:
                break_s = random.uniform(settings.LONG_BREAK_MIN_S, settings.LONG_BREAK_MAX_S)
                log.info(
                    f"{platform}: taking a long break of {break_s:.0f}s (human simulation)",
                    extra={"platform": platform},
                )
                await asyncio.sleep(break_s)
                # After long break, re-check circuit breakers
                await self._check_circuit_breakers(state, platform)

            state.total_requests += 1
            state.hour_request_count += 1

    async def _check_schedule(self, state: PlatformState, platform: str) -> None:
        """If outside active hours, wait until SCHEDULE_ACTIVE_HOUR_START tomorrow."""
        if not settings.SCHEDULE_ENABLED:
            return
        # Use Asia/Jakarta if possible; else fall back to local server time
        # (TZ env can be set to Asia/Jakarta at OS level)
        now = datetime.now()
        hour = now.hour
        start = settings.SCHEDULE_ACTIVE_HOUR_START
        end = settings.SCHEDULE_ACTIVE_HOUR_END
        if start <= hour < end:
            return  # active hours
        # Compute how long until next active window
        if hour >= end:
            # Wait until start of next day
            next_start = now.replace(hour=start, minute=random.randint(0, 30), second=random.randint(0, 59), microsecond=0)
            import datetime as _dt
            next_start = next_start + _dt.timedelta(days=1)
        else:
            # Wait until start today
            next_start = now.replace(hour=start, minute=random.randint(0, 30), second=random.randint(0, 59), microsecond=0)
        wait_s = (next_start - now).total_seconds()
        log.warning(
            f"{platform}: outside active hours ({hour}:00); sleeping {wait_s/3600:.1f}h until {next_start}",
            extra={"platform": platform},
        )
        await asyncio.sleep(wait_s)

    async def _check_circuit_breakers(self, state: PlatformState, platform: str) -> None:
        now = time.time()
        wait_for = 0.0
        reason = None

        if state.circuit_open_until > now:
            wait_for = max(wait_for, state.circuit_open_until - now)
            reason = "403/429 hard-trip"
        if state.window_circuit_open_until > now:
            wait_for = max(wait_for, state.window_circuit_open_until - now)
            reason = "failure window"

        if wait_for > 0:
            log.warning(
                f"Circuit breaker OPEN for {platform} ({reason}), sleeping {wait_for:.0f}s",
                extra={"platform": platform},
            )
            await asyncio.sleep(wait_for)

    async def _check_hourly_quota(self, state: PlatformState, platform: str) -> None:
        now = time.time()
        hour_start = int(now // 3600) * 3600  # epoch of current hour
        if state.hour_bucket_start != hour_start:
            # Roll to new hour bucket
            state.hour_bucket_start = hour_start
            state.hour_request_count = 0
        limit = settings.hourly_limit(platform)
        if state.hour_request_count >= limit:
            # Sleep until next hour (+jitter)
            next_hour = hour_start + 3600
            wait_s = (next_hour - now) + random.uniform(5, 120)  # extra 5s-2min jitter
            log.warning(
                f"{platform}: hourly quota reached ({limit}/h); sleeping {wait_s:.0f}s until next hour",
                extra={"platform": platform},
            )
            if settings.ALERT_ON_HOURLY_LIMIT:
                try:
                    asyncio.get_event_loop().create_task(
                        send_alert(
                            "Hourly quota reached",
                            {"platform": platform, "limit": limit, "wait_seconds": int(wait_s)},
                            color="warning",
                        )
                    )
                except Exception:
                    pass
            await asyncio.sleep(wait_s)
            # Reset after wait
            state.hour_bucket_start = int(time.time() // 3600) * 3600
            state.hour_request_count = 0

    # ---------- outcome recorders ----------
    def record_success(self, platform: str) -> None:
        state = self._state(platform)
        state.success_count += 1
        # Reset hard circuit breaker on success
        if state.circuit_open_until != 0:
            log.info(f"Circuit breaker reset for {platform}", extra={"platform": platform})
            state.circuit_open_until = 0.0
        # Clear failure window breaker if enough successes
        if state.window_circuit_open_until != 0 and state.window_circuit_open_until <= time.time():
            state.window_circuit_open_until = 0.0
            state.failure_timestamps.clear()
        # Check success-rate health
        self._maybe_alert_low_success(state, platform)

    def record_error(self, platform: str) -> None:
        """Generic error (network/parse/etc). NOT a captcha or block."""
        state = self._state(platform)
        state.error_count += 1
        self._record_failure(state, platform)

    def record_captcha(self, platform: str) -> None:
        state = self._state(platform)
        state.captcha_count += 1
        self._record_failure(state, platform)

    def record_rate_limited(self, platform: str) -> None:
        """Called on HTTP 403/429 -> hard circuit breaker trip."""
        state = self._state(platform)
        state.block_count += 1
        state.circuit_open_until = time.time() + settings.CIRCUIT_BREAKER_SECONDS
        log.error(
            f"403/429 detected for {platform}; hard circuit breaker open for "
            f"{settings.CIRCUIT_BREAKER_SECONDS}s",
            extra={"platform": platform},
        )
        if settings.ALERT_ON_CIRCUIT_OPEN:
            try:
                asyncio.get_event_loop().create_task(
                    send_alert(
                        "Circuit Breaker TRIPPED (403/429)",
                        {
                            "platform": platform,
                            "duration_seconds": settings.CIRCUIT_BREAKER_SECONDS,
                            "action": "Rotate proxy / IP immediately",
                        },
                        color="danger",
                    )
                )
            except Exception:
                pass
        self._record_failure(state, platform)

    def _record_failure(self, state: PlatformState, platform: str) -> None:
        """Add failure to the rolling window; trip window breaker if threshold exceeded."""
        now = time.time()
        state.failure_timestamps.append(now)
        # Purge old entries
        cutoff = now - settings.CIRCUIT_WINDOW_SECONDS
        while state.failure_timestamps and state.failure_timestamps[0] < cutoff:
            state.failure_timestamps.popleft()
        if len(state.failure_timestamps) >= settings.CIRCUIT_WINDOW_THRESHOLD:
            state.window_circuit_open_until = now + settings.CIRCUIT_BLOCK_SECONDS
            state.failure_timestamps.clear()
            log.error(
                f"{platform}: {settings.CIRCUIT_WINDOW_THRESHOLD} failures in last "
                f"{settings.CIRCUIT_WINDOW_SECONDS}s; blocking for {settings.CIRCUIT_BLOCK_SECONDS}s",
                extra={"platform": platform},
            )
            if settings.ALERT_ON_CIRCUIT_OPEN:
                try:
                    asyncio.get_event_loop().create_task(
                        send_alert(
                            "Failure-window circuit breaker TRIPPED",
                            {
                                "platform": platform,
                                "failures": settings.CIRCUIT_WINDOW_THRESHOLD,
                                "window_seconds": settings.CIRCUIT_WINDOW_SECONDS,
                                "block_seconds": settings.CIRCUIT_BLOCK_SECONDS,
                            },
                            color="danger",
                        )
                    )
                except Exception:
                    pass

    def _maybe_alert_low_success(self, state: PlatformState, platform: str) -> None:
        if not settings.ALERT_ON_LOW_SUCCESS_RATE:
            return
        if state.total_requests < 20:
            return  # need minimum sample
        rate = state.success_count / state.total_requests
        now = time.time()
        if rate < settings.SUCCESS_RATE_WARN_THRESHOLD and now - state.last_low_success_alert_at > 3600:
            state.last_low_success_alert_at = now
            log.warning(f"{platform}: success rate {rate:.0%} is below threshold",
                        extra={"platform": platform})
            try:
                asyncio.get_event_loop().create_task(
                    send_alert(
                        "Low success rate warning",
                        {
                            "platform": platform,
                            "success_rate": f"{rate:.1%}",
                            "threshold": f"{settings.SUCCESS_RATE_WARN_THRESHOLD:.0%}",
                            "total_requests": state.total_requests,
                        },
                        color="warning",
                    )
                )
            except Exception:
                pass

    # ---------- queries (used by /health / /metrics) ----------
    def metrics(self, platform: Optional[str] = None) -> Dict[str, Any]:
        """Return counters for one platform (or all platforms if None)."""
        platforms = [platform] if platform else list(self._platforms.keys())
        out: Dict[str, Any] = {}
        for p in platforms:
            s = self._state(p)
            total = s.total_requests
            success_rate = (s.success_count / total) if total > 0 else 1.0
            out[p] = {
                "total_requests": s.total_requests,
                "success_count": s.success_count,
                "captcha_count": s.captcha_count,
                "block_count": s.block_count,
                "error_count": s.error_count,
                "success_rate": round(success_rate, 4),
                "hourly_count": s.hour_request_count,
                "hourly_limit": settings.hourly_limit(p),
                "circuit_open_until": int(s.circuit_open_until) if s.circuit_open_until > time.time() else None,
                "window_block_until": int(s.window_circuit_open_until) if s.window_circuit_open_until > time.time() else None,
            }
        if platform:
            return out.get(platform, {})
        return out

    def circuit_open_until(self, platform: str) -> Optional[float]:
        state = self._state(platform)
        now = time.time()
        until = max(state.circuit_open_until, state.window_circuit_open_until)
        return until if until > now else None

    def is_available(self, platform: str) -> bool:
        return self.circuit_open_until(platform) is None


# Shared singleton
limiter = RateLimiter()
