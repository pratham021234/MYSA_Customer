"""System liveness and readiness endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import get_system_service
from app.schemas.system import HealthResponse, ReadinessResponse
from app.services.system import SystemService

router = APIRouter()


@router.get(
    "/health",
    response_model=HealthResponse,
    summary="Process liveness check",
    description="Confirms the MYSA API process is running. Does not query backing services.",
)
def health(
    service: SystemService = Depends(get_system_service),  # noqa: B008
) -> HealthResponse:
    return service.get_health()


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={
        status.HTTP_503_SERVICE_UNAVAILABLE: {
            "model": ReadinessResponse,
            "description": "One or more required backing services are unavailable.",
        }
    },
    summary="Service readiness check",
    description=(
        "Verifies live PostgreSQL connectivity (required) and Redis connectivity "
        "(optional in Step 1). Returns HTTP 503 when PostgreSQL cannot be reached."
    ),
)
def ready(
    response: Response,
    service: SystemService = Depends(get_system_service),  # noqa: B008
) -> ReadinessResponse:
    payload, is_ready = service.get_readiness()
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return payload
