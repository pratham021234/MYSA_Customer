"""WHITE order, order-item snapshot, cancellation, sequence, and append-only event models.

Key invariants:
- Exact NUMERIC(12, 2) monetary columns (never float).
- Immutable historical snapshots on `order_items` so later menu edits or archiving
  never alter past orders.
- Historical orders are preserved with `ON DELETE RESTRICT` on branch/table/session.
- `order_items` CHECK enforces `quantity_cancelled + quantity_dispatched <= quantity_ordered`.
- `order_events` is append-only (`SELECT, INSERT` only for `mysa_app`).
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
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

ORDER_STATUSES = (
    "awaiting_confirmation",
    "confirmed",
    "partially_dispatched",
    "dispatched",
    "preparing",
    "partially_ready",
    "ready",
    "partially_cancelled",
    "cancelled",
    "completed",
)

ORDER_ITEM_STATUSES = (
    "pending_confirmation",
    "confirmed",
    "partially_dispatched",
    "dispatched",
    "preparing",
    "partially_ready",
    "ready",
    "partially_cancelled",
    "cancelled",
    "completed",
)

CANCELLATION_TYPES = (
    "customer_direct_pre_dispatch",
    "customer_post_dispatch_request",
    "staff_direct",
)

CANCELLATION_STATUSES = ("applied", "pending_review", "approved", "rejected")


class OrderSequence(Base):
    """Per-branch monotonic sequence counter for human-readable order numbers."""

    __tablename__ = "order_sequences"
    __table_args__ = (
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_order_sequences_branch_org",
            ondelete="RESTRICT",
        ),
        CheckConstraint("last_value >= 0", name="last_value_nonneg"),
    )

    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    last_value: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class Order(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Customer order bound to an org, branch, optional table, guest session & menu version."""

    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("branch_id", "order_number", name="uq_orders_branch_number"),
        UniqueConstraint("guest_session_id", "idempotency_key", name="uq_orders_session_idemp"),
        UniqueConstraint("order_ref", name="uq_orders_order_ref"),
        UniqueConstraint("id", "organization_id", "branch_id", name="uq_orders_id_org_br"),
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_orders_branch_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["table_id", "organization_id", "branch_id"],
            [
                "dining_tables.id",
                "dining_tables.organization_id",
                "dining_tables.branch_id",
            ],
            name="fk_orders_table_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"status IN {ORDER_STATUSES!r}", name="status_valid"),
        CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        CheckConstraint("subtotal_amount >= 0", name="subtotal_nonneg"),
        CheckConstraint("tax_amount >= 0", name="tax_nonneg"),
        CheckConstraint("total_amount >= 0", name="total_nonneg"),
        CheckConstraint("version >= 1", name="version_pos"),
        Index("ix_orders_org_branch_status", "organization_id", "branch_id", "status"),
        Index("ix_orders_guest_session", "guest_session_id", "created_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    table_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    guest_session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("guest_sessions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    order_number: Mapped[str] = mapped_column(String(32), nullable=False)
    order_ref: Mapped[str] = mapped_column(String(48), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="awaiting_confirmation",
        server_default=text("'awaiting_confirmation'"),
    )
    menu_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("menus.id", ondelete="SET NULL"), nullable=True
    )
    menu_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("menu_versions.id", ondelete="SET NULL"), nullable=True
    )
    menu_version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    subtotal_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    tax_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    tax_configured: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    tax_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    customer_note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    submitted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancellation_deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )


