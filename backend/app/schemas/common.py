"""Common API envelope and error response schemas."""

from __future__ import annotations

from pydantic import BaseModel, Field


class ErrorDetail(BaseModel):
    """Structured detail for a single validation or domain error item."""

    field: str | None = None
    reason: str


class ErrorResponse(BaseModel):
    """Consistent error envelope returned by all backend exception handlers."""

    code: str
    message: str
    details: list[ErrorDetail] = Field(default_factory=list)
    request_id: str | None = None
