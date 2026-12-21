"""Create WHITE menu and catalog tables, immutable menu_versions, RLS, and permissions.

Revision ID: 0005_white_menu_catalog
Revises: 0004_white_onboarding_venue
Create Date: 2026-12-22
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import get_settings

revision: str = "0005_white_menu_catalog"
down_revision: str | None = "0004_white_onboarding_venue"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAMESPACE = uuid.UUID("7f9d3b8a-4e2c-41a6-9c1d-2b5e8f0a3c4d")

_MENU_PERMISSIONS: tuple[tuple[str, str, str], ...] = (
    ("menu.read", "Read menus, categories, items, variants, and modifiers", "branch"),
    ("menu.create", "Create new menu collections", "organization"),
    ("menu.update", "Update menu metadata and draft structure", "organization"),
    ("menu.archive", "Archive menus", "organization"),
    ("menu.publish", "Publish validated immutable menu versions", "organization"),
    ("menu.assign_branch", "Assign menus to branches within an organization", "organization"),
    ("menu.category.manage", "Create, update, reorder, and archive categories", "organization"),
    ("menu.item.manage", "Create, update, archive items and availability", "organization"),
    ("menu.modifier.manage", "Manage modifier groups and options", "organization"),
    ("menu.pricing.manage", "Manage item, variant, and modifier pricing", "organization"),
)

_ALL_MENU_PERMS = tuple(code for code, _, _ in _MENU_PERMISSIONS)

_ROLE_GRANTS: dict[str, tuple[str, ...]] = {
    "platform_admin": _ALL_MENU_PERMS,
    "org_owner": _ALL_MENU_PERMS,
    "org_admin": _ALL_MENU_PERMS,
    "brand_manager": (
        "menu.read",
        "menu.create",
        "menu.update",
        "menu.archive",
        "menu.assign_branch",
        "menu.category.manage",
        "menu.item.manage",
        "menu.modifier.manage",
    ),
    "branch_manager": ("menu.read",),
    "staff": ("menu.read",),
}


def _det_uuid(label: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, label)


def upgrade() -> None:
    op.create_table(
        "menus",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "menu_type",
            sa.String(length=32),
            server_default=sa.text("'all_day'"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'draft'"),
            nullable=False,
        ),
        sa.Column(
            "display_order",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "locale",
            sa.String(length=16),
            server_default=sa.text("'en-IN'"),
            nullable=False,
        ),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column(
            "version",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column("current_published_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("current_published_version_number", sa.Integer(), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_menus"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_menus_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_menus_created_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_menus_updated_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("id", "organization_id", name="uq_menus_id_org"),
        sa.CheckConstraint(
            "menu_type IN ('all_day', 'breakfast', 'lunch', 'dinner', "
            "'drinks', 'desserts', 'seasonal', 'custom')",
            name="type_valid",
        ),
        sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name="status_valid"),
        sa.CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        sa.CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        sa.CheckConstraint("version >= 1", name="version_pos"),
        sa.CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        sa.CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="archived_consistent",
        ),
    )
    op.create_index("ix_menus_org_status", "menus", ["organization_id", "status"])

    op.create_table(
        "menu_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("menu_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("notes", sa.String(length=500), nullable=True),
        sa.Column("published_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "published_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_menu_versions"),
        sa.ForeignKeyConstraint(
            ["menu_id", "organization_id"],
            ["menus.id", "menus.organization_id"],
            name="fk_menu_versions_menu_org",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["published_by_user_id"],
            ["users.id"],
            name="fk_menu_versions_published_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("menu_id", "version_number", name="uq_menu_version_number"),
        sa.CheckConstraint("version_number >= 1", name="version_pos"),
    )
    op.create_index("ix_menu_versions_menu_pub", "menu_versions", ["menu_id", "published_at"])

    op.create_foreign_key(
        "fk_menus_current_published_version",
        "menus",
        "menu_versions",
        ["current_published_version_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_table(
        "menu_branch_assignments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("menu_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "display_order",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_menu_branch_assignments"),
        sa.ForeignKeyConstraint(
            ["menu_id", "organization_id"],
            ["menus.id", "menus.organization_id"],
            name="fk_menu_branch_menu_org",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_menu_branch_branch_org",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("menu_id", "branch_id", name="uq_menu_branch_pair"),
        sa.CheckConstraint("display_order >= 0", name="display_order_nonneg"),
    )
    op.create_index(
        "ix_menu_branch_org_branch", "menu_branch_assignments", ["organization_id", "branch_id"]
    )

    op.create_table(
        "menu_categories",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("menu_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("parent_category_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "display_order",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "is_visible",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column("image_asset_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_menu_categories"),
        sa.ForeignKeyConstraint(
            ["menu_id", "organization_id"],
            ["menus.id", "menus.organization_id"],
            name="fk_menu_categories_menu_org",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["parent_category_id"],
            ["menu_categories.id"],
            name="fk_menu_categories_parent_category_id_menu_categories",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["image_asset_id"],
            ["storage_assets.id"],
            name="fk_menu_categories_image_asset_id_storage_assets",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("id", "organization_id", name="uq_menu_categories_id_org"),
        sa.UniqueConstraint("id", "menu_id", name="uq_menu_categories_id_menu"),
        sa.CheckConstraint("status IN ('active', 'archived')", name="status_valid"),
        sa.CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        sa.CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        sa.CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="archived_consistent",
        ),
    )
    op.create_index(
        "ix_menu_categories_menu_order", "menu_categories", ["menu_id", "display_order"]
    )

    op.create_table(
        "menu_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("menu_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("category_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("short_description", sa.String(length=280), nullable=True),
        sa.Column("full_description", sa.Text(), nullable=True),
        sa.Column("sku", sa.String(length=64), nullable=True),
        sa.Column("image_asset_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "has_variants",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("base_price", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("tax_reference_code", sa.String(length=64), nullable=True),
        sa.Column("prep_time_minutes", sa.Integer(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "is_visible",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column(
            "display_order",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "availability_status",
            sa.String(length=32),
            server_default=sa.text("'available'"),
            nullable=False,
        ),
        sa.Column("availability_reason", sa.String(length=200), nullable=True),
        sa.Column("available_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("available_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "allergen_status",
            sa.String(length=24),
            server_default=sa.text("'unknown'"),
            nullable=False,
        ),
        sa.Column(
            "dietary_labels",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "allergen_codes",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "version",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_menu_items"),
        sa.ForeignKeyConstraint(
            ["menu_id", "organization_id"],
            ["menus.id", "menus.organization_id"],
            name="fk_menu_items_menu_org",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["category_id", "menu_id"],
            ["menu_categories.id", "menu_categories.menu_id"],
            name="fk_menu_items_cat_menu",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["image_asset_id"],
            ["storage_assets.id"],
            name="fk_menu_items_image_asset_id_storage_assets",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_menu_items_created_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_menu_items_updated_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("id", "organization_id", name="uq_menu_items_id_org"),
        sa.CheckConstraint("status IN ('active', 'inactive', 'archived')", name="status_valid"),
        sa.CheckConstraint(
            "availability_status IN ('available', 'temporarily_unavailable', 'scheduled')",
            name="availability_valid",
        ),
        sa.CheckConstraint(
            "allergen_status IN ('unknown', 'declared', 'none_declared')",
            name="allergen_status_valid",
        ),
        sa.CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        sa.CheckConstraint(
            "(has_variants = false AND base_price IS NOT NULL AND base_price >= 0) "
            "OR (has_variants = true AND base_price IS NULL)",
            name="pricing_unambiguous",
        ),
        sa.CheckConstraint(
            "prep_time_minutes IS NULL OR prep_time_minutes >= 0", name="prep_nonneg"
        ),
        sa.CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        sa.CheckConstraint("version >= 1", name="version_pos"),
        sa.CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        sa.CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="archived_consistent",
        ),
    )
    op.create_index(
        "uq_menu_items_org_sku",
        "menu_items",
        ["organization_id", "sku"],
        unique=True,
        postgresql_where=sa.text("sku IS NOT NULL"),
    )
    op.create_index(
        "ix_menu_items_menu_cat_order",
        "menu_items",
        ["menu_id", "category_id", "display_order"],
    )

    op.create_table(
        "menu_item_variants",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("sku", sa.String(length=64), nullable=True),
        sa.Column("price", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "is_default",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "display_order",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_menu_item_variants"),
        sa.ForeignKeyConstraint(
            ["item_id", "organization_id"],
            ["menu_items.id", "menu_items.organization_id"],
            name="fk_menu_variants_item_org",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("price >= 0", name="price_nonneg"),
        sa.CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        sa.CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
    )
    op.create_index(
        "ix_menu_item_variants_item", "menu_item_variants", ["item_id", "display_order"]
    )

    op.create_table(
        "modifier_groups",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "selection_type",
            sa.String(length=16),
            server_default=sa.text("'single'"),
            nullable=False,
        ),
        sa.Column(
            "is_required",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "min_selections",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "max_selections",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "display_order",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_modifier_groups"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_modifier_groups_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("id", "organization_id", name="uq_modifier_groups_id_org"),
        sa.CheckConstraint("selection_type IN ('single', 'multiple')", name="sel_type_valid"),
        sa.CheckConstraint("min_selections >= 0", name="min_sel_nonneg"),
        sa.CheckConstraint("max_selections >= 1", name="max_sel_pos"),
        sa.CheckConstraint("max_selections >= min_selections", name="min_max_valid"),
        sa.CheckConstraint(
            "is_required = false OR min_selections >= 1",
            name="required_needs_min",
        ),
        sa.CheckConstraint(
            "selection_type = 'multiple' OR max_selections = 1",
            name="single_max_one",
        ),
        sa.CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        sa.CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
    )
    op.create_index(
        "ix_modifier_groups_org", "modifier_groups", ["organization_id", "display_order"]
    )

    op.create_table(
        "modifier_options",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("modifier_group_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "price_adjustment",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "is_default",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "display_order",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_modifier_options"),
        sa.ForeignKeyConstraint(
            ["modifier_group_id", "organization_id"],
            ["modifier_groups.id", "modifier_groups.organization_id"],
            name="fk_modifier_options_group_org",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        sa.CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
    )
    op.create_index(
        "ix_modifier_options_group", "modifier_options", ["modifier_group_id", "display_order"]
    )

    op.create_table(
        "menu_item_modifier_groups",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("modifier_group_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "display_order",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_menu_item_modifier_groups"),
        sa.ForeignKeyConstraint(
            ["item_id", "organization_id"],
            ["menu_items.id", "menu_items.organization_id"],
            name="fk_item_mod_item_org",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["modifier_group_id", "organization_id"],
            ["modifier_groups.id", "modifier_groups.organization_id"],
            name="fk_item_mod_group_org",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("item_id", "modifier_group_id", name="uq_item_mod_group"),
        sa.CheckConstraint("display_order >= 0", name="display_order_nonneg"),
    )

    op.create_table(
        "menu_item_branch_overrides",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "availability_status",
            sa.String(length=32),
            server_default=sa.text("'available'"),
            nullable=False,
        ),
        sa.Column("availability_reason", sa.String(length=200), nullable=True),
        sa.Column("available_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column("available_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("price_override", sa.Numeric(precision=12, scale=2), nullable=True),
        sa.Column("is_visible_override", sa.Boolean(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_menu_item_branch_overrides"),
        sa.ForeignKeyConstraint(
            ["item_id", "organization_id"],
            ["menu_items.id", "menu_items.organization_id"],
            name="fk_item_override_item_org",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_item_override_branch_org",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("item_id", "branch_id", name="uq_item_branch_override"),
        sa.CheckConstraint(
            "availability_status IN ('available', 'temporarily_unavailable', 'scheduled')",
            name="availability_valid",
        ),
        sa.CheckConstraint(
            "price_override IS NULL OR price_override >= 0",
            name="price_override_nonneg",
        ),
    )
    op.create_index(
        "ix_item_override_org_branch",
        "menu_item_branch_overrides",
        ["organization_id", "branch_id"],
    )

    # Seed granular menu permissions.
    permissions_tbl = sa.table(
        "permissions",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("code", sa.String),
        sa.column("description", sa.String),
        sa.column("scope_level", sa.String),
    )
    role_perms_tbl = sa.table(
        "role_permissions",
        sa.column("role_id", postgresql.UUID(as_uuid=True)),
        sa.column("permission_id", postgresql.UUID(as_uuid=True)),
    )
    perm_ids: dict[str, uuid.UUID] = {}
    perm_rows = []
    for code, desc, scope in _MENU_PERMISSIONS:
        pid = _det_uuid(f"perm:{code}")
        perm_ids[code] = pid
        perm_rows.append({"id": pid, "code": code, "description": desc, "scope_level": scope})
    op.bulk_insert(permissions_tbl, perm_rows)

    rp_rows = []
    for role_key, codes in _ROLE_GRANTS.items():
        rid = _det_uuid(f"role:{role_key}")
        for code in codes:
            rp_rows.append({"role_id": rid, "permission_id": perm_ids[code]})
    op.bulk_insert(role_perms_tbl, rp_rows)

    # Enable & FORCE RLS on all 10 new tables.
    all_tables = (
        "menus",
        "menu_versions",
        "menu_branch_assignments",
        "menu_categories",
        "menu_items",
        "menu_item_variants",
        "modifier_groups",
        "modifier_options",
        "menu_item_modifier_groups",
        "menu_item_branch_overrides",
    )
    for tbl in all_tables:
        op.execute(f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE public.{tbl} FORCE ROW LEVEL SECURITY;")
        if tbl == "menu_versions":
            op.execute(
                """
                CREATE POLICY menu_versions_select_policy ON public.menu_versions
                    FOR SELECT
                    USING (
                        public.mysa_current_scope() = 'platform'
                        OR (
                            public.mysa_current_scope() IN ('organization', 'branch')
                            AND organization_id = public.mysa_current_org_id()
                        )
                    );
                CREATE POLICY menu_versions_insert_policy ON public.menu_versions
                    FOR INSERT
                    WITH CHECK (
                        public.mysa_current_scope() = 'platform'
                        OR (
                            public.mysa_current_scope() = 'organization'
                            AND organization_id = public.mysa_current_org_id()
                        )
                    );
                """
            )
        else:
            op.execute(
                f"""
                CREATE POLICY {tbl}_select_policy ON public.{tbl}
                    FOR SELECT
                    USING (
                        public.mysa_current_scope() = 'platform'
                        OR (
                            public.mysa_current_scope() IN ('organization', 'branch')
                            AND organization_id = public.mysa_current_org_id()
                        )
                    );
                CREATE POLICY {tbl}_modify_policy ON public.{tbl}
                    FOR ALL
                    USING (
                        public.mysa_current_scope() = 'platform'
                        OR (
                            public.mysa_current_scope() = 'organization'
                            AND organization_id = public.mysa_current_org_id()
                        )
                    )
                    WITH CHECK (
                        public.mysa_current_scope() = 'platform'
                        OR (
                            public.mysa_current_scope() = 'organization'
                            AND organization_id = public.mysa_current_org_id()
                        )
                    );
                """
            )

    app_role = get_settings().APP_DB_ROLE
    mutable_tables = [t for t in all_tables if t != "menu_versions"]
    grant_stmts = "\n".join(
        f"EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON public.{t} TO %I', "
        "'__APP_ROLE__');"
        for t in mutable_tables
    )
    grant_sql = (
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '__APP_ROLE__') THEN
                __GRANT_STMTS__
                EXECUTE format(
                    'GRANT SELECT, INSERT ON public.menu_versions TO %I', '__APP_ROLE__'
                );
                EXECUTE format(
                    'REVOKE UPDATE, DELETE, TRUNCATE ON public.menu_versions FROM %I',
                    '__APP_ROLE__'
                );
            END IF;
        END
        $$
        """
        .replace("__GRANT_STMTS__", grant_stmts)
        .replace("__APP_ROLE__", app_role)
    )
    op.execute(grant_sql)


def downgrade() -> None:
    perm_ids = [_det_uuid(f"perm:{code}") for code, _, _ in _MENU_PERMISSIONS]
    bind = op.get_bind()
    bind.execute(
        sa.text("DELETE FROM public.role_permissions WHERE permission_id = ANY(:ids)"),
        {"ids": perm_ids},
    )
    bind.execute(
        sa.text("DELETE FROM public.permissions WHERE id = ANY(:ids)"),
        {"ids": perm_ids},
    )

    op.drop_table("menu_item_branch_overrides")
    op.drop_table("menu_item_modifier_groups")
    op.drop_table("modifier_options")
    op.drop_table("modifier_groups")
    op.drop_table("menu_item_variants")
    op.drop_table("menu_items")
    op.drop_table("menu_categories")
    op.drop_table("menu_branch_assignments")
    op.drop_constraint("fk_menus_current_published_version", "menus", type_="foreignkey")
    op.drop_table("menu_versions")
    op.drop_table("menus")
