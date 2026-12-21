"""Tests for versioned system endpoints, headers, and honest failure behavior."""

from __future__ import annotations

from fastapi import status
from fastapi.testclient import TestClient

from app.api.deps import get_system_service
from app.db.session import DependencyProbeResult
from app.main import create_app
from app.services.system import SystemService
from tests.conftest import make_test_settings


class _StubDBManager:
    def __init__(self, result: DependencyProbeResult) -> None:
        self._result = result

    def check_connection(self) -> DependencyProbeResult:
        return self._result


class _StubRedisManager:
    def __init__(self, result: DependencyProbeResult) -> None:
        self._result = result

    def check_connection(self) -> DependencyProbeResult:
        return self._result


def test_health_endpoint_returns_ok_and_security_headers(client: TestClient) -> None:
    response = client.get("/api/v1/health", headers={"X-Request-ID": "req-123"})
    assert response.status_code == status.HTTP_200_OK
    payload = response.json()
    assert payload["status"] == "ok"
    assert payload["vertical"] == "WHITE"
    assert payload["environment"] == "test"
    assert response.headers["X-Request-ID"] == "req-123"
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["X-Frame-Options"] == "DENY"


def test_ready_endpoint_reports_503_when_database_is_unavailable() -> None:
    # Target an unreachable port so this test verifies 503 even with live TEST_DATABASE_URL.
    unreachable_settings = make_test_settings(
        DATABASE_URL="postgresql+psycopg://mysa:test@127.0.0.1:59999/mysa_unreachable",
        DB_POOL_TIMEOUT_SECONDS=1,
    )
    app = create_app(settings=unreachable_settings)
    with TestClient(app) as unreachable_client:
        response = unreachable_client.get("/api/v1/ready")
    assert response.status_code == status.HTTP_503_SERVICE_UNAVAILABLE
    payload = response.json()
    assert payload["status"] == "not_ready"
    assert payload["checks"]["database"]["status"] == "unavailable"
    assert payload["checks"]["database"]["required"] is True
    assert payload["checks"]["redis"]["status"] == "not_configured"


def test_ready_endpoint_returns_ready_when_db_ok_and_redis_ok() -> None:
    settings = make_test_settings()
    app = create_app(settings=settings)
    app.dependency_overrides[get_system_service] = lambda: SystemService(
        settings=settings,
        db_manager=_StubDBManager(DependencyProbeResult(status="ok", latency_ms=1.2)),  # type: ignore[arg-type]
        redis_manager=_StubRedisManager(DependencyProbeResult(status="ok", latency_ms=0.5)),  # type: ignore[arg-type]
    )
    with TestClient(app) as test_client:
        response = test_client.get("/api/v1/ready")
    assert response.status_code == status.HTTP_200_OK
    payload = response.json()
    assert payload["status"] == "ready"
    assert payload["checks"]["database"]["status"] == "ok"
    assert payload["checks"]["redis"]["status"] == "ok"


def test_ready_endpoint_returns_degraded_when_optional_redis_unavailable() -> None:
    settings = make_test_settings()
    app = create_app(settings=settings)
    app.dependency_overrides[get_system_service] = lambda: SystemService(
        settings=settings,
        db_manager=_StubDBManager(DependencyProbeResult(status="ok", latency_ms=1.0)),  # type: ignore[arg-type]
        redis_manager=_StubRedisManager(
            DependencyProbeResult(status="unavailable", latency_ms=2.0, error="Connection refused")
        ),  # type: ignore[arg-type]
    )
    with TestClient(app) as test_client:
        response = test_client.get("/api/v1/ready")
    assert response.status_code == status.HTTP_200_OK
    payload = response.json()
    assert payload["status"] == "degraded"
    assert payload["checks"]["database"]["status"] == "ok"
    assert payload["checks"]["redis"]["status"] == "unavailable"


def test_unknown_route_uses_standard_error_envelope(client: TestClient) -> None:
    response = client.get("/api/v1/does-not-exist")
    assert response.status_code == status.HTTP_404_NOT_FOUND
    payload = response.json()
    assert payload["code"] == "http_404"
    assert "message" in payload
    assert "request_id" in payload
