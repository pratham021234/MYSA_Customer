"""Strict Pydantic v2 schemas for WHITE tables, QR identities, guest sessions & public menu."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

TableStatus = Literal["active", "inactive", "archived"]
QrTargetType = Literal["branch", "table"]
QrStatus = Literal["active", "inactive", "revoked"]


# --- Dining Tables ---


class DiningTableCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    table_code: str = Field(min_length=1, max_length=32, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")
    label: str = Field(min_length=1, max_length=80)
    area_section: str | None = Field(default=None, max_length=80)
    capacity: int | None = Field(default=None, ge=1, le=100)
    display_order: int = Field(default=0, ge=0)

    @field_validator("label")
    @classmethod
    def strip_label(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Table label cannot be blank.")
        return s

    @field_validator("area_section")
    @classmethod
    def strip_section(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return v.strip() or None


class DiningTableUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str | None = Field(default=None, min_length=1, max_length=80)
    area_section: str | None = Field(default=None, max_length=80)
    capacity: int | None = Field(default=None, ge=1, le=100)
    display_order: int | None = Field(default=None, ge=0)
    status: Literal["active", "inactive"] | None = None

    @field_validator("label")
    @classmethod
    def strip_label(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        if not s:
            raise ValueError("Table label cannot be blank.")
        return s


class DiningTableResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    branch_id: uuid.UUID
    table_code: str
    label: str
    area_section: str | None
    capacity: int | None
    display_order: int
    status: str
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


# --- Admin QR Identity Management ---


class QrIdentityCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_type: QrTargetType
    table_id: uuid.UUID | None = None
    label: str | None = Field(default=None, max_length=120)
    expires_at: datetime | None = None


class QrIdentityStatusUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["active", "inactive"]


class QrIdentityResponse(BaseModel):
    """Non-secret metadata returned when listing/reading QR credentials."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    branch_id: uuid.UUID
    table_id: uuid.UUID | None
    target_type: str
    label: str | None
    token_prefix: str
    status: str
    expires_at: datetime | None
    revoked_at: datetime | None
    rotated_from_qr_id: uuid.UUID | None
    last_scanned_at: datetime | None
    scan_count: int
    created_at: datetime
    updated_at: datetime


class QrIdentityIssuedResponse(BaseModel):
    """Returned ONCE upon creation or rotation — contains raw token & printable SVG QR."""

    qr: QrIdentityResponse
    raw_token: str
    public_url: str
    qr_svg: str
    warning: str = (
        "This raw QR credential is shown only once and is stored solely as a SHA-256 hash. "
        "Download or print the QR now; rotate the credential if lost."
    )


# --- Public Customer-Facing QR & Menu Schemas (NO internal/admin data!) ---


class PublicVenueInfo(BaseModel):
    brand_name: str
    branch_name: str
    city: str
    state_region: str
    timezone: str
    currency_code: str


class PublicTableInfo(BaseModel):
    label: str
    area_section: str | None = None


class PublicQrResolveResponse(BaseModel):
    public_reference: str
    expires_at: datetime
    venue: PublicVenueInfo
    table: PublicTableInfo | None = None
    has_published_menu: bool


class PublicModifierOption(BaseModel):
    option_ref: str
    name: str
    price_adjustment: str
    is_default: bool


class PublicModifierGroup(BaseModel):
    group_ref: str
    name: str
    description: str | None = None
    selection_type: str
    is_required: bool
    min_selections: int
    max_selections: int
    options: list[PublicModifierOption]


class PublicItemVariant(BaseModel):
    variant_ref: str
    name: str
    price: str
    is_default: bool


class PublicMenuItem(BaseModel):
    item_ref: str
    name: str
    short_description: str | None = None
    full_description: str | None = None
    has_variants: bool
    base_price: str | None = None
    currency_code: str
    prep_time_minutes: int | None = None
    availability_status: str
    availability_reason: str | None = None
    allergen_status: str
    dietary_labels: list[str]
    allergen_codes: list[str]
    variants: list[PublicItemVariant]
    modifier_groups: list[PublicModifierGroup]


class PublicMenuCategory(BaseModel):
    name: str
    description: str | None = None
    items: list[PublicMenuItem]


class PublicMenuDetail(BaseModel):
    name: str
    description: str | None = None
    menu_type: str
    locale: str
    timezone: str
    currency_code: str
    published_version_number: int
    published_at: str | None = None
    selection_rule: str
    categories: list[PublicMenuCategory]


class PublicCustomerMenuResponse(BaseModel):
    public_reference: str
    session_expires_at: datetime
    venue: PublicVenueInfo
    table: PublicTableInfo | None = None
    menu: PublicMenuDetail | None = None
    unavailable_reason: str | None = None
