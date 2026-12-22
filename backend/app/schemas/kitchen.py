"""Strict Pydantic v2 schemas for kitchen stations, routing, dispatch & KDS."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

StationType = Literal["main", "pizza", "beverage", "dessert", "grill", "bar", "cold", "custom"]
KdsAction = Literal["start", "ready", "recall", "complete", "delay", "note"]


class KitchenStationCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=1, max_length=40, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")
    name: str = Field(min_length=1, max_length=120)
    station_type: StationType = "main"
    is_default_fallback: bool = False
    display_order: int = Field(default=0, ge=0)

    @field_validator("name")
    @classmethod
    def clean_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Station name cannot be blank.")
        return s


class KitchenStationUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    station_type: StationType | None = None
    is_default_fallback: bool | None = None
    is_active: bool | None = None
    display_order: int | None = Field(default=None, ge=0)


class KitchenStationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    branch_id: uuid.UUID
    code: str
    name: str
    station_type: str
    is_default_fallback: bool
    is_active: bool
    display_order: int
    created_at: datetime
    updated_at: datetime


class KitchenAssignmentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    station_id: uuid.UUID
    menu_category_id: uuid.UUID | None = None
    menu_item_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def check_exclusive_target(self) -> KitchenAssignmentCreateRequest:
        if (self.menu_category_id is None) == (self.menu_item_id is None):
            raise ValueError("Specify exactly one of menu_category_id or menu_item_id.")
        return self


class KitchenAssignmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    branch_id: uuid.UUID
    station_id: uuid.UUID
    menu_category_id: uuid.UUID | None
    menu_item_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


class DispatchLineInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order_item_id: uuid.UUID
    quantity: int = Field(ge=1, le=50)


class OrderDispatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=8, max_length=128)
    lines: list[DispatchLineInput] | None = Field(default=None, max_length=100)
    reason: str | None = Field(default=None, max_length=400)


class KdsItemActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: KdsAction
    quantity: int | None = Field(default=None, ge=1, le=50)
    reason: str | None = Field(default=None, max_length=400)
    note: str | None = Field(default=None, max_length=300)


class KitchenTicketItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    ticket_id: uuid.UUID
    order_item_id: uuid.UUID
    item_name_snapshot: str
    variant_name_snapshot: str | None
    modifier_snapshots: list[dict[str, Any]]
    dietary_labels_snapshot: list[str]
    allergen_status_snapshot: str
    allergen_codes_snapshot: list[str]
    item_note_snapshot: str | None
    quantity_dispatched: int
    quantity_queued: int
    quantity_preparing: int
    quantity_ready: int
    quantity_completed: int
    post_dispatch_cancelled_qty: int
    status: str
    delay_reported: bool
    delay_note: str | None
    operational_note: str | None
    started_at: datetime | None
    ready_at: datetime | None
    completed_at: datetime | None


class KitchenTicketResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    branch_id: uuid.UUID
    order_id: uuid.UUID
    station_id: uuid.UUID
    ticket_number: str
    order_number_snapshot: str
    table_label_snapshot: str | None
    station_code_snapshot: str
    station_name_snapshot: str
    customer_note_snapshot: str | None
    status: str
    dispatched_at: datetime
    items: list[KitchenTicketItemResponse] = Field(default_factory=list)


class OrderEventSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_item_id: uuid.UUID | None
    event_type: str
    previous_state: str | None
    new_state: str | None
    actor_type: str
    reason: str | None
    created_at: datetime


class StaffCancellationItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    order_id: uuid.UUID
    order_item_id: uuid.UUID
    cancellation_type: str
    status: str
    quantity_requested: int
    quantity_approved: int
    reason: str | None
    related_dispatch_state: str
    financial_adjustment_amount: str
    requested_at: datetime
    reviewed_at: datetime | None
    review_note: str | None
