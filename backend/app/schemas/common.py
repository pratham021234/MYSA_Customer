"""Common API envelope, error response, and pagination schemas."""

from __future__ import annotations

from typing import Generic, TypeVar

from pydantic import BaseModel, Field

ItemT = TypeVar("ItemT")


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


class PaginatedResponse(BaseModel, Generic[ItemT]):
    """Standard offset/limit pagination wrapper for collection endpoints."""

    items: list[ItemT]
    total: int = Field(ge=0)
    limit: int = Field(ge=1)
    offset: int = Field(ge=0)
