"""Schemas for system liveness and dependency readiness endpoints."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

DependencyStatus = Literal["ok", "unavailable", "not_configured"]


class HealthResponse(BaseModel):
    """Liveness response proving the API process is running."""

    status: Literal["ok"]
    service: str
    version: str
    environment: str
    vertical: Literal["WHITE"] = "WHITE"
    timestamp: datetime


class DependencyCheck(BaseModel):
    """Status of an individual backing service dependency."""

    status: DependencyStatus
    required: bool
    latency_ms: float | None = None
    error: str | None = None


class ReadinessResponse(BaseModel):
    """Readiness response reporting real connectivity to backing services."""

    status: Literal["ready", "degraded", "not_ready"]
    service: str
    version: str
    environment: str
    timestamp: datetime
    checks: dict[str, DependencyCheck]
