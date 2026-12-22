"""WHITE dining table, QR identity, and anonymous guest browsing session models.

Security & tenancy invariants:
- `dining_tables` belongs to exactly one `(organization_id, branch_id)` via composite FK.
  Tables use `status` (`active` | `inactive` | `archived`) so historical QR/session
  references are never destroyed.
- `qr_identities` stores ONLY `token_hash` (SHA-256 hex digest of a 256-bit CSPRNG token)
  and a non-secret `token_prefix` for operator identification. Raw tokens are returned
  once at creation/rotation and never stored in plaintext.
- `guest_sessions` represents an independent anonymous browser visit (NOT a user account
  and NOT a shared dining/order session). Only `session_token_hash` is persisted.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

TABLE_STATUSES = ("active", "inactive", "archived")
QR_TARGET_TYPES = ("branch", "table")
QR_STATUSES = ("active", "inactive", "revoked")
GUEST_SESSION_STATUSES = ("active", "expired", "revoked")

_TABLE_CODE_PATTERN = r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$"


class DiningTable(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Minimum WHITE physical table inventory needed for QR entry and future seating."""

    __tablename__ = "dining_tables"
    __table_args__ = (
        UniqueConstraint("branch_id", "table_code", name="uq_dining_tables_branch_code"),
        UniqueConstraint("id", "organization_id", "branch_id", name="uq_dining_tables_id_org_br"),
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_dining_tables_branch_org",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"table_code ~ '{_TABLE_CODE_PATTERN}'", name="code_format"),
        CheckConstraint(f"status IN {TABLE_STATUSES!r}", name="status_valid"),
        CheckConstraint(
            "capacity IS NULL OR (capacity >= 1 AND capacity <= 100)", name="cap_range"
        ),
        CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        CheckConstraint("char_length(btrim(label)) > 0", name="label_nonempty"),
        CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="archived_consistent",
        ),
        Index("ix_dining_tables_org_branch_status", "organization_id", "branch_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    table_code: Mapped[str] = mapped_column(String(32), nullable=False)
    label: Mapped[str] = mapped_column(String(80), nullable=False)
    area_section: Mapped[str | None] = mapped_column(String(80), nullable=True)
    capacity: Mapped[int | None] = mapped_column(Integer, nullable=True)
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="active", server_default=text("'active'")
    )
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class QrIdentity(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Cryptographically opaque QR entry credential targeting a branch or specific table."""

    __tablename__ = "qr_identities"
    __table_args__ = (
        UniqueConstraint("token_hash", name="uq_qr_identities_token_hash"),
        UniqueConstraint("id", "organization_id", "branch_id", name="uq_qr_identities_id_org_br"),
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_qr_identities_branch_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["table_id", "organization_id", "branch_id"],
            [
                "dining_tables.id",
                "dining_tables.organization_id",
                "dining_tables.branch_id",
            ],
            name="fk_qr_identities_table_org_branch",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"target_type IN {QR_TARGET_TYPES!r}", name="target_type_valid"),
        CheckConstraint(f"status IN {QR_STATUSES!r}", name="status_valid"),
        CheckConstraint(
            "(target_type = 'branch' AND table_id IS NULL) "
            "OR (target_type = 'table' AND table_id IS NOT NULL)",
            name="target_consistent",
        ),
        CheckConstraint(
            "(status = 'revoked') = (revoked_at IS NOT NULL)",
            name="revoked_consistent",
        ),
        CheckConstraint("char_length(token_hash) = 64", name="token_hash_sha256"),
        CheckConstraint("scan_count >= 0", name="scan_count_nonneg"),
        Index("ix_qr_identities_org_branch_status", "organization_id", "branch_id", "status"),
        Index("ix_qr_identities_table", "table_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    table_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    target_type: Mapped[str] = mapped_column(String(16), nullable=False)
    label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    token_prefix: Mapped[str] = mapped_column(String(12), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="active", server_default=text("'active'")
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rotated_from_qr_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("qr_identities.id", ondelete="SET NULL"),
        nullable=True,
    )
    last_scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scan_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    revoked_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class GuestSession(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Independent anonymous customer browser session created on valid QR resolution.

    Does NOT store personal guest data and does NOT grant access to other browsers
    scanning the same table QR.
    """

    __tablename__ = "guest_sessions"
    __table_args__ = (
        UniqueConstraint("session_token_hash", name="uq_guest_sessions_token_hash"),
        UniqueConstraint("public_reference", name="uq_guest_sessions_public_ref"),
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_guest_sessions_branch_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["qr_identity_id", "organization_id", "branch_id"],
            [
                "qr_identities.id",
                "qr_identities.organization_id",
                "qr_identities.branch_id",
            ],
            name="fk_guest_sessions_qr_org_branch",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["table_id", "organization_id", "branch_id"],
            [
                "dining_tables.id",
                "dining_tables.organization_id",
                "dining_tables.branch_id",
            ],
            name="fk_guest_sessions_table_org_branch",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"status IN {GUEST_SESSION_STATUSES!r}", name="status_valid"),
        CheckConstraint("char_length(session_token_hash) = 64", name="token_hash_sha256"),
        CheckConstraint(
            "(status = 'revoked') = (revoked_at IS NOT NULL)",
            name="revoked_consistent",
        ),
        Index("ix_guest_sessions_org_branch_status", "organization_id", "branch_id", "status"),
        Index("ix_guest_sessions_qr", "qr_identity_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    table_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    qr_identity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    public_reference: Mapped[str] = mapped_column(String(48), nullable=False)
    session_token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="active", server_default=text("'active'")
    )
    resolved_menu_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("menus.id", ondelete="SET NULL"), nullable=True
    )
    resolved_menu_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("menu_versions.id", ondelete="SET NULL"), nullable=True
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
