"""Organization, Brand, and Branch ORM models forming MYSA's tenancy hierarchy.

Hierarchy implemented in Step 2:
    MYSA Platform -> Organization -> Brand -> Branch

Cross-organization integrity invariant:
    brands exposes UNIQUE (id, organization_id)
    branches enforces FOREIGN KEY (brand_id, organization_id)
        REFERENCES brands(id, organization_id)
This guarantees at the PostgreSQL engine level that a Branch can never reference
a Brand owned by a different Organization.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

ORGANIZATION_STATUSES = ("active", "suspended", "archived")
BRAND_STATUSES = ("active", "inactive", "archived")
BRANCH_STATUSES = ("onboarding", "active", "temporarily_closed", "closed", "archived")

_SLUG_PATTERN = r"^[a-z0-9]+(?:-[a-z0-9]+)*$"
_ISO2_PATTERN = r"^[A-Z]{2}$"
_ISO3_PATTERN = r"^[A-Z]{3}$"


class Organization(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Top-level customer tenant owning one or more hospitality brands."""

    __tablename__ = "organizations"
    __table_args__ = (
        CheckConstraint(f"slug ~ '{_SLUG_PATTERN}'", name="slug_format"),
        CheckConstraint(
            f"status IN {ORGANIZATION_STATUSES!r}",
            name="status_valid",
        ),
        CheckConstraint(f"country_code ~ '{_ISO2_PATTERN}'", name="country_code_iso2"),
        CheckConstraint("char_length(btrim(legal_name)) > 0", name="legal_name_nonempty"),
        CheckConstraint("char_length(btrim(display_name)) > 0", name="display_name_nonempty"),
        CheckConstraint("char_length(btrim(timezone)) > 0", name="timezone_nonempty"),
        CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="archived_at_consistent",
        ),
        Index("ix_organizations_status", "status"),
    )

    legal_name: Mapped[str] = mapped_column(String(200), nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="active",
        server_default=text("'active'"),
    )
    country_code: Mapped[str] = mapped_column(String(2), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    contact_email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    default_language: Mapped[str] = mapped_column(
        String(16), nullable=False, default="en", server_default=text("'en'")
    )
    default_currency: Mapped[str] = mapped_column(
        String(3), nullable=False, default="INR", server_default=text("'INR'")
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    brands: Mapped[list[Brand]] = relationship(
        back_populates="organization",
        passive_deletes=True,
    )
    branches: Mapped[list[Branch]] = relationship(
        back_populates="organization",
        passive_deletes=True,
        overlaps="brand,branches",
    )


class Brand(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Hospitality brand belonging to exactly one Organization."""

    __tablename__ = "brands"
    __table_args__ = (
        UniqueConstraint("organization_id", "slug", name="uq_brands_org_slug"),
        UniqueConstraint("id", "organization_id", name="uq_brands_id_org"),
        CheckConstraint(f"slug ~ '{_SLUG_PATTERN}'", name="slug_format"),
        CheckConstraint(f"status IN {BRAND_STATUSES!r}", name="status_valid"),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="archived_at_consistent",
        ),
        Index("ix_brands_org_status", "organization_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    public_display_name: Mapped[str | None] = mapped_column(String(160), nullable=True)
    slug: Mapped[str] = mapped_column(String(80), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    website_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    social_links: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    logo_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "storage_assets.id",
            ondelete="SET NULL",
            use_alter=True,
            name="fk_brands_logo_asset_id_storage_assets",
        ),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="active",
        server_default=text("'active'"),
    )
    branding_settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default=text("'{}'::jsonb"),
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    organization: Mapped[Organization] = relationship(back_populates="brands")
    branches: Mapped[list[Branch]] = relationship(
        back_populates="brand",
        passive_deletes=True,
        overlaps="organization,branches",
    )


class Branch(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Operational restaurant location belonging to a Brand within the same Organization."""

    __tablename__ = "branches"
    __table_args__ = (
        UniqueConstraint("organization_id", "branch_code", name="uq_branches_org_code"),
        UniqueConstraint("id", "organization_id", name="uq_branches_id_org"),
        ForeignKeyConstraint(
            ["brand_id", "organization_id"],
            ["brands.id", "brands.organization_id"],
            name="fk_branches_brand_org_brands_id_org",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"branch_code ~ '{_SLUG_PATTERN}'", name="branch_code_format"),
        CheckConstraint(f"status IN {BRANCH_STATUSES!r}", name="status_valid"),
        CheckConstraint(f"country_code ~ '{_ISO2_PATTERN}'", name="country_code_iso2"),
        CheckConstraint(f"currency_code ~ '{_ISO3_PATTERN}'", name="currency_code_iso3"),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        CheckConstraint("char_length(btrim(timezone)) > 0", name="timezone_nonempty"),
        CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="archived_at_consistent",
        ),
        Index("ix_branches_org_brand", "organization_id", "brand_id"),
        Index("ix_branches_org_status", "organization_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    brand_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    branch_code: Mapped[str] = mapped_column(String(64), nullable=False)
    address_line_1: Mapped[str] = mapped_column(String(255), nullable=False)
    address_line_2: Mapped[str | None] = mapped_column(String(255), nullable=True)
    locality: Mapped[str | None] = mapped_column(String(120), nullable=True)
    city: Mapped[str] = mapped_column(String(120), nullable=False)
    state_region: Mapped[str] = mapped_column(String(120), nullable=False)
    postal_code: Mapped[str] = mapped_column(String(24), nullable=False)
    country_code: Mapped[str] = mapped_column(String(2), nullable=False)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    longitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    tax_registration_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    business_registration_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    contact_email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    contact_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="onboarding",
        server_default=text("'onboarding'"),
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    organization: Mapped[Organization] = relationship(
        back_populates="branches",
        overlaps="brand,branches",
    )
    brand: Mapped[Brand] = relationship(
        back_populates="branches",
        overlaps="organization,branches",
    )
