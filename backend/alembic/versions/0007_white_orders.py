"""Create WHITE orders, order_items, order_cancellations, order_events, sequences, RLS & perms.

Revision ID: 0007_white_orders
Revises: 0006_white_qr_tables_sessions
Create Date: 2026-12-22
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import get_settings

revision: str = "0007_white_orders"
down_revision: str | None = "0006_white_qr_tables_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAMESPACE = uuid.UUID("7f9d3b8a-4e2c-41a6-9c1d-2b5e8f0a3c4d")

_ORDER_PERMISSIONS: tuple[tuple[str, str, str], ...] = (
    ("order.read", "Read orders and lifecycle events within authorized branch scope", "branch"),
    ("order.dispatch", "Dispatch confirmed order items to kitchen workflow", "branch"),
    (
        "order.cancellation.review",
        "Approve or reject post-dispatch cancellation requests",
        "branch",
    ),
    ("order.cancel.staff", "Perform direct audited staff cancellations", "branch"),
)

_ALL_ORDER_PERMS = tuple(code for code, _, _ in _ORDER_PERMISSIONS)

_ROLE_GRANTS: dict[str, tuple[str, ...]] = {
    "platform_admin": _ALL_ORDER_PERMS,
    "org_owner": _ALL_ORDER_PERMS,
    "org_admin": _ALL_ORDER_PERMS,
    "brand_manager": _ALL_ORDER_PERMS,
    "branch_manager": ("order.read", "order.dispatch", "order.cancellation.review"),
    "staff": ("order.read",),
}


def _det_uuid(label: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, label)


def upgrade() -> None:
    op.create_table(
        "order_sequences",
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "last_value", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("branch_id", name="pk_order_sequences"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_order_sequences_branch_org",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint("last_value >= 0", name="last_value_nonneg"),
    )

    op.create_table(
        "orders",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("table_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("guest_session_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_number", sa.String(length=32), nullable=False),
        sa.Column("order_ref", sa.String(length=48), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'awaiting_confirmation'"),
            nullable=False,
        ),
        sa.Column("menu_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("menu_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("menu_version_number", sa.Integer(), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("subtotal_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "tax_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "tax_configured", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "tax_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("total_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("customer_note", sa.String(length=500), nullable=True),
        sa.Column(
            "submitted_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancellation_deadline_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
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
        sa.PrimaryKeyConstraint("id", name="pk_orders"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_orders_branch_org",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["table_id", "organization_id", "branch_id"],
            [
                "dining_tables.id",
                "dining_tables.organization_id",
                "dining_tables.branch_id",
            ],
            name="fk_orders_table_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["guest_session_id"],
            ["guest_sessions.id"],
            name="fk_orders_guest_session_id_guest_sessions",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["menu_id"],
            ["menus.id"],
            name="fk_orders_menu_id_menus",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["menu_version_id"],
            ["menu_versions.id"],
            name="fk_orders_menu_version_id_menu_versions",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("branch_id", "order_number", name="uq_orders_branch_number"),
        sa.UniqueConstraint("guest_session_id", "idempotency_key", name="uq_orders_session_idemp"),
        sa.UniqueConstraint("order_ref", name="uq_orders_order_ref"),
        sa.UniqueConstraint("id", "organization_id", "branch_id", name="uq_orders_id_org_br"),
        sa.CheckConstraint(
            "status IN ('awaiting_confirmation', 'confirmed', 'partially_dispatched', "
            "'dispatched', 'partially_cancelled', 'cancelled', 'completed')",
            name="status_valid",
        ),
        sa.CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        sa.CheckConstraint("subtotal_amount >= 0", name="subtotal_nonneg"),
        sa.CheckConstraint("tax_amount >= 0", name="tax_nonneg"),
        sa.CheckConstraint("total_amount >= 0", name="total_nonneg"),
        sa.CheckConstraint("version >= 1", name="version_pos"),
    )
    op.create_index(
        "ix_orders_org_branch_status", "orders", ["organization_id", "branch_id", "status"]
    )
    op.create_index("ix_orders_guest_session", "orders", ["guest_session_id", "created_at"])

    op.create_table(
        "order_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("item_ref", sa.String(length=32), nullable=False),
        sa.Column("menu_item_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("item_name_snapshot", sa.String(length=160), nullable=False),
        sa.Column("variant_name_snapshot", sa.String(length=80), nullable=True),
        sa.Column(
            "modifier_snapshots",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "dietary_labels_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "allergen_status_snapshot",
            sa.String(length=24),
            server_default=sa.text("'unknown'"),
            nullable=False,
        ),
        sa.Column(
            "allergen_codes_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "branch_override_applied",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("unit_price", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("quantity_ordered", sa.Integer(), nullable=False),
        sa.Column(
            "quantity_cancelled", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "quantity_dispatched", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "quantity_prepared", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("line_subtotal", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'pending_confirmation'"),
            nullable=False,
        ),
        sa.Column("item_note", sa.String(length=300), nullable=True),
        sa.Column("cancellation_deadline_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_order_items"),
        sa.ForeignKeyConstraint(
            ["order_id", "organization_id", "branch_id"],
            ["orders.id", "orders.organization_id", "orders.branch_id"],
            name="fk_order_items_order_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["menu_item_id"],
            ["menu_items.id"],
            name="fk_order_items_menu_item_id_menu_items",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("order_id", "item_ref", name="uq_order_items_order_ref"),
        sa.CheckConstraint(
            "status IN ('pending_confirmation', 'confirmed', 'partially_dispatched', "
            "'dispatched', 'partially_cancelled', 'cancelled', 'completed')",
            name="status_valid",
        ),
        sa.CheckConstraint("unit_price >= 0", name="unit_price_nonneg"),
        sa.CheckConstraint("line_subtotal >= 0", name="line_subtotal_nonneg"),
        sa.CheckConstraint("quantity_ordered >= 1", name="qty_ordered_pos"),
        sa.CheckConstraint("quantity_cancelled >= 0", name="qty_cancelled_nonneg"),
        sa.CheckConstraint("quantity_dispatched >= 0", name="qty_dispatched_nonneg"),
        sa.CheckConstraint("quantity_prepared >= 0", name="qty_prepared_nonneg"),
        sa.CheckConstraint(
            "quantity_cancelled + quantity_dispatched <= quantity_ordered",
            name="qty_sum_valid",
        ),
    )
    op.create_index("ix_order_items_order", "order_items", ["order_id"])

    op.create_table(
        "order_cancellations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("guest_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("cancellation_type", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("quantity_requested", sa.Integer(), nullable=False),
        sa.Column(
            "quantity_approved", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("reason", sa.String(length=400), nullable=True),
        sa.Column("related_dispatch_state", sa.String(length=32), nullable=False),
        sa.Column(
            "financial_adjustment_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column("requested_by_actor_type", sa.String(length=24), nullable=False),
        sa.Column("requested_by_actor_id", sa.String(length=128), nullable=True),
        sa.Column(
            "requested_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("reviewed_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.String(length=400), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_order_cancellations"),
        sa.ForeignKeyConstraint(
            ["order_id", "organization_id", "branch_id"],
            ["orders.id", "orders.organization_id", "orders.branch_id"],
            name="fk_order_cancellations_order_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_item_id"],
            ["order_items.id"],
            name="fk_order_cancellations_order_item_id_order_items",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["guest_session_id"],
            ["guest_sessions.id"],
            name="fk_order_cancellations_guest_session_id_guest_sessions",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_user_id"],
            ["users.id"],
            name="fk_order_cancellations_reviewed_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("order_id", "idempotency_key", name="uq_order_cancel_order_idemp"),
        sa.CheckConstraint(
            "cancellation_type IN ('customer_direct_pre_dispatch', "
            "'customer_post_dispatch_request', 'staff_direct')",
            name="type_valid",
        ),
        sa.CheckConstraint(
            "status IN ('applied', 'pending_review', 'approved', 'rejected')",
            name="status_valid",
        ),
        sa.CheckConstraint("quantity_requested >= 1", name="qty_req_pos"),
        sa.CheckConstraint(
            "quantity_approved >= 0 AND quantity_approved <= quantity_requested",
            name="qty_app_valid",
        ),
        sa.CheckConstraint("financial_adjustment_amount >= 0", name="fin_adj_nonneg"),
    )
    op.create_index(
        "ix_order_cancellations_order_status",
        "order_cancellations",
        ["order_id", "status"],
    )

    op.create_table(
        "order_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_item_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("previous_state", sa.String(length=32), nullable=True),
        sa.Column("new_state", sa.String(length=32), nullable=True),
        sa.Column("actor_type", sa.String(length=24), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=True),
        sa.Column("reason", sa.String(length=400), nullable=True),
        sa.Column(
            "event_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_order_events"),
        sa.ForeignKeyConstraint(
            ["order_id", "organization_id", "branch_id"],
            ["orders.id", "orders.organization_id", "orders.branch_id"],
            name="fk_order_events_order_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_item_id"],
            ["order_items.id"],
            name="fk_order_events_order_item_id_order_items",
            ondelete="RESTRICT",
        ),
    )
    op.create_index("ix_order_events_order_created", "order_events", ["order_id", "created_at"])

    # Seed order permissions.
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
    for code, desc, scope in _ORDER_PERMISSIONS:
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

    all_tables = (
        "order_sequences",
        "orders",
        "order_items",
        "order_cancellations",
        "order_events",
    )
    for tbl in all_tables:
        op.execute(f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE public.{tbl} FORCE ROW LEVEL SECURITY;")
        if tbl == "order_events":
            op.execute(
                """
                CREATE POLICY order_events_select_policy ON public.order_events
                    FOR SELECT
                    USING (
                        public.mysa_current_scope() = 'platform'
                        OR (
                            public.mysa_current_scope() = 'organization'
                            AND organization_id = public.mysa_current_org_id()
                        )
                        OR (
                            public.mysa_current_scope() = 'branch'
                            AND organization_id = public.mysa_current_org_id()
                            AND branch_id = public.mysa_current_branch_id()
                        )
                    );
                CREATE POLICY order_events_insert_policy ON public.order_events
                    FOR INSERT
                    WITH CHECK (
                        public.mysa_current_scope() = 'platform'
                        OR (
                            public.mysa_current_scope() = 'organization'
                            AND organization_id = public.mysa_current_org_id()
                        )
                        OR (
                            public.mysa_current_scope() = 'branch'
                            AND organization_id = public.mysa_current_org_id()
                            AND branch_id = public.mysa_current_branch_id()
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
                            public.mysa_current_scope() = 'organization'
                            AND organization_id = public.mysa_current_org_id()
                        )
                        OR (
                            public.mysa_current_scope() = 'branch'
                            AND organization_id = public.mysa_current_org_id()
                            AND branch_id = public.mysa_current_branch_id()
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
                        OR (
                            public.mysa_current_scope() = 'branch'
                            AND organization_id = public.mysa_current_org_id()
                            AND branch_id = public.mysa_current_branch_id()
                        )
                    )
                    WITH CHECK (
                        public.mysa_current_scope() = 'platform'
                        OR (
                            public.mysa_current_scope() = 'organization'
                            AND organization_id = public.mysa_current_org_id()
                        )
                        OR (
                            public.mysa_current_scope() = 'branch'
                            AND organization_id = public.mysa_current_org_id()
                            AND branch_id = public.mysa_current_branch_id()
                        )
                    );
                """
            )

    app_role = get_settings().APP_DB_ROLE
    mutable_tables = [t for t in all_tables if t != "order_events"]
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
                    'GRANT SELECT, INSERT ON public.order_events TO %I', '__APP_ROLE__'
                );
                EXECUTE format(
                    'REVOKE UPDATE, DELETE, TRUNCATE ON public.order_events FROM %I',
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
    perm_ids = [_det_uuid(f"perm:{code}") for code, _, _ in _ORDER_PERMISSIONS]
    bind = op.get_bind()
    bind.execute(
        sa.text("DELETE FROM public.role_permissions WHERE permission_id = ANY(:ids)"),
        {"ids": perm_ids},
    )
    bind.execute(
        sa.text("DELETE FROM public.permissions WHERE id = ANY(:ids)"),
        {"ids": perm_ids},
    )

    op.drop_table("order_events")
    op.drop_table("order_cancellations")
    op.drop_table("order_items")
    op.drop_table("orders")
    op.drop_table("order_sequences")
