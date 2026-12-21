"""Strict Pydantic v2 schemas for the WHITE Menu & Catalog domain.

Invariants enforced at the schema boundary (mirrored by PostgreSQL CHECK constraints):
- Exact Decimal(12, 2) pricing — never float.
- Explicit pricing exclusivity:
    has_variants = False => base_price is required and >= 0
    has_variants = True  => base_price must be null
- Structured dietary labels & allergen codes validated against allowlists.
- `allergen_status` distinguishes `unknown`, `declared`, and `none_declared`.
- Modifier selection rules are logically consistent (single => max=1, required => min>=1).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.menu import (
    ALLERGEN_CODE_ALLOWLIST,
    ALLERGEN_STATUSES,
    AVAILABILITY_STATUSES,
    CATEGORY_STATUSES,
    DIETARY_LABEL_ALLOWLIST,
    ITEM_STATUSES,
    MENU_STATUSES,
    MENU_TYPES,
    MODIFIER_SELECTION_TYPES,
)

MenuType = Literal[
    "all_day",
    "breakfast",
    "lunch",
    "dinner",
    "drinks",
    "desserts",
    "seasonal",
    "custom",
]
MenuStatus = Literal["draft", "published", "archived"]
CategoryStatus = Literal["active", "archived"]
ItemStatus = Literal["active", "inactive", "archived"]
AvailabilityStatus = Literal["available", "temporarily_unavailable", "scheduled"]
AllergenStatus = Literal["unknown", "declared", "none_declared"]
ModifierSelectionType = Literal["single", "multiple"]

_DIETARY_SET = frozenset(DIETARY_LABEL_ALLOWLIST)
_ALLERGEN_SET = frozenset(ALLERGEN_CODE_ALLOWLIST)


def _validate_money(value: Decimal | None, *, allow_negative: bool = False) -> Decimal | None:
    if value is None:
        return None
    if value.is_nan() or value.is_infinite():
        raise ValueError("Amount must be a finite decimal value.")
    if not allow_negative and value < Decimal("0"):
        raise ValueError("Amount must be zero or positive.")
    # Enforce at most 2 decimal places and 12 total digits.
    quantized = value.quantize(Decimal("0.01"))
    if quantized != value:
        raise ValueError("Amount may have at most 2 decimal places.")
    if abs(quantized) >= Decimal("10000000000"):
        raise ValueError("Amount exceeds maximum supported value.")
    return quantized


def _validate_dietary_labels(labels: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in labels:
        item = raw.strip().lower()
        if item not in _DIETARY_SET:
            allowed = ", ".join(DIETARY_LABEL_ALLOWLIST)
            raise ValueError(f"Unsupported dietary label '{raw}'. Allowed: {allowed}.")
        if item not in seen:
            seen.add(item)
            normalized.append(item)
    return normalized


def _validate_allergen_codes(codes: list[str]) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    for raw in codes:
        item = raw.strip().lower()
        if item not in _ALLERGEN_SET:
            allowed = ", ".join(ALLERGEN_CODE_ALLOWLIST)
            raise ValueError(f"Unsupported allergen code '{raw}'. Allowed: {allowed}.")
        if item not in seen:
            seen.add(item)
            normalized.append(item)
    return normalized


def _validate_currency(value: str) -> str:
    cleaned = value.strip().upper()
    if len(cleaned) != 3 or not cleaned.isalpha():
        raise ValueError("Currency code must be a 3-letter ISO 4217 code.")
    return cleaned


def _validate_timezone(value: str) -> str:
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    cleaned = value.strip()
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ValueError(f"Invalid IANA timezone '{value}'.") from exc
    return cleaned


# --- Menus ---


class MenuCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    menu_type: MenuType = "all_day"
    display_order: int = Field(default=0, ge=0)
    locale: str = Field(default="en-IN", min_length=2, max_length=16)
    timezone: str = Field(min_length=1, max_length=64)
    currency_code: str = Field(min_length=3, max_length=3)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Menu name cannot be blank.")
        return s

    @field_validator("timezone")
    @classmethod
    def check_tz(cls, v: str) -> str:
        return _validate_timezone(v)

    @field_validator("currency_code")
    @classmethod
    def check_currency(cls, v: str) -> str:
        return _validate_currency(v)


class MenuUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=2000)
    menu_type: MenuType | None = None
    display_order: int | None = Field(default=None, ge=0)
    locale: str | None = Field(default=None, min_length=2, max_length=16)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        if not s:
            raise ValueError("Menu name cannot be blank.")
        return s

    @field_validator("timezone")
    @classmethod
    def check_tz(cls, v: str | None) -> str | None:
        return _validate_timezone(v) if v is not None else None

    @field_validator("currency_code")
    @classmethod
    def check_currency(cls, v: str | None) -> str | None:
        return _validate_currency(v) if v is not None else None


class MenuArchiveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)


class MenuBranchAssignmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    branch_id: uuid.UUID
    is_active: bool = True
    display_order: int = Field(default=0, ge=0)


class MenuBranchAssignmentsUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    assignments: list[MenuBranchAssignmentInput] = Field(max_length=200)


class MenuBranchAssignmentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    menu_id: uuid.UUID
    branch_id: uuid.UUID
    is_active: bool
    display_order: int
    created_at: datetime
    updated_at: datetime


class MenuResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    description: str | None
    menu_type: str
    status: str
    display_order: int
    locale: str
    timezone: str
    currency_code: str
    version: int
    current_published_version_id: uuid.UUID | None
    current_published_version_number: int | None
    created_by_user_id: uuid.UUID | None
    updated_by_user_id: uuid.UUID | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
    assigned_branch_ids: list[uuid.UUID] = Field(default_factory=list)


class MenuListResponse(BaseModel):
    items: list[MenuResponse]
    total: int
    limit: int
    offset: int


# --- Categories ---


class CategoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1500)
    parent_category_id: uuid.UUID | None = None
    display_order: int = Field(default=0, ge=0)
    is_visible: bool = True

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Category name cannot be blank.")
        return s


class CategoryUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1500)
    parent_category_id: uuid.UUID | None = None
    display_order: int | None = Field(default=None, ge=0)
    is_visible: bool | None = None
    status: CategoryStatus | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        if not s:
            raise ValueError("Category name cannot be blank.")
        return s


class CategoryReorderItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: uuid.UUID
    display_order: int = Field(ge=0)


class CategoryReorderRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[CategoryReorderItem] = Field(min_length=1, max_length=500)


class CategoryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    menu_id: uuid.UUID
    parent_category_id: uuid.UUID | None
    name: str
    description: str | None
    display_order: int
    is_visible: bool
    status: str
    image_asset_id: uuid.UUID | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


# --- Variants ---


class VariantInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=80)
    sku: str | None = Field(default=None, max_length=64)
    price: Decimal = Field(ge=Decimal("0.00"))
    is_default: bool = False
    is_active: bool = True
    display_order: int = Field(default=0, ge=0)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Variant name cannot be blank.")
        return s

    @field_validator("price")
    @classmethod
    def check_price(cls, v: Decimal) -> Decimal:
        res = _validate_money(v, allow_negative=False)
        assert res is not None
        return res


class ItemVariantsReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    variants: list[VariantInput] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def check_defaults(self) -> ItemVariantsReplaceRequest:
        defaults = [v for v in self.variants if v.is_default]
        if len(defaults) > 1:
            raise ValueError("At most one variant can be marked as default.")
        return self


class VariantResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    item_id: uuid.UUID
    name: str
    sku: str | None
    price: Decimal
    is_default: bool
    is_active: bool
    display_order: int
    created_at: datetime
    updated_at: datetime


# --- Modifier groups & options ---


class ModifierOptionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=120)
    price_adjustment: Decimal = Field(default=Decimal("0.00"))
    is_default: bool = False
    is_active: bool = True
    display_order: int = Field(default=0, ge=0)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Option name cannot be blank.")
        return s

    @field_validator("price_adjustment")
    @classmethod
    def check_price_adj(cls, v: Decimal) -> Decimal:
        res = _validate_money(v, allow_negative=True)
        assert res is not None
        return res


class ModifierOptionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    modifier_group_id: uuid.UUID
    name: str
    price_adjustment: Decimal
    is_default: bool
    is_active: bool
    display_order: int
    created_at: datetime
    updated_at: datetime


class ModifierGroupCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1500)
    selection_type: ModifierSelectionType = "single"
    is_required: bool = False
    min_selections: int = Field(default=0, ge=0)
    max_selections: int = Field(default=1, ge=1)
    is_active: bool = True
    display_order: int = Field(default=0, ge=0)
    options: list[ModifierOptionInput] = Field(default_factory=list, max_length=100)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Modifier group name cannot be blank.")
        return s

    @model_validator(mode="after")
    def check_selection_rules(self) -> ModifierGroupCreateRequest:
        if self.max_selections < self.min_selections:
            raise ValueError("max_selections must be greater than or equal to min_selections.")
        if self.is_required and self.min_selections < 1:
            raise ValueError("Required modifier groups must have min_selections >= 1.")
        if self.selection_type == "single" and self.max_selections != 1:
            raise ValueError("Single-select modifier groups must have max_selections = 1.")
        return self


class ModifierGroupUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1500)
    selection_type: ModifierSelectionType | None = None
    is_required: bool | None = None
    min_selections: int | None = Field(default=None, ge=0)
    max_selections: int | None = Field(default=None, ge=1)
    is_active: bool | None = None
    display_order: int | None = Field(default=None, ge=0)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        if not s:
            raise ValueError("Modifier group name cannot be blank.")
        return s


class ModifierOptionsReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    options: list[ModifierOptionInput] = Field(max_length=100)


class ModifierGroupResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    name: str
    description: str | None
    selection_type: str
    is_required: bool
    min_selections: int
    max_selections: int
    is_active: bool
    display_order: int
    created_at: datetime
    updated_at: datetime
    options: list[ModifierOptionResponse] = Field(default_factory=list)


class ItemModifierGroupLinkInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    modifier_group_id: uuid.UUID
    display_order: int = Field(default=0, ge=0)


class ItemModifierGroupsReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    modifier_groups: list[ItemModifierGroupLinkInput] = Field(max_length=50)


# --- Menu items ---


class MenuItemCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    category_id: uuid.UUID
    name: str = Field(min_length=1, max_length=160)
    short_description: str | None = Field(default=None, max_length=280)
    full_description: str | None = Field(default=None, max_length=4000)
    sku: str | None = Field(default=None, max_length=64)
    has_variants: bool = False
    base_price: Decimal | None = None
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    tax_reference_code: str | None = Field(default=None, max_length=64)
    prep_time_minutes: int | None = Field(default=None, ge=0, le=1440)
    notes: str | None = Field(default=None, max_length=2000)
    is_visible: bool = True
    status: Literal["active", "inactive"] = "active"
    display_order: int = Field(default=0, ge=0)
    availability_status: AvailabilityStatus = "available"
    availability_reason: str | None = Field(default=None, max_length=200)
    available_from: datetime | None = None
    available_until: datetime | None = None
    allergen_status: AllergenStatus = "unknown"
    dietary_labels: list[str] = Field(default_factory=list)
    allergen_codes: list[str] = Field(default_factory=list)
    variants: list[VariantInput] = Field(default_factory=list, max_length=50)
    modifier_group_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        s = v.strip()
        if not s:
            raise ValueError("Item name cannot be blank.")
        return s

    @field_validator("sku")
    @classmethod
    def clean_sku(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        return s or None

    @field_validator("base_price")
    @classmethod
    def check_base_price(cls, v: Decimal | None) -> Decimal | None:
        return _validate_money(v, allow_negative=False)

    @field_validator("currency_code")
    @classmethod
    def check_currency(cls, v: str | None) -> str | None:
        return _validate_currency(v) if v is not None else None

    @field_validator("dietary_labels")
    @classmethod
    def check_dietary(cls, v: list[str]) -> list[str]:
        return _validate_dietary_labels(v)

    @field_validator("allergen_codes")
    @classmethod
    def check_allergens(cls, v: list[str]) -> list[str]:
        return _validate_allergen_codes(v)

    @model_validator(mode="after")
    def check_invariants(self) -> MenuItemCreateRequest:
        if self.has_variants:
            if self.base_price is not None:
                raise ValueError("base_price must be null when has_variants is true.")
        elif self.base_price is None:
            raise ValueError("base_price is required when has_variants is false.")
        if self.allergen_status == "declared" and not self.allergen_codes:
            raise ValueError(
                "allergen_codes must contain at least one entry when allergen_status is 'declared'."
            )
        if self.allergen_status in {"unknown", "none_declared"} and self.allergen_codes:
            raise ValueError(
                "allergen_codes must be empty unless allergen_status is 'declared'."
            )
        if (
            self.available_from
            and self.available_until
            and self.available_until <= self.available_from
        ):
            raise ValueError("available_until must be after available_from.")
        if len([v for v in self.variants if v.is_default]) > 1:
            raise ValueError("At most one variant can be marked as default.")
        return self


class MenuItemUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    category_id: uuid.UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=160)
    short_description: str | None = Field(default=None, max_length=280)
    full_description: str | None = Field(default=None, max_length=4000)
    sku: str | None = Field(default=None, max_length=64)
    has_variants: bool | None = None
    base_price: Decimal | None = None
    currency_code: str | None = Field(default=None, min_length=3, max_length=3)
    tax_reference_code: str | None = Field(default=None, max_length=64)
    prep_time_minutes: int | None = Field(default=None, ge=0, le=1440)
    notes: str | None = Field(default=None, max_length=2000)
    is_visible: bool | None = None
    status: Literal["active", "inactive"] | None = None
    display_order: int | None = Field(default=None, ge=0)
    availability_status: AvailabilityStatus | None = None
    availability_reason: str | None = Field(default=None, max_length=200)
    available_from: datetime | None = None
    available_until: datetime | None = None
    allergen_status: AllergenStatus | None = None
    dietary_labels: list[str] | None = None
    allergen_codes: list[str] | None = None

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        if not s:
            raise ValueError("Item name cannot be blank.")
        return s

    @field_validator("sku")
    @classmethod
    def clean_sku(cls, v: str | None) -> str | None:
        if v is None:
            return None
        s = v.strip()
        return s or None

    @field_validator("base_price")
    @classmethod
    def check_base_price(cls, v: Decimal | None) -> Decimal | None:
        return _validate_money(v, allow_negative=False)

    @field_validator("currency_code")
    @classmethod
    def check_currency(cls, v: str | None) -> str | None:
        return _validate_currency(v) if v is not None else None

    @field_validator("dietary_labels")
    @classmethod
    def check_dietary(cls, v: list[str] | None) -> list[str] | None:
        return _validate_dietary_labels(v) if v is not None else None

    @field_validator("allergen_codes")
    @classmethod
    def check_allergens(cls, v: list[str] | None) -> list[str] | None:
        return _validate_allergen_codes(v) if v is not None else None


class MenuItemArchiveRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)


class BranchOverrideUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    availability_status: AvailabilityStatus = "available"
    availability_reason: str | None = Field(default=None, max_length=200)
    available_from: datetime | None = None
    available_until: datetime | None = None
    price_override: Decimal | None = Field(default=None, ge=Decimal("0.00"))
    is_visible_override: bool | None = None

    @field_validator("price_override")
    @classmethod
    def check_override_price(cls, v: Decimal | None) -> Decimal | None:
        return _validate_money(v, allow_negative=False)

    @model_validator(mode="after")
    def check_window(self) -> BranchOverrideUpsertRequest:
        if (
            self.available_from
            and self.available_until
            and self.available_until <= self.available_from
        ):
            raise ValueError("available_until must be after available_from.")
        return self


class BranchOverrideResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    item_id: uuid.UUID
    branch_id: uuid.UUID
    availability_status: str
    availability_reason: str | None
    available_from: datetime | None
    available_until: datetime | None
    price_override: Decimal | None
    is_visible_override: bool | None
    created_at: datetime
    updated_at: datetime


class MenuItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    menu_id: uuid.UUID
    category_id: uuid.UUID
    name: str
    short_description: str | None
    full_description: str | None
    sku: str | None
    image_asset_id: uuid.UUID | None
    has_variants: bool
    base_price: Decimal | None
    currency_code: str
    tax_reference_code: str | None
    prep_time_minutes: int | None
    notes: str | None
    is_visible: bool
    status: str
    display_order: int
    availability_status: str
    availability_reason: str | None
    available_from: datetime | None
    available_until: datetime | None
    allergen_status: str
    dietary_labels: list[str]
    allergen_codes: list[str]
    version: int
    created_by_user_id: uuid.UUID | None
    updated_by_user_id: uuid.UUID | None
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
    variants: list[VariantResponse] = Field(default_factory=list)
    modifier_groups: list[ModifierGroupResponse] = Field(default_factory=list)
    branch_overrides: list[BranchOverrideResponse] = Field(default_factory=list)


class MenuItemListResponse(BaseModel):
    items: list[MenuItemResponse]
    total: int
    limit: int
    offset: int


# --- Draft preview, publish & version history ---


class MenuPublishRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    notes: str | None = Field(default=None, max_length=500)


class MenuValidationIssue(BaseModel):
    code: str
    message: str
    entity_type: str
    entity_id: uuid.UUID | None = None


class MenuPreviewResponse(BaseModel):
    menu: MenuResponse
    is_publishable: bool
    validation_issues: list[MenuValidationIssue]
    snapshot: dict[str, Any]


class MenuVersionSummaryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    menu_id: uuid.UUID
    version_number: int
    notes: str | None
    published_by_user_id: uuid.UUID | None
    published_at: datetime


class MenuVersionDetailResponse(MenuVersionSummaryResponse):
    snapshot: dict[str, Any]


class MenuCatalogMetadataResponse(BaseModel):
    menu_types: list[str] = Field(default_factory=lambda: list(MENU_TYPES))
    menu_statuses: list[str] = Field(default_factory=lambda: list(MENU_STATUSES))
    category_statuses: list[str] = Field(default_factory=lambda: list(CATEGORY_STATUSES))
    item_statuses: list[str] = Field(default_factory=lambda: list(ITEM_STATUSES))
    availability_statuses: list[str] = Field(default_factory=lambda: list(AVAILABILITY_STATUSES))
    allergen_statuses: list[str] = Field(default_factory=lambda: list(ALLERGEN_STATUSES))
    modifier_selection_types: list[str] = Field(
        default_factory=lambda: list(MODIFIER_SELECTION_TYPES)
    )
    dietary_labels: list[str] = Field(default_factory=lambda: list(DIETARY_LABEL_ALLOWLIST))
    allergen_codes: list[str] = Field(default_factory=lambda: list(ALLERGEN_CODE_ALLOWLIST))
