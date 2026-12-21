"""System liveness and readiness verification service."""

from __future__ import annotations

from datetime import UTC, datetime

from app.core.config import Settings
from app.db.redis import RedisManager
from app.db.session import DatabaseManager
from app.schemas.system import DependencyCheck, HealthResponse, ReadinessResponse


class SystemService:
    """Evaluates live process liveness and backing-service readiness."""

    def __init__(
        self,
        settings: Settings,
        db_manager: DatabaseManager,
        redis_manager: RedisManager,
    ) -> None:
        self._settings = settings
        self._db = db_manager
        self._redis = redis_manager

    def get_health(self) -> HealthResponse:
        return HealthResponse(
            status="ok",
            service=self._settings.APP_NAME,
            version=self._settings.APP_VERSION,
            environment=self._settings.APP_ENV,
            timestamp=datetime.now(UTC),
        )

    def get_readiness(self) -> tuple[ReadinessResponse, bool]:
        """Run live checks against PostgreSQL (required) and Redis (optional in Step 1)."""
        db_probe = self._db.check_connection()
        redis_probe = self._redis.check_connection()

        checks: dict[str, DependencyCheck] = {
            "database": DependencyCheck(
                status=db_probe.status,  # type: ignore[arg-type]
                required=True,
                latency_ms=db_probe.latency_ms,
                error=db_probe.error,
            ),
            "redis": DependencyCheck(
                status=redis_probe.status,  # type: ignore[arg-type]
                required=False,
                latency_ms=redis_probe.latency_ms,
                error=redis_probe.error,
            ),
        }

        if db_probe.status != "ok":
            overall = "not_ready"
            is_ready = False
        elif redis_probe.status == "unavailable":
            overall = "degraded"
            is_ready = True
        else:
            overall = "ready"
            is_ready = True

        response = ReadinessResponse(
            status=overall,
            service=self._settings.APP_NAME,
            version=self._settings.APP_VERSION,
            environment=self._settings.APP_ENV,
            timestamp=datetime.now(UTC),
            checks=checks,
        )
        return response, is_ready
