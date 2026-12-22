"""Strict Pydantic v2 schemas for WHITE cart validation, orders, cancellations & events."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class CartLineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    item_ref: str = Field(min_length=4, max_length=64)
    variant_ref: str | None = Field(default=None, max_length=64)
    modifier_option_refs: list[str] = Field(default_factory=list, max_length=50)
    quantity: int = Field(ge=1, le=50)
    note: str | None = Field(default=None, max_length=300)

    @field_validator("note")
    @classmethod
    def clean_note(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        return s or None


class CartValidateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_menu_version_number: int = Field(ge=1)
    lines: list[CartLineInput] = Field(min_length=1, max_length=50)


class OrderSubmitRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=8, max_length=128)
    expected_menu_version_number: int = Field(ge=1)
    lines: list[CartLineInput] = Field(min_length=1, max_length=50)
    customer_note: str | None = Field(default=None, max_length=500)

    @field_validator("idempotency_key")
    @classmethod
    def strip_key(cls, v: str) -> str:
        s = v.strip()
        if len(s) < 8:
            raise ValueError("idempotency_key must be at least 8 characters.")
        return s

    @field_validator("customer_note")
    @classmethod
    def clean_note(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        return s or None


class OrderItemCancelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=8, max_length=128)
    quantity: int = Field(ge=1, le=50)
    reason: str | None = Field(default=None, max_length=400)


class OrderItemCancellationRequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=8, max_length=128)
    quantity: int = Field(ge=1, le=50)
    reason: str = Field(min_length=3, max_length=400)


# --- Public Customer Responses (NO internal UUIDs or staff-only fields!) ---


class ValidatedModifierSnapshot(BaseModel):
    group_name: str
    option_name: str
    price_adjustment: str


class ValidatedCartLine(BaseModel):
    item_ref: str
    item_name: str
    variant_ref: str | None = None
    variant_name: str | None = None
    modifiers: list[ValidatedModifierSnapshot]
    unit_price: str
    quantity: int
    line_subtotal: str
    note: str | None = None
    branch_override_applied: bool


class CartValidateResponse(BaseModel):
    menu_version_number: int
    currency_code: str
    lines: list[ValidatedCartLine]
    subtotal_amount: str
    tax_amount: str
    tax_configured: bool
    tax_disclosure: str
    total_amount: str


class PublicCancellationRecord(BaseModel):
    cancellation_type: str
    status: str
    quantity_requested: int
    quantity_approved: int
    reason: str | None = None
    financial_adjustment_amount: str
    requested_at: datetime
    reviewed_at: datetime | None = None
    review_note: str | None = None


class PublicOrderItemResponse(BaseModel):
    item_ref: str
    item_name: str
    variant_name: str | None = None
    modifiers: list[ValidatedModifierSnapshot]
    dietary_labels: list[str]
    allergen_status: str
    allergen_codes: list[str]
    unit_price: str
    quantity_ordered: int
    quantity_cancelled: int
    quantity_dispatched: int
    quantity_post_dispatch_cancelled: int = 0
    quantity_prepared: int = 0
    quantity_cancellable: int
    line_subtotal: str
    status: str
    item_note: str | None = None
    cancellation_deadline_at: datetime | None = None
    cancellations: list[PublicCancellationRecord] = Field(default_factory=list)


class PublicOrderResponse(BaseModel):
    order_ref: str
    order_number: str
    status: str
    menu_version_number: int
    currency_code: str
    subtotal_amount: str
    tax_amount: str
    tax_configured: bool
    tax_disclosure: str
    total_amount: str
    customer_note: str | None = None
    table_label: str | None = None
    submitted_at: datetime
    confirmed_at: datetime | None = None
    cancellation_deadline_at: datetime | None = None
    server_now: datetime
    items: list[PublicOrderItemResponse]


# --- Staff Foundation Schemas (RBAC-gated, Step 8 UI foundation) ---


class StaffDispatchItemRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(ge=1, le=50)
    reason: str | None = Field(default=None, max_length=400)


class StaffCancellationReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approve", "reject"]
    quantity_approved: int | None = Field(default=None, ge=0, le=50)
    review_note: str | None = Field(default=None, max_length=400)


class StaffOrderItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    item_ref: str
    item_name_snapshot: str
    variant_name_snapshot: str | None
    modifier_snapshots: list[ValidatedModifierSnapshot] = Field(default_factory=list)
    dietary_labels_snapshot: list[str] = Field(default_factory=list)
    allergen_status_snapshot: str = "unknown"
    allergen_codes_snapshot: list[str] = Field(default_factory=list)
    unit_price: str
    quantity_ordered: int
    quantity_cancelled: int
    quantity_dispatched: int
    quantity_post_dispatch_cancelled: int = 0
    quantity_prepared: int
    line_subtotal: str
    status: str
    item_note: str | None


class StaffOrderResponse(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    branch_id: uuid.UUID
    table_id: uuid.UUID | None
    table_label: str | None = None
    order_number: str
    order_ref: str
    status: str
    menu_version_number: int
    currency_code: str
    subtotal_amount: str
    tax_amount: str
    tax_configured: bool
    total_amount: str
    customer_note: str | None
    submitted_at: datetime
    confirmed_at: datetime | None
    cancellation_deadline_at: datetime | None
    version: int
    pending_cancellation_count: int = 0
    items: list[StaffOrderItemResponse]
    events: list[dict[str, object]] = Field(default_factory=list)
    cancellations: list[dict[str, object]] = Field(default_factory=list)
