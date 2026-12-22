"""WHITE kitchen stations, routing rules, dispatched tickets, and append-only events.

Invariants:
- Composite `(organization_id, branch_id)` foreign keys prevent cross-tenant/cross-branch links.
- Dispatched ticket items snapshot station/item/variant/modifier/allergen details so later
  routing or menu edits never rewrite kitchen history.
- Quantity conservation CHECK on `kitchen_ticket_items`:
    quantity_queued + quantity_preparing + quantity_ready + quantity_completed
    = quantity_dispatched
- `kitchen_ticket_events` is append-only (`SELECT, INSERT` ONLY for `mysa_app`).
"""

from __future__ import annotations

import uuid
from datetime import datetime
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
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin

STATION_TYPES = ("main", "pizza", "beverage", "dessert", "grill", "bar", "cold", "custom")
TICKET_STATUSES = ("queued", "preparing", "partially_ready", "ready", "recalled", "completed")
TICKET_ITEM_STATUSES = ("queued", "preparing", "partially_ready", "ready", "recalled", "completed")


class KitchenStation(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Branch-level kitchen station (e.g. Main Kitchen, Pizza Station, Beverage Station)."""

    __tablename__ = "kitchen_stations"
    __table_args__ = (
        UniqueConstraint("branch_id", "code", name="uq_kitchen_stations_branch_code"),
        UniqueConstraint("id", "organization_id", "branch_id", name="uq_kitchen_st_id_org_br"),
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_kitchen_stations_branch_org",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"station_type IN {STATION_TYPES!r}", name="type_valid"),
        CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        CheckConstraint("char_length(btrim(code)) > 0", name="code_nonempty"),
        Index(
            "uq_kitchen_stations_branch_default",
            "branch_id",
            unique=True,
            postgresql_where=text("is_default_fallback = true AND is_active = true"),
        ),
        Index("ix_kitchen_stations_org_br_active", "organization_id", "branch_id", "is_active"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    station_type: Mapped[str] = mapped_column(
        String(24), nullable=False, default="main", server_default=text("'main'")
    )
    is_default_fallback: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )


class KitchenStationAssignment(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Deterministic routing rule mapping a menu category OR menu item to a branch station."""

    __tablename__ = "kitchen_station_assignments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["station_id", "organization_id", "branch_id"],
            [
                "kitchen_stations.id",
                "kitchen_stations.organization_id",
                "kitchen_stations.branch_id",
            ],
            name="fk_kitchen_assign_station_org_br",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["menu_category_id", "organization_id"],
            ["menu_categories.id", "menu_categories.organization_id"],
            name="fk_kitchen_assign_cat_org",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["menu_item_id", "organization_id"],
            ["menu_items.id", "menu_items.organization_id"],
            name="fk_kitchen_assign_item_org",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "(menu_category_id IS NOT NULL AND menu_item_id IS NULL) "
            "OR (menu_category_id IS NULL AND menu_item_id IS NOT NULL)",
            name="target_exclusive",
        ),
        Index(
            "uq_kitchen_assign_br_cat",
            "branch_id",
            "menu_category_id",
            unique=True,
            postgresql_where=text("menu_category_id IS NOT NULL"),
        ),
        Index(
            "uq_kitchen_assign_br_item",
            "branch_id",
            "menu_item_id",
            unique=True,
            postgresql_where=text("menu_item_id IS NOT NULL"),
        ),
        Index("ix_kitchen_assign_station", "station_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    station_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    menu_category_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    menu_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)


class KitchenTicket(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Dispatched kitchen ticket routed to a single station for one explicit dispatch action."""

    __tablename__ = "kitchen_tickets"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", "branch_id", name="uq_kitchen_tkt_id_org_br"),
        UniqueConstraint(
            "order_id", "station_id", "idempotency_key", name="uq_kitchen_tkt_order_st_idemp"
        ),
        ForeignKeyConstraint(
            ["order_id", "organization_id", "branch_id"],
            ["orders.id", "orders.organization_id", "orders.branch_id"],
            name="fk_kitchen_tkt_order_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["station_id", "organization_id", "branch_id"],
            [
                "kitchen_stations.id",
                "kitchen_stations.organization_id",
                "kitchen_stations.branch_id",
            ],
            name="fk_kitchen_tkt_station_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"status IN {TICKET_STATUSES!r}", name="status_valid"),
        Index(
            "ix_kitchen_tkt_br_st_status",
            "organization_id",
            "branch_id",
            "station_id",
            "status",
        ),
        Index("ix_kitchen_tkt_order", "order_id"),
        Index("ix_kitchen_tkt_dispatched_at", "dispatched_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    station_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ticket_number: Mapped[str] = mapped_column(String(48), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    order_number_snapshot: Mapped[str] = mapped_column(String(32), nullable=False)
    table_label_snapshot: Mapped[str | None] = mapped_column(String(80), nullable=True)
    station_code_snapshot: Mapped[str] = mapped_column(String(40), nullable=False)
    station_name_snapshot: Mapped[str] = mapped_column(String(120), nullable=False)
    customer_note_snapshot: Mapped[str | None] = mapped_column(String(500), nullable=True)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="queued", server_default=text("'queued'")
    )
    dispatched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    dispatched_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class KitchenTicketItem(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Per-item dispatched quantity snapshot tracked through KDS preparation states."""

    __tablename__ = "kitchen_ticket_items"
    __table_args__ = (
        ForeignKeyConstraint(
            ["ticket_id", "organization_id", "branch_id"],
            [
                "kitchen_tickets.id",
                "kitchen_tickets.organization_id",
                "kitchen_tickets.branch_id",
            ],
            name="fk_kitchen_ti_ticket_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["order_item_id"],
            ["order_items.id"],
            name="fk_kitchen_ti_order_item",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"status IN {TICKET_ITEM_STATUSES!r}", name="status_valid"),
        CheckConstraint("quantity_dispatched >= 1", name="qty_disp_pos"),
        CheckConstraint("quantity_queued >= 0", name="qty_queued_nonneg"),
        CheckConstraint("quantity_preparing >= 0", name="qty_prep_nonneg"),
        CheckConstraint("quantity_ready >= 0", name="qty_ready_nonneg"),
        CheckConstraint("quantity_completed >= 0", name="qty_comp_nonneg"),
        CheckConstraint("post_dispatch_cancelled_qty >= 0", name="qty_pdc_nonneg"),
        CheckConstraint(
            "quantity_queued + quantity_preparing + quantity_ready + quantity_completed "
            "= quantity_dispatched",
            name="qty_conserved",
        ),
        CheckConstraint(
            "post_dispatch_cancelled_qty <= quantity_dispatched",
            name="qty_pdc_le_disp",
        ),
        Index("ix_kitchen_ti_ticket", "ticket_id"),
        Index("ix_kitchen_ti_order_item", "order_item_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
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
    item_note_snapshot: Mapped[str | None] = mapped_column(String(300), nullable=True)
    quantity_dispatched: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_queued: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_preparing: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    quantity_ready: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    quantity_completed: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    post_dispatch_cancelled_qty: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="queued", server_default=text("'queued'")
    )
    delay_reported: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    delay_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    operational_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class KitchenTicketEvent(Base, UUIDPrimaryKeyMixin):
    """Append-only immutable audit log for every kitchen ticket/item operational transition."""

    __tablename__ = "kitchen_ticket_events"
    __table_args__ = (
        ForeignKeyConstraint(
            ["ticket_id", "organization_id", "branch_id"],
            [
                "kitchen_tickets.id",
                "kitchen_tickets.organization_id",
                "kitchen_tickets.branch_id",
            ],
            name="fk_kitchen_te_ticket_org_br",
            ondelete="RESTRICT",
        ),
        Index("ix_kitchen_te_ticket_created", "ticket_id", "created_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ticket_item_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("kitchen_ticket_items.id", ondelete="RESTRICT"),
        nullable=True,
    )
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    previous_state: Mapped[str | None] = mapped_column(String(24), nullable=True)
    new_state: Mapped[str | None] = mapped_column(String(24), nullable=True)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    reason: Mapped[str | None] = mapped_column(String(400), nullable=True)
    event_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
