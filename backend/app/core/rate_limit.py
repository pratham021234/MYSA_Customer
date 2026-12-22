"""Redis-backed atomic fixed-window rate limiter with explicit fail-closed semantics.

Security behavior:
- Uses an atomic Redis Lua script (`INCR` + `EXPIRE` on first hit + `TTL`).
- Never logs raw emails, tokens, or secrets — callers hash dynamic identifiers.
- When Redis is unavailable or unconfigured:
  - If RATE_LIMIT_FAIL_CLOSED is true (mandatory in staging/production), raises
    HTTP 503 ServiceUnavailableError rather than silently disabling brute-force controls.
  - Only when explicitly configured RATE_LIMIT_FAIL_CLOSED=false (dev/test) does it
    allow requests through with a warning log.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass

from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.exceptions import ServiceUnavailableError, TooManyRequestsError
from app.db.redis import RedisManager

logger = logging.getLogger("mysa.rate_limit")

_INCR_WITH_EXPIRE_LUA = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('TTL', KEYS[1])
return {current, ttl}
"""


@dataclass(frozen=True)
class RateLimitRule:
    bucket: str
    limit: int
    window_seconds: int


AUTH_RATE_LIMITS: dict[str, RateLimitRule] = {
    "register": RateLimitRule(bucket="auth:register", limit=10, window_seconds=300),
    "login": RateLimitRule(bucket="auth:login", limit=10, window_seconds=60),
    "mfa_verify": RateLimitRule(bucket="auth:mfa", limit=8, window_seconds=300),
    "refresh": RateLimitRule(bucket="auth:refresh", limit=30, window_seconds=60),
    "password_forgot": RateLimitRule(bucket="auth:pw_forgot", limit=5, window_seconds=900),
    "password_reset": RateLimitRule(bucket="auth:pw_reset", limit=8, window_seconds=900),
}

PUBLIC_QR_RATE_LIMITS: dict[str, RateLimitRule] = {
    "qr_resolve": RateLimitRule(bucket="public:qr_resolve", limit=30, window_seconds=60),
    "public_menu": RateLimitRule(bucket="public:menu", limit=60, window_seconds=60),
    "session_end": RateLimitRule(bucket="public:session_end", limit=20, window_seconds=60),
}

PUBLIC_ORDER_RATE_LIMITS: dict[str, RateLimitRule] = {
    "cart_validate": RateLimitRule(bucket="public:cart_validate", limit=60, window_seconds=60),
    "order_submit": RateLimitRule(bucket="public:order_submit", limit=20, window_seconds=60),
    "order_confirm": RateLimitRule(bucket="public:order_confirm", limit=20, window_seconds=60),
    "order_read": RateLimitRule(bucket="public:order_read", limit=60, window_seconds=60),
    "order_cancel": RateLimitRule(bucket="public:order_cancel", limit=20, window_seconds=60),
}

PUBLIC_BILLING_RATE_LIMITS: dict[str, RateLimitRule] = {
    "bill_read": RateLimitRule(bucket="public:bill_read", limit=60, window_seconds=60),
    "payment_intent": RateLimitRule(bucket="public:pay_intent", limit=20, window_seconds=60),
    "webhook": RateLimitRule(bucket="public:pay_webhook", limit=120, window_seconds=60),
}


def hash_rate_limit_subject(raw_subject: str) -> str:
    return hashlib.sha256(raw_subject.strip().lower().encode("utf-8")).hexdigest()[:24]


class RateLimiter:
    """Enforces rate limits using Redis atomic counters."""

    def __init__(self, settings: Settings, redis_manager: RedisManager) -> None:
        self._settings = settings
        self._redis = redis_manager

    def enforce(self, rule: RateLimitRule, subject: str) -> None:
        if not self._settings.RATE_LIMIT_ENABLED:
            return

        client = self._redis.client
        if client is None:
            self._handle_unavailable(rule.bucket, reason="redis_not_configured")
            return

        key = f"mysa:rl:{rule.bucket}:{hash_rate_limit_subject(subject)}"
        try:
            result = client.eval(_INCR_WITH_EXPIRE_LUA, 1, key, rule.window_seconds)
            count = int(result[0])  # type: ignore[index]
            ttl = max(int(result[1]), 1)  # type: ignore[index]
        except RedisError as exc:
            self._handle_unavailable(rule.bucket, reason=exc.__class__.__name__)
            return

        if count > rule.limit:
            logger.warning("Rate limit exceeded for bucket=%s count=%d", rule.bucket, count)
            raise TooManyRequestsError(
                message="Too many requests. Please wait before trying again.",
                retry_after_seconds=ttl,
            )

    def _handle_unavailable(self, bucket: str, *, reason: str) -> None:
        if self._settings.RATE_LIMIT_FAIL_CLOSED:
            logger.error(
                "Rate limiter unavailable for bucket=%s (%s); failing closed.",
                bucket,
                reason,
            )
            raise ServiceUnavailableError(
                "Security rate-limiting service is temporarily unavailable."
            )
        logger.warning(
            "Rate limiter unavailable for bucket=%s (%s); failing open (dev/test only).",
            bucket,
            reason,
        )
