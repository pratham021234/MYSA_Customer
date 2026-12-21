"""Pydantic v2 schemas for WHITE onboarding, venue profiles, hours, services, and policies."""

from __future__ import annotations

import re
import uuid
from datetime import datetime, time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.organization import (
    _strip_optional,
    _validate_iso2,
    _validate_iso3,
    _validate_optional_email,
    _validate_slug,
    _validate_timezone,
)

OnboardingStep = Literal[
    "not_started",
    "organization_created",
    "brand_configured",
    "branch_created",
    "venue_configured",
    "completed",
]

ServiceModeKey = Literal[
    "dine_in",
    "takeaway",
    "pickup",
    "counter_ordering",
    "table_service",
]

ServiceAvailability = Literal["unconfigured", "configured", "paused"]

PolicyType = Literal[
    "cancellation",
    "service_request",
    "guest_access",
    "table_sharing",
    "tax_reference",
]

_HEX_COLOR_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_URL_RE = re.compile(r"^https?://[^\s/$.?#].[^\s]*$")


def _validate_optional_url(value: str | None) -> str | None:
    cleaned = _strip_optional(value)
    if cleaned is None:
        return None
    if not _URL_RE.match(cleaned):
        raise ValueError("URL must start with http:// or https://.")
    return cleaned


def _validate_phone(value: str | None) -> str | None:
    cleaned = _strip_optional(value)
    if cleaned is None:
        return None
    compact = re.sub(r"[\s()-]+", "", cleaned)
    if not re.match(r"^\+?[0-9]{7,15}$", compact):
        raise ValueError("Phone number must contain 7 to 15 digits (optional leading +).")
    return compact


# ---- Onboarding ----


class OnboardingStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    idempotency_key: str | None = Field(default=None, max_length=128)


class OnboardingOrganizationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    legal_name: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=160)
    slug: str = Field(min_length=2, max_length=80)
    country_code: str = Field(min_length=2, max_length=2)
    timezone: str = Field(min_length=1, max_length=64)
    default_language: str = Field(default="en", min_length=2, max_length=16)
    default_currency: str = Field(default="INR", min_length=3, max_length=3)
    contact_email: str | None = Field(default=None, max_length=254)
    contact_phone: str | None = Field(default=None, max_length=32)
    idempotency_key: str | None = Field(default=None, max_length=128)

    @field_validator("legal_name", "display_name")
    @classmethod
    def strip_req(cls, v: str) -> str:
        c = v.strip()
        if not c:
            raise ValueError("Field must not be blank.")
        return c

    _slug = field_validator("slug")(_validate_slug)
    _country = field_validator("country_code")(_validate_iso2)
    _tz = field_validator("timezone")(_validate_timezone)
    _currency = field_validator("default_currency")(_validate_iso3)
    _email = field_validator("contact_email")(_validate_optional_email)
    _phone = field_validator("contact_phone")(_validate_phone)


class OnboardingBrandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    public_display_name: str | None = Field(default=None, max_length=160)
    slug: str = Field(min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=2000)
    website_url: str | None = Field(default=None, max_length=255)
    primary_color: str | None = Field(default=None, max_length=7)
    accent_color: str | None = Field(default=None, max_length=7)
    social_links: dict[str, str] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        c = v.strip()
        if not c:
            raise ValueError("Brand name must not be blank.")
        return c

    @field_validator("primary_color", "accent_color")
    @classmethod
    def check_hex_color(cls, v: str | None) -> str | None:
        cleaned = _strip_optional(v)
        if cleaned is None:
            return None
        if not _HEX_COLOR_RE.match(cleaned):
            raise ValueError("Color must be a 6-digit hex string (e.g., #1B1A17).")
        return cleaned.upper()

    @field_validator("social_links")
    @classmethod
    def check_social_urls(cls, v: dict[str, str]) -> dict[str, str]:
        out: dict[str, str] = {}
        for k, url in v.items():
            key = k.strip().lower()
            validated = _validate_optional_url(url)
            if key and validated:
                out[key] = validated
        return out

    _slug = field_validator("slug")(_validate_slug)
    _pub = field_validator("public_display_name", "description")(_strip_optional)
    _web = field_validator("website_url")(_validate_optional_url)


class OnboardingBranchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    branch_code: str = Field(min_length=2, max_length=64)
    address_line_1: str = Field(min_length=1, max_length=255)
    address_line_2: str | None = Field(default=None, max_length=255)
    locality: str | None = Field(default=None, max_length=120)
    city: str = Field(min_length=1, max_length=120)
    state_region: str = Field(min_length=1, max_length=120)
    postal_code: str = Field(min_length=1, max_length=24)
    country_code: str = Field(min_length=2, max_length=2)
    latitude: float | None = Field(default=None, ge=-90.0, le=90.0)
    longitude: float | None = Field(default=None, ge=-180.0, le=180.0)
    timezone: str = Field(min_length=1, max_length=64)
    currency_code: str = Field(min_length=3, max_length=3)
    tax_registration_number: str | None = Field(default=None, max_length=64)
    business_registration_number: str | None = Field(default=None, max_length=64)
    contact_email: str | None = Field(default=None, max_length=254)
    contact_phone: str | None = Field(default=None, max_length=32)

    @field_validator("name", "address_line_1", "city", "state_region", "postal_code")
    @classmethod
    def strip_req(cls, v: str) -> str:
        c = v.strip()
        if not c:
            raise ValueError("Field must not be blank.")
        return c

    @model_validator(mode="after")
    def coords_paired(self) -> OnboardingBranchRequest:
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Both latitude and longitude must be provided together.")
        return self

    _code = field_validator("branch_code")(_validate_slug)
    _country = field_validator("country_code")(_validate_iso2)
    _tz = field_validator("timezone")(_validate_timezone)
    _currency = field_validator("currency_code")(_validate_iso3)
    _email = field_validator("contact_email")(_validate_optional_email)
    _phone = field_validator("contact_phone")(_validate_phone)
    _opt = field_validator(
        "address_line_2",
        "locality",
        "tax_registration_number",
        "business_registration_number",
    )(_strip_optional)


