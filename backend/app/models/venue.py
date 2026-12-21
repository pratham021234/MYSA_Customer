"""WHITE onboarding, storage assets, and normalized restaurant venue configuration models."""

from __future__ import annotations

import uuid
from datetime import datetime, time
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    Time,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

ONBOARDING_STEPS = (
    "not_started",
    "organization_created",
    "brand_configured",
    "branch_created",
    "venue_configured",
    "completed",
)

SERVICE_MODES = (
    "dine_in",
    "takeaway",
    "pickup",
    "counter_ordering",
    "table_service",
)

SERVICE_AVAILABILITY = ("unconfigured", "configured", "paused")

POLICY_TYPES = (
    "cancellation",
    "service_request",
    "guest_access",
    "table_sharing",
    "tax_reference",
)


class StorageAsset(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Tenant-scoped metadata for uploaded files (logos, imagery, future menu assets)."""

    __tablename__ = "storage_assets"
    __table_args__ = (
        CheckConstraint("byte_size > 0", name="byte_size_pos"),
        CheckConstraint(
            "visibility IN ('private', 'public')",
            name="visibility_valid",
        ),
        Index("ix_storage_assets_org_purpose", "organization_id", "purpose"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=False,
    )
    brand_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    purpose: Mapped[str] = mapped_column(String(48), nullable=False)
    storage_backend: Mapped[str] = mapped_column(String(24), nullable=False)
    object_key: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    original_filename: Mapped[str] = mapped_column(String(160), nullable=False)
    content_type: Mapped[str] = mapped_column(String(64), nullable=False)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    sha256_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    visibility: Mapped[str] = mapped_column(
        String(16), nullable=False, default="private", server_default=text("'private'")
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )


class OnboardingSession(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Server-authoritative WHITE onboarding state machine persisted in PostgreSQL."""

    __tablename__ = "onboarding_sessions"
    __table_args__ = (
        CheckConstraint(f"current_step IN {ONBOARDING_STEPS!r}", name="step_valid"),
        UniqueConstraint("user_id", "idempotency_key", name="uq_onboarding_user_idemp"),
        Index("ix_onboarding_user_step", "user_id", "current_step"),
        Index("ix_onboarding_org", "organization_id"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("organizations.id", ondelete="RESTRICT"),
        nullable=True,
    )
    brand_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    vertical: Mapped[str] = mapped_column(
        String(16), nullable=False, default="WHITE", server_default=text("'WHITE'")
    )
    current_step: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="not_started",
        server_default=text("'not_started'"),
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class VenueProfile(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Restaurant-specific identity and operating preferences separated from core Branch."""

    __tablename__ = "venue_profiles"
    __table_args__ = (
        UniqueConstraint("branch_id", name="uq_venue_profiles_branch"),
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_venue_profiles_branch_org",
            ondelete="CASCADE",
        ),
        CheckConstraint("unit_system IN ('metric', 'imperial')", name="unit_system_valid"),
        CheckConstraint("time_format IN ('12h', '24h')", name="time_format_valid"),
        Index("ix_venue_profiles_org", "organization_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    restaurant_category: Mapped[str] = mapped_column(String(80), nullable=False)
    cuisine_categories: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    public_contact_email: Mapped[str | None] = mapped_column(String(254), nullable=True)
    public_contact_phone: Mapped[str | None] = mapped_column(String(32), nullable=True)
    website_url: Mapped[str | None] = mapped_column(String(255), nullable=True)
    branding_preferences: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    locale: Mapped[str] = mapped_column(
        String(16), nullable=False, default="en-IN", server_default=text("'en-IN'")
    )
    date_format: Mapped[str] = mapped_column(
        String(24), nullable=False, default="DD MMM YYYY", server_default=text("'DD MMM YYYY'")
    )
    time_format: Mapped[str] = mapped_column(
        String(8), nullable=False, default="24h", server_default=text("'24h'")
    )
    unit_system: Mapped[str] = mapped_column(
        String(16), nullable=False, default="metric", server_default=text("'metric'")
    )
    default_settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )


class VenueOperatingHours(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Normalized weekly operating hours supporting multiple intervals and overnight shifts."""

    __tablename__ = "venue_operating_hours"
    __table_args__ = (
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_venue_hours_branch_org",
            ondelete="CASCADE",
        ),
        CheckConstraint("day_of_week >= 0 AND day_of_week <= 6", name="day_range"),
        CheckConstraint("interval_order >= 0", name="interval_order_nonneg"),
        CheckConstraint(
            "(is_closed = true AND open_time IS NULL AND close_time IS NULL) "
            "OR (is_closed = false AND open_time IS NOT NULL AND close_time IS NOT NULL)",
            name="closed_times_consistent",
        ),
        Index("ix_venue_hours_branch_day", "branch_id", "day_of_week"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    # 0 = Monday .. 6 = Sunday (ISO weekday - 1)
    day_of_week: Mapped[int] = mapped_column(Integer, nullable=False)
    is_closed: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    open_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    close_time: Mapped[time | None] = mapped_column(Time, nullable=True)
    spans_overnight: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    interval_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )


class VenueServiceMode(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Venue-level configuration for hospitality service modes (no order processing yet)."""

    __tablename__ = "venue_service_modes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_venue_services_branch_org",
            ondelete="CASCADE",
        ),
        UniqueConstraint("branch_id", "service_mode", name="uq_venue_services_branch_mode"),
        CheckConstraint(f"service_mode IN {SERVICE_MODES!r}", name="service_mode_valid"),
        CheckConstraint(
            f"availability_status IN {SERVICE_AVAILABILITY!r}",
            name="availability_valid",
        ),
        Index("ix_venue_services_org_branch", "organization_id", "branch_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    service_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    availability_status: Mapped[str] = mapped_column(
        String(24),
        nullable=False,
        default="unconfigured",
        server_default=text("'unconfigured'"),
    )
    config: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )


class VenuePolicy(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Versioned, auditable venue policy configurations (no hardcoded statutory tax rates)."""

    __tablename__ = "venue_policies"
    __table_args__ = (
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_venue_policies_branch_org",
            ondelete="CASCADE",
        ),
        UniqueConstraint("branch_id", "policy_type", "version", name="uq_venue_policy_version"),
        CheckConstraint(f"policy_type IN {POLICY_TYPES!r}", name="policy_type_valid"),
        CheckConstraint("version >= 1", name="version_pos"),
        Index("ix_venue_policies_active", "branch_id", "policy_type", "is_active"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    policy_type: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    settings: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
