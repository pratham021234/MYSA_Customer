"""Optional Redis client lifecycle and connectivity probe."""

from __future__ import annotations

import logging
import time

import redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.db.session import DependencyProbeResult

logger = logging.getLogger("mysa.redis")


class RedisManager:
    """Manages an optional Redis client used for future caching, queues, and realtime."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client: redis.Redis[str] | None = None
        if settings.REDIS_URL is not None:
            self._client = redis.Redis.from_url(
                settings.REDIS_URL.get_secret_value(),
                decode_responses=True,
                socket_connect_timeout=settings.REDIS_CONNECT_TIMEOUT_SECONDS,
                socket_timeout=settings.REDIS_CONNECT_TIMEOUT_SECONDS,
            )

    @property
    def is_configured(self) -> bool:
        return self._client is not None

    @property
    def client(self) -> redis.Redis[str] | None:
        return self._client

    def check_connection(self) -> DependencyProbeResult:
        """Ping Redis if configured; return 'not_configured' otherwise."""
        if self._client is None:
            return DependencyProbeResult(status="not_configured")

        started = time.perf_counter()
        try:
            self._client.ping()
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            return DependencyProbeResult(status="ok", latency_ms=latency_ms)
        except RedisError as exc:
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.warning(
                "Redis connectivity check failed for %s: %s",
                self._settings.redacted_redis_url,
                exc.__class__.__name__,
            )
            return DependencyProbeResult(
                status="unavailable",
                latency_ms=latency_ms,
                error=f"Redis connection failed ({exc.__class__.__name__}).",
            )

    def close(self) -> None:
        """Close the Redis connection pool if initialized."""
        if self._client is not None:
            self._client.close()