class OrderItem(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Immutable historical snapshot of an ordered line with per-quantity lifecycle tracking."""

    __tablename__ = "order_items"
    __table_args__ = (
        UniqueConstraint("order_id", "item_ref", name="uq_order_items_order_ref"),
        ForeignKeyConstraint(
            ["order_id", "organization_id", "branch_id"],
            ["orders.id", "orders.organization_id", "orders.branch_id"],
            name="fk_order_items_order_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"status IN {ORDER_ITEM_STATUSES!r}", name="status_valid"),
        CheckConstraint("unit_price >= 0", name="unit_price_nonneg"),
        CheckConstraint("line_subtotal >= 0", name="line_subtotal_nonneg"),
        CheckConstraint("quantity_ordered >= 1", name="qty_ordered_pos"),
        CheckConstraint("quantity_cancelled >= 0", name="qty_cancelled_nonneg"),
        CheckConstraint("quantity_dispatched >= 0", name="qty_dispatched_nonneg"),
        CheckConstraint("quantity_prepared >= 0", name="qty_prepared_nonneg"),
        CheckConstraint(
            "quantity_post_dispatch_cancelled >= 0", name="qty_post_disp_cancel_nonneg"
        ),
        CheckConstraint(
            "quantity_post_dispatch_cancelled <= quantity_dispatched",
            name="qty_post_disp_cancel_le_disp",
        ),
        CheckConstraint(
            "quantity_cancelled + quantity_dispatched <= quantity_ordered",
            name="qty_sum_valid",
        ),
        Index("ix_order_items_order", "order_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    item_ref: Mapped[str] = mapped_column(String(32), nullable=False)
    menu_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("menu_items.id", ondelete="SET NULL"), nullable=True
    )
    item_name_snapshot: Mapped[str] = mapped_column(String(160), nullable=False)
    variant_name_snapshot: Mapped[str | None] = mapped_column(String(80), nullable=True)
    modifier_snapshots: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    dietary_labels_snapshot: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    allergen_status_snapshot: Mapped[str] = mapped_column(
        String(24), nullable=False, default="unknown", server_default=text("'unknown'")
    )
    allergen_codes_snapshot: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    branch_override_applied: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    quantity_ordered: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_cancelled: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    quantity_dispatched: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    quantity_post_dispatch_cancelled: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    quantity_prepared: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    line_subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="pending_confirmation",
        server_default=text("'pending_confirmation'"),
    )
    item_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    cancellation_deadline_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class OrderCancellation(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Per-item and partial-quantity cancellation records and post-dispatch review requests."""

    __tablename__ = "order_cancellations"
    __table_args__ = (
        UniqueConstraint("order_id", "idempotency_key", name="uq_order_cancel_order_idemp"),
        ForeignKeyConstraint(
            ["order_id", "organization_id", "branch_id"],
            ["orders.id", "orders.organization_id", "orders.branch_id"],
            name="fk_order_cancellations_order_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"cancellation_type IN {CANCELLATION_TYPES!r}", name="type_valid"),
        CheckConstraint(f"status IN {CANCELLATION_STATUSES!r}", name="status_valid"),
        CheckConstraint("quantity_requested >= 1", name="qty_req_pos"),
        CheckConstraint(
            "quantity_approved >= 0 AND quantity_approved <= quantity_requested",
            name="qty_app_valid",
        ),
        CheckConstraint("financial_adjustment_amount >= 0", name="fin_adj_nonneg"),
        Index("ix_order_cancellations_order_status", "order_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("order_items.id", ondelete="RESTRICT"), nullable=False
    )
    guest_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("guest_sessions.id", ondelete="RESTRICT"), nullable=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    cancellation_type: Mapped[str] = mapped_column(String(40), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    quantity_requested: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_approved: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    reason: Mapped[str | None] = mapped_column(String(400), nullable=True)
    related_dispatch_state: Mapped[str] = mapped_column(String(32), nullable=False)
    financial_adjustment_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    requested_by_actor_type: Mapped[str] = mapped_column(String(24), nullable=False)
    requested_by_actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    reviewed_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    review_note: Mapped[str | None] = mapped_column(String(400), nullable=True)


class OrderEvent(Base, UUIDPrimaryKeyMixin):
    """Immutable append-only lifecycle transition log for orders and order items."""

    __tablename__ = "order_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["order_id", "organization_id", "branch_id"],
            ["orders.id", "orders.organization_id", "orders.branch_id"],
            name="fk_order_events_order_org_br",
            ondelete="RESTRICT",
        ),
        Index("ix_order_events_order_created", "order_id", "created_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("order_items.id", ondelete="RESTRICT"), nullable=True
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    new_state: Mapped[str | None] = mapped_column(String(32), nullable=True)
    actor_type: Mapped[str] = mapped_column(String(24), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(400), nullable=True)
    event_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
