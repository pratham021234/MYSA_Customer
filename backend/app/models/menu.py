"""Normalized WHITE menu and catalog ORM models.

Key design invariants:
- Exact NUMERIC(12, 2) pricing (never floating point).
- Explicit non-ambiguous pricing on `menu_items`:
    has_variants = false  => base_price IS NOT NULL AND base_price >= 0
    has_variants = true   => base_price IS NULL (pricing comes from active variants)
- Structured dietary labels and allergen codes plus explicit `allergen_status`
  (`unknown` | `declared` | `none_declared`) so missing data never implies allergen-free.
- Composite same-organization foreign keys prevent cross-tenant assignments.
- Immutable published snapshots live in `menu_versions` (append-only for `mysa_app`);
  draft edits never silently mutate a live published menu version.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

MENU_TYPES = (
    "all_day",
    "breakfast",
    "lunch",
    "dinner",
    "drinks",
    "desserts",
    "seasonal",
    "custom",
)
MENU_STATUSES = ("draft", "published", "archived")
CATEGORY_STATUSES = ("active", "archived")
ITEM_STATUSES = ("active", "inactive", "archived")
AVAILABILITY_STATUSES = ("available", "temporarily_unavailable", "scheduled")
ALLERGEN_STATUSES = ("unknown", "declared", "none_declared")
MODIFIER_SELECTION_TYPES = ("single", "multiple")

DIETARY_LABEL_ALLOWLIST: tuple[str, ...] = (
    "vegetarian",
    "vegan",
    "jain",
    "contains_egg",
    "gluten_free",
    "dairy_free",
    "nut_free",
    "halal",
    "kosher",
)

ALLERGEN_CODE_ALLOWLIST: tuple[str, ...] = (
    "milk",
    "eggs",
    "fish",
    "shellfish",
    "tree_nuts",
    "peanuts",
    "wheat",
    "gluten",
    "soy",
    "sesame",
    "mustard",
    "celery",
    "sulfites",
)


class Menu(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Organization-owned menu catalog assignable to one or more same-org branches."""

    __tablename__ = "menus"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", name="uq_menus_id_org"),
        CheckConstraint(f"menu_type IN {MENU_TYPES!r}", name="type_valid"),
        CheckConstraint(f"status IN {MENU_STATUSES!r}", name="status_valid"),
        CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        CheckConstraint("version >= 1", name="version_pos"),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="archived_consistent",
        ),
        Index("ix_menus_org_status", "organization_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    menu_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="all_day", server_default=text("'all_day'")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="draft", server_default=text("'draft'")
    )
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    locale: Mapped[str] = mapped_column(
        String(16), nullable=False, default="en-IN", server_default=text("'en-IN'")
    )
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    current_published_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "menu_versions.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_menus_current_published_version",
        ),
        nullable=True,
    )
    current_published_version_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MenuBranchAssignment(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Assigns an organization menu to a branch within the exact same organization."""

    __tablename__ = "menu_branch_assignments"
    __table_args__ = (
        UniqueConstraint("menu_id", "branch_id", name="uq_menu_branch_pair"),
        ForeignKeyConstraint(
            ["menu_id", "organization_id"],
            ["menus.id", "menus.organization_id"],
            name="fk_menu_branch_menu_org",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_menu_branch_branch_org",
            ondelete="CASCADE",
        ),
        CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        Index("ix_menu_branch_org_branch", "organization_id", "branch_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    menu_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )


class MenuCategory(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Category belonging to a menu (supports optional single-org parent nesting)."""

    __tablename__ = "menu_categories"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", name="uq_menu_categories_id_org"),
        UniqueConstraint("id", "menu_id", name="uq_menu_categories_id_menu"),
        ForeignKeyConstraint(
            ["menu_id", "organization_id"],
            ["menus.id", "menus.organization_id"],
            name="fk_menu_categories_menu_org",
            ondelete="CASCADE",
        ),
        CheckConstraint(f"status IN {CATEGORY_STATUSES!r}", name="status_valid"),
        CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="archived_consistent",
        ),
        Index("ix_menu_categories_menu_order", "menu_id", "display_order"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    menu_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    parent_category_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("menu_categories.id", ondelete="SET NULL"),
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    is_visible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="active", server_default=text("'active'")
    )
    image_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("storage_assets.id", ondelete="SET NULL"),
        nullable=True,
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MenuItem(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Catalog dish/beverage item with unambiguous Decimal pricing and structured metadata."""

    __tablename__ = "menu_items"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", name="uq_menu_items_id_org"),
        ForeignKeyConstraint(
            ["menu_id", "organization_id"],
            ["menus.id", "menus.organization_id"],
            name="fk_menu_items_menu_org",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["category_id", "menu_id"],
            ["menu_categories.id", "menu_categories.menu_id"],
            name="fk_menu_items_cat_menu",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"status IN {ITEM_STATUSES!r}", name="status_valid"),
        CheckConstraint(
            f"availability_status IN {AVAILABILITY_STATUSES!r}", name="availability_valid"
        ),
        CheckConstraint(f"allergen_status IN {ALLERGEN_STATUSES!r}", name="allergen_status_valid"),
        CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        CheckConstraint(
            "(has_variants = false AND base_price IS NOT NULL AND base_price >= 0) "
            "OR (has_variants = true AND base_price IS NULL)",
            name="pricing_unambiguous",
        ),
        CheckConstraint("prep_time_minutes IS NULL OR prep_time_minutes >= 0", name="prep_nonneg"),
        CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        CheckConstraint("version >= 1", name="version_pos"),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="archived_consistent",
        ),
        Index(
            "uq_menu_items_org_sku",
            "organization_id",
            "sku",
            unique=True,
            postgresql_where=text("sku IS NOT NULL"),
        ),
        Index("ix_menu_items_menu_cat_order", "menu_id", "category_id", "display_order"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    menu_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    category_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    short_description: Mapped[str | None] = mapped_column(String(280), nullable=True)
    full_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    sku: Mapped[str | None] = mapped_column(String(64), nullable=True)
    image_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("storage_assets.id", ondelete="SET NULL"),
        nullable=True,
    )
    has_variants: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    base_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    tax_reference_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    prep_time_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_visible: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="active", server_default=text("'active'")
    )
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    availability_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="available",
        server_default=text("'available'"),
    )
    availability_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    available_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    available_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    allergen_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="unknown", server_default=text("'unknown'")
    )
    dietary_labels: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    allergen_codes: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class MenuItemVariant(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Priced size/portion variant for a menu item."""

    __tablename__ = "menu_item_variants"
    __table_args__ = (
        ForeignKeyConstraint(
            ["item_id", "organization_id"],
            ["menu_items.id", "menu_items.organization_id"],
            name="fk_menu_variants_item_org",
            ondelete="CASCADE",
        ),
        CheckConstraint("price >= 0", name="price_nonneg"),
        CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        Index("ix_menu_item_variants_item", "item_id", "display_order"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    sku: Mapped[str | None] = mapped_column(String(64), nullable=True)
    price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )


class ModifierGroup(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Reusable organization-level modifier group (e.g., Spice level, Extra toppings)."""

    __tablename__ = "modifier_groups"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", name="uq_modifier_groups_id_org"),
        CheckConstraint(f"selection_type IN {MODIFIER_SELECTION_TYPES!r}", name="sel_type_valid"),
        CheckConstraint("min_selections >= 0", name="min_sel_nonneg"),
        CheckConstraint("max_selections >= 1", name="max_sel_pos"),
        CheckConstraint("max_selections >= min_selections", name="min_max_valid"),
        CheckConstraint(
            "is_required = false OR min_selections >= 1",
            name="required_needs_min",
        ),
        CheckConstraint(
            "selection_type = 'multiple' OR max_selections = 1",
            name="single_max_one",
        ),
        CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        Index("ix_modifier_groups_org", "organization_id", "display_order"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    selection_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="single", server_default=text("'single'")
    )
    is_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    min_selections: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    max_selections: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )


class ModifierOption(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Selectable option inside a ModifierGroup with exact Decimal price adjustment."""

    __tablename__ = "modifier_options"
    __table_args__ = (
        ForeignKeyConstraint(
            ["modifier_group_id", "organization_id"],
            ["modifier_groups.id", "modifier_groups.organization_id"],
            name="fk_modifier_options_group_org",
            ondelete="CASCADE",
        ),
        CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        Index("ix_modifier_options_group", "modifier_group_id", "display_order"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    modifier_group_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    price_adjustment: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    is_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )


class MenuItemModifierGroup(Base, UUIDPrimaryKeyMixin):
    """Associates a reusable ModifierGroup with a MenuItem within the same organization."""

    __tablename__ = "menu_item_modifier_groups"
    __table_args__ = (
        UniqueConstraint("item_id", "modifier_group_id", name="uq_item_mod_group"),
        ForeignKeyConstraint(
            ["item_id", "organization_id"],
            ["menu_items.id", "menu_items.organization_id"],
            name="fk_item_mod_item_org",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["modifier_group_id", "organization_id"],
            ["modifier_groups.id", "modifier_groups.organization_id"],
            name="fk_item_mod_group_org",
            ondelete="CASCADE",
        ),
        CheckConstraint("display_order >= 0", name="display_order_nonneg"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    modifier_group_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class MenuItemBranchOverride(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Branch-specific availability, visibility, or price override without duplicating menus."""

    __tablename__ = "menu_item_branch_overrides"
    __table_args__ = (
        UniqueConstraint("item_id", "branch_id", name="uq_item_branch_override"),
        ForeignKeyConstraint(
            ["item_id", "organization_id"],
            ["menu_items.id", "menu_items.organization_id"],
            name="fk_item_override_item_org",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_item_override_branch_org",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            f"availability_status IN {AVAILABILITY_STATUSES!r}", name="availability_valid"
        ),
        CheckConstraint(
            "price_override IS NULL OR price_override >= 0",
            name="price_override_nonneg",
        ),
        Index("ix_item_override_org_branch", "organization_id", "branch_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    availability_status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="available",
        server_default=text("'available'"),
    )
    availability_reason: Mapped[str | None] = mapped_column(String(200), nullable=True)
    available_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    available_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    price_override: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    is_visible_override: Mapped[bool | None] = mapped_column(Boolean, nullable=True)


class MenuVersion(Base, UUIDPrimaryKeyMixin):
    """Immutable append-only published menu snapshot referenced by future QR/orders."""

    __tablename__ = "menu_versions"
    __table_args__ = (
        UniqueConstraint("menu_id", "version_number", name="uq_menu_version_number"),
        ForeignKeyConstraint(
            ["menu_id", "organization_id"],
            ["menus.id", "menus.organization_id"],
            name="fk_menu_versions_menu_org",
            ondelete="CASCADE",
        ),
        CheckConstraint("version_number >= 1", name="version_pos"),
        Index("ix_menu_versions_menu_pub", "menu_id", "published_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    menu_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    notes: Mapped[str | None] = mapped_column(String(500), nullable=True)
    published_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    published_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
