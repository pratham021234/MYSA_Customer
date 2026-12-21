"""Pydantic v2 request and response schemas for Organization, Brand, and Branch."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any, Literal
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, Field, field_validator

OrganizationStatus = Literal["active", "suspended", "archived"]
BrandStatus = Literal["active", "inactive", "archived"]
BranchStatus = Literal["onboarding", "active", "temporarily_closed", "closed", "archived"]

_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_ISO2_RE = re.compile(r"^[A-Z]{2}$")
_ISO3_RE = re.compile(r"^[A-Z]{3}$")
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_VALID_TIMEZONES = frozenset(available_timezones())


def _validate_slug(value: str) -> str:
    cleaned = value.strip().lower()
    if not _SLUG_RE.match(cleaned):
        raise ValueError("Must be lowercase kebab-case (letters, digits, single hyphens).")
    return cleaned


def _validate_iso2(value: str) -> str:
    cleaned = value.strip().upper()
    if not _ISO2_RE.match(cleaned):
        raise ValueError("Must be a 2-letter uppercase ISO 3166-1 alpha-2 country code.")
    return cleaned


def _validate_iso3(value: str) -> str:
    cleaned = value.strip().upper()
    if not _ISO3_RE.match(cleaned):
        raise ValueError("Must be a 3-letter uppercase ISO 4217 currency code.")
    return cleaned


def _validate_timezone(value: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("Timezone must not be empty.")
    if _VALID_TIMEZONES and cleaned not in _VALID_TIMEZONES:
        raise ValueError(f"'{cleaned}' is not a valid IANA timezone identifier.")
    return cleaned


def _validate_optional_email(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip().lower()
    if not cleaned:
        return None
    if not _EMAIL_RE.match(cleaned):
        raise ValueError("Must be a valid email address.")
    return cleaned


def _strip_optional(value: str | None) -> str | None:
    if value is None:
        return None
    cleaned = value.strip()
    return cleaned or None


class OrganizationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    legal_name: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=160)
    slug: str = Field(min_length=2, max_length=80)
    country_code: str = Field(min_length=2, max_length=2)
    timezone: str = Field(min_length=1, max_length=64)
    contact_email: str | None = Field(default=None, max_length=254)
    contact_phone: str | None = Field(default=None, max_length=32)

    @field_validator("legal_name", "display_name")
    @classmethod
    def strip_required(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned

    _slug_val = field_validator("slug")(_validate_slug)
    _country_val = field_validator("country_code")(_validate_iso2)
    _tz_val = field_validator("timezone")(_validate_timezone)
    _email_val = field_validator("contact_email")(_validate_optional_email)
    _phone_val = field_validator("contact_phone")(_strip_optional)


class OrganizationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    legal_name: str | None = Field(default=None, min_length=1, max_length=200)
    display_name: str | None = Field(default=None, min_length=1, max_length=160)
    status: OrganizationStatus | None = None
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    contact_email: str | None = Field(default=None, max_length=254)
    contact_phone: str | None = Field(default=None, max_length=32)

    @field_validator("legal_name", "display_name")
    @classmethod
    def strip_optional_nonblank(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned

    @field_validator("country_code")
    @classmethod
    def validate_opt_country(cls, v: str | None) -> str | None:
        return None if v is None else _validate_iso2(v)

    @field_validator("timezone")
    @classmethod
    def validate_opt_tz(cls, v: str | None) -> str | None:
        return None if v is None else _validate_timezone(v)

    _email_val = field_validator("contact_email")(_validate_optional_email)
    _phone_val = field_validator("contact_phone")(_strip_optional)


class OrganizationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    legal_name: str
    display_name: str
    slug: str
    status: OrganizationStatus
    country_code: str
    timezone: str
    contact_email: str | None
    contact_phone: str | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class BrandCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    slug: str = Field(min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=2000)
    branding_settings: dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Name must not be blank.")
        return cleaned

    _slug_val = field_validator("slug")(_validate_slug)
    _desc_val = field_validator("description")(_strip_optional)


class BrandUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    status: BrandStatus | None = None
    branding_settings: dict[str, Any] | None = None

    @field_validator("name")
    @classmethod
    def strip_opt_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Name must not be blank.")
        return cleaned

    _desc_val = field_validator("description")(_strip_optional)


class BrandResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    slug: str
    description: str | None
    status: BrandStatus
    branding_settings: dict[str, Any]
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class BranchCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    branch_code: str = Field(min_length=2, max_length=64)
    address_line_1: str = Field(min_length=1, max_length=255)
    address_line_2: str | None = Field(default=None, max_length=255)
    city: str = Field(min_length=1, max_length=120)
    state_region: str = Field(min_length=1, max_length=120)
    postal_code: str = Field(min_length=1, max_length=24)
    country_code: str = Field(min_length=2, max_length=2)
    timezone: str = Field(min_length=1, max_length=64)
    currency_code: str = Field(min_length=3, max_length=3)
    tax_registration_number: str | None = Field(default=None, max_length=64)
    business_registration_number: str | None = Field(default=None, max_length=64)
    contact_email: str | None = Field(default=None, max_length=254)
    contact_phone: str | None = Field(default=None, max_length=32)

    @field_validator("name", "address_line_1", "city", "state_region", "postal_code")
    @classmethod
    def strip_required(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned

    _code_val = field_validator("branch_code")(_validate_slug)
    _country_val = field_validator("country_code")(_validate_iso2)
    _tz_val = field_validator("timezone")(_validate_timezone)
    _currency_val = field_validator("currency_code")(_validate_iso3)
    _email_val = field_validator("contact_email")(_validate_optional_email)
    _opt_val = field_validator(
        "address_line_2",
        "tax_registration_number",
        "business_registration_number",
        "contact_phone",
    )(_strip_optional)


class BranchUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=160)
    address_line_1: str | None = Field(default=None, min_length=1, max_length=255)
    address_line_2: str | None = Field(default=None, max_length=255)
    city: str | None = Field(default=None, min_length=1, max_length=120)
    state_region: str | None = Field(default=None, min_length=1, max_length=120)
    postal_code: str | None = Field(default=None, min_length=1, max_length=24)
    country_code: str | None = Field(default=None, min_length=2, max_length=2)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    tax_registration_number: str | None = Field(default=None, max_length=64)
    business_registration_number: str | None = Field(default=None, max_length=64)
    contact_email: str | None = Field(default=None, max_length=254)
    contact_phone: str | None = Field(default=None, max_length=32)
    status: BranchStatus | None = None

    @field_validator("name", "address_line_1", "city", "state_region", "postal_code")
    @classmethod
    def strip_opt_required(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned

    @field_validator("country_code")
    @classmethod
    def validate_opt_country(cls, v: str | None) -> str | None:
        return None if v is None else _validate_iso2(v)

    @field_validator("timezone")
    @classmethod
    def validate_opt_tz(cls, v: str | None) -> str | None:
        return None if v is None else _validate_timezone(v)

    @field_validator("currency_code")
    @classmethod
    def validate_opt_currency(cls, v: str | None) -> str | None:
        return None if v is None else _validate_iso3(v)

    _email_val = field_validator("contact_email")(_validate_optional_email)
    _opt_val = field_validator(
        "address_line_2",
        "tax_registration_number",
        "business_registration_number",
        "contact_phone",
    )(_strip_optional)


class BranchResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    brand_id: uuid.UUID
    name: str
    branch_code: str
    address_line_1: str
    address_line_2: str | None
    city: str
    state_region: str
    postal_code: str
    country_code: str
    timezone: str
    currency_code: str
    tax_registration_number: str | None
    business_registration_number: str | None
    contact_email: str | None
    contact_phone: str | None
    status: BranchStatus
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