# ---- Venue Configuration ----


class VenueProfilePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    restaurant_category: str = Field(min_length=1, max_length=80)
    cuisine_categories: list[str] = Field(default_factory=list, max_length=20)
    description: str | None = Field(default=None, max_length=2000)
    public_contact_email: str | None = Field(default=None, max_length=254)
    public_contact_phone: str | None = Field(default=None, max_length=32)
    website_url: str | None = Field(default=None, max_length=255)
    branding_preferences: dict[str, Any] = Field(default_factory=dict)
    locale: str = Field(default="en-IN", min_length=2, max_length=16)
    date_format: str = Field(default="DD MMM YYYY", min_length=4, max_length=24)
    time_format: Literal["12h", "24h"] = "24h"
    unit_system: Literal["metric", "imperial"] = "metric"
    default_settings: dict[str, Any] = Field(default_factory=dict)

    _email = field_validator("public_contact_email")(_validate_optional_email)
    _phone = field_validator("public_contact_phone")(_validate_phone)
    _web = field_validator("website_url")(_validate_optional_url)
    _desc = field_validator("description")(_strip_optional)


class OperatingHoursInterval(BaseModel):
    model_config = ConfigDict(extra="forbid")

    day_of_week: int = Field(ge=0, le=6)
    is_closed: bool = False
    open_time: time | None = None
    close_time: time | None = None
    spans_overnight: bool = False

    @model_validator(mode="after")
    def validate_times(self) -> OperatingHoursInterval:
        if self.is_closed:
            if self.open_time is not None or self.close_time is not None:
                raise ValueError("Closed days must not specify open_time or close_time.")
            self.spans_overnight = False
            return self
        if self.open_time is None or self.close_time is None:
            raise ValueError("Open intervals require both open_time and close_time.")
        if self.open_time == self.close_time:
            raise ValueError("open_time and close_time cannot be identical.")
        if self.close_time < self.open_time:
            if not self.spans_overnight:
                raise ValueError(
                    "close_time before open_time requires spans_overnight=true."
                )
        elif self.spans_overnight:
            raise ValueError("spans_overnight=true is only valid when close_time < open_time.")
        return self


class OperatingHoursPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    intervals: list[OperatingHoursInterval] = Field(min_length=1, max_length=35)


class ServiceModeItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service_mode: ServiceModeKey
    enabled: bool = False
    availability_status: ServiceAvailability = "unconfigured"
    config: dict[str, Any] = Field(default_factory=dict)


class ServiceModesPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    modes: list[ServiceModeItem] = Field(min_length=1, max_length=5)


class PolicyItemPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    policy_type: PolicyType
    settings: dict[str, Any] = Field(default_factory=dict)


class PoliciesPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    policies: list[PolicyItemPayload] = Field(min_length=1, max_length=5)


class OnboardingVenuePayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    profile: VenueProfilePayload
    operating_hours: OperatingHoursPayload
    service_modes: ServiceModesPayload
    policies: PoliciesPayload


# ---- Responses ----


class StorageAssetResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    brand_id: uuid.UUID | None
    purpose: str
    storage_backend: str
    original_filename: str
    content_type: str
    byte_size: int
    visibility: str
    created_at: datetime


class VenueProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    branch_id: uuid.UUID
    restaurant_category: str
    cuisine_categories: list[str]
    description: str | None
    public_contact_email: str | None
    public_contact_phone: str | None
    website_url: str | None
    branding_preferences: dict[str, Any]
    locale: str
    date_format: str
    time_format: str
    unit_system: str
    default_settings: dict[str, Any]
    updated_at: datetime


class OperatingHoursResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    day_of_week: int
    is_closed: bool
    open_time: time | None
    close_time: time | None
    spans_overnight: bool
    interval_order: int


class ServiceModeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    service_mode: str
    enabled: bool
    availability_status: str
    config: dict[str, Any]


class VenuePolicyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    policy_type: str
    version: int
    is_active: bool
    settings: dict[str, Any]
    updated_at: datetime


class VenueConfigResponse(BaseModel):
    branch_id: uuid.UUID
    organization_id: uuid.UUID
    profile: VenueProfileResponse | None
    operating_hours: list[OperatingHoursResponse]
    service_modes: list[ServiceModeResponse]
    policies: list[VenuePolicyResponse]


class OnboardingStatusResponse(BaseModel):
    session_id: uuid.UUID
    vertical: str
    current_step: OnboardingStep
    organization_id: uuid.UUID | None
    brand_id: uuid.UUID | None
    branch_id: uuid.UUID | None
    storage_configured: bool
    completed_at: datetime | None
    organization: dict[str, Any] | None = None
    brand: dict[str, Any] | None = None
    branch: dict[str, Any] | None = None
    venue: VenueConfigResponse | None = None
