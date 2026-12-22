"""Create WHITE kitchen stations, routing, tickets, events, Step 7 cancel fix & perms.

Revision ID: 0008_white_staff_kitchen_ops
Revises: 0007_white_orders
Create Date: 2026-12-22
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import get_settings

revision: str = "0008_white_staff_kitchen_ops"
down_revision: str | None = "0007_white_orders"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAMESPACE = uuid.UUID("7f9d3b8a-4e2c-41a6-9c1d-2b5e8f0a3c4d")

_KITCHEN_PERMISSIONS: tuple[tuple[str, str, str], ...] = (
    ("kitchen.station.manage", "Create, edit, deactivate stations & routing rules", "branch"),
    ("kds.view", "View dispatched kitchen tickets on KDS", "branch"),
    ("kds.prepare", "Start preparation, mark quantities ready, add notes/delays", "branch"),
    ("kds.recall", "Recall ready kitchen items with reason", "branch"),
    ("kds.complete", "Mark ready kitchen items handed over/completed", "branch"),
)

_ALL_KITCHEN_PERMS = tuple(code for code, _, _ in _KITCHEN_PERMISSIONS)

_ROLE_GRANTS: dict[str, tuple[str, ...]] = {
    "platform_admin": _ALL_KITCHEN_PERMS,
    "org_owner": _ALL_KITCHEN_PERMS,
    "org_admin": _ALL_KITCHEN_PERMS,
    "brand_manager": _ALL_KITCHEN_PERMS,
    "branch_manager": ("kds.view", "kds.prepare", "kds.recall", "kds.complete"),
    "staff": ("kds.view", "kds.prepare", "kds.complete"),
}


def _det_uuid(label: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, label)


def upgrade() -> None:
    # --- Backward-compatible Step 7 defect fix ---
    # Separate approved post-dispatch cancellations from pre-dispatch cancellations
    # so `quantity_dispatched` is NEVER rewritten downward to fit a CHECK constraint.
    op.add_column(
        "order_items",
        sa.Column(
            "quantity_post_dispatch_cancelled",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
    )
    op.create_check_constraint(
        "qty_post_disp_cancel_nonneg",
        "order_items",
        "quantity_post_dispatch_cancelled >= 0",
    )
    op.create_check_constraint(
        "qty_post_disp_cancel_le_disp",
        "order_items",
        "quantity_post_dispatch_cancelled <= quantity_dispatched",
    )

    # Extend status CHECK constraints on orders and order_items for KDS preparation states.
    op.drop_constraint("ck_orders_status_valid", "orders", type_="check")
    op.create_check_constraint(
        "status_valid",
        "orders",
        "status IN ('awaiting_confirmation', 'confirmed', 'partially_dispatched', "
        "'dispatched', 'preparing', 'partially_ready', 'ready', "
        "'partially_cancelled', 'cancelled', 'completed')",
    )
    op.drop_constraint("ck_order_items_status_valid", "order_items", type_="check")
    op.create_check_constraint(
        "status_valid",
        "order_items",
        "status IN ('pending_confirmation', 'confirmed', 'partially_dispatched', "
        "'dispatched', 'preparing', 'partially_ready', 'ready', "
        "'partially_cancelled', 'cancelled', 'completed')",
    )

    # --- Kitchen Stations & Routing ---
    op.create_table(
        "kitchen_stations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column(
            "station_type",
            sa.String(length=24),
            server_default=sa.text("'main'"),
            nullable=False,
        ),
        sa.Column(
            "is_default_fallback",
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
        sa.PrimaryKeyConstraint("id", name="pk_kitchen_stations"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_kitchen_stations_branch_org",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("branch_id", "code", name="uq_kitchen_stations_branch_code"),
        sa.UniqueConstraint("id", "organization_id", "branch_id", name="uq_kitchen_st_id_org_br"),
        sa.CheckConstraint(
            "station_type IN ('main', 'pizza', 'beverage', 'dessert', "
            "'grill', 'bar', 'cold', 'custom')",
            name="type_valid",
        ),
        sa.CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        sa.CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        sa.CheckConstraint("char_length(btrim(code)) > 0", name="code_nonempty"),
    )
    op.create_index(
        "uq_kitchen_stations_branch_default",
        "kitchen_stations",
        ["branch_id"],
        unique=True,
        postgresql_where=sa.text("is_default_fallback = true AND is_active = true"),
    )
    op.create_index(
        "ix_kitchen_stations_org_br_active",
        "kitchen_stations",
        ["organization_id", "branch_id", "is_active"],
    )

    op.create_table(
        "kitchen_station_assignments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("station_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("menu_category_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("menu_item_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_kitchen_station_assignments"),
        sa.ForeignKeyConstraint(
            ["station_id", "organization_id", "branch_id"],
            [
                "kitchen_stations.id",
                "kitchen_stations.organization_id",
                "kitchen_stations.branch_id",
            ],
            name="fk_kitchen_assign_station_org_br",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["menu_category_id", "organization_id"],
            ["menu_categories.id", "menu_categories.organization_id"],
            name="fk_kitchen_assign_cat_org",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["menu_item_id", "organization_id"],
            ["menu_items.id", "menu_items.organization_id"],
            name="fk_kitchen_assign_item_org",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "(menu_category_id IS NOT NULL AND menu_item_id IS NULL) "
            "OR (menu_category_id IS NULL AND menu_item_id IS NOT NULL)",
            name="target_exclusive",
        ),
    )
    op.create_index(
        "uq_kitchen_assign_br_cat",
        "kitchen_station_assignments",
        ["branch_id", "menu_category_id"],
        unique=True,
        postgresql_where=sa.text("menu_category_id IS NOT NULL"),
    )
    op.create_index(
        "uq_kitchen_assign_br_item",
        "kitchen_station_assignments",
        ["branch_id", "menu_item_id"],
        unique=True,
        postgresql_where=sa.text("menu_item_id IS NOT NULL"),
    )
    op.create_index(
        "ix_kitchen_assign_station", "kitchen_station_assignments", ["station_id"]
    )

    # --- Dispatched Kitchen Tickets & Items ---
    op.create_table(
        "kitchen_tickets",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("station_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ticket_number", sa.String(length=48), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("order_number_snapshot", sa.String(length=32), nullable=False),
        sa.Column("table_label_snapshot", sa.String(length=80), nullable=True),
        sa.Column("station_code_snapshot", sa.String(length=40), nullable=False),
        sa.Column("station_name_snapshot", sa.String(length=120), nullable=False),
        sa.Column("customer_note_snapshot", sa.String(length=500), nullable=True),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'queued'"),
            nullable=False,
        ),
        sa.Column(
            "dispatched_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("dispatched_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_kitchen_tickets"),
        sa.ForeignKeyConstraint(
            ["order_id", "organization_id", "branch_id"],
            ["orders.id", "orders.organization_id", "orders.branch_id"],
            name="fk_kitchen_tkt_order_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["station_id", "organization_id", "branch_id"],
            [
                "kitchen_stations.id",
                "kitchen_stations.organization_id",
                "kitchen_stations.branch_id",
            ],
            name="fk_kitchen_tkt_station_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["dispatched_by_user_id"],
            ["users.id"],
            name="fk_kitchen_tickets_dispatched_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("id", "organization_id", "branch_id", name="uq_kitchen_tkt_id_org_br"),
        sa.UniqueConstraint(
            "order_id", "station_id", "idempotency_key", name="uq_kitchen_tkt_order_st_idemp"
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'preparing', 'partially_ready', "
            "'ready', 'recalled', 'completed')",
            name="status_valid",
        ),
    )
    op.create_index(
        "ix_kitchen_tkt_br_st_status",
        "kitchen_tickets",
        ["organization_id", "branch_id", "station_id", "status"],
    )
    op.create_index("ix_kitchen_tkt_order", "kitchen_tickets", ["order_id"])
    op.create_index("ix_kitchen_tkt_dispatched_at", "kitchen_tickets", ["dispatched_at"])

    op.create_table(
        "kitchen_ticket_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ticket_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_item_id", postgresql.UUID(as_uuid=True), nullable=False),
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
        sa.Column("item_note_snapshot", sa.String(length=300), nullable=True),
        sa.Column("quantity_dispatched", sa.Integer(), nullable=False),
        sa.Column("quantity_queued", sa.Integer(), nullable=False),
        sa.Column(
            "quantity_preparing",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "quantity_ready",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "quantity_completed",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "post_dispatch_cancelled_qty",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'queued'"),
            nullable=False,
        ),
        sa.Column(
            "delay_reported",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("delay_note", sa.String(length=300), nullable=True),
        sa.Column("operational_note", sa.String(length=300), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ready_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_kitchen_ticket_items"),
        sa.ForeignKeyConstraint(
            ["ticket_id", "organization_id", "branch_id"],
            [
                "kitchen_tickets.id",
                "kitchen_tickets.organization_id",
                "kitchen_tickets.branch_id",
            ],
            name="fk_kitchen_ti_ticket_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_item_id"],
            ["order_items.id"],
            name="fk_kitchen_ti_order_item",
            ondelete="RESTRICT",
        ),
        sa.CheckConstraint(
            "status IN ('queued', 'preparing', 'partially_ready', "
            "'ready', 'recalled', 'completed')",
            name="status_valid",
        ),
        sa.CheckConstraint("quantity_dispatched >= 1", name="qty_disp_pos"),
        sa.CheckConstraint("quantity_queued >= 0", name="qty_queued_nonneg"),
        sa.CheckConstraint("quantity_preparing >= 0", name="qty_prep_nonneg"),
        sa.CheckConstraint("quantity_ready >= 0", name="qty_ready_nonneg"),
        sa.CheckConstraint("quantity_completed >= 0", name="qty_comp_nonneg"),
        sa.CheckConstraint("post_dispatch_cancelled_qty >= 0", name="qty_pdc_nonneg"),
        sa.CheckConstraint(
            "quantity_queued + quantity_preparing + quantity_ready + quantity_completed "
            "= quantity_dispatched",
            name="qty_conserved",
        ),
        sa.CheckConstraint(
            "post_dispatch_cancelled_qty <= quantity_dispatched",
            name="qty_pdc_le_disp",
        ),
    )
    op.create_index("ix_kitchen_ti_ticket", "kitchen_ticket_items", ["ticket_id"])
    op.create_index("ix_kitchen_ti_order_item", "kitchen_ticket_items", ["order_item_id"])

    op.create_table(
        "kitchen_ticket_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ticket_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("ticket_item_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("previous_state", sa.String(length=24), nullable=True),
        sa.Column("new_state", sa.String(length=24), nullable=True),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("reason", sa.String(length=400), nullable=True),
        sa.Column(
            "event_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_kitchen_ticket_events"),
        sa.ForeignKeyConstraint(
            ["ticket_id", "organization_id", "branch_id"],
            [
                "kitchen_tickets.id",
                "kitchen_tickets.organization_id",
                "kitchen_tickets.branch_id",
            ],
            name="fk_kitchen_te_ticket_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["ticket_item_id"],
            ["kitchen_ticket_items.id"],
            name="fk_kitchen_ticket_events_ticket_item_id_kitchen_ticket_items",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="fk_kitchen_ticket_events_actor_user_id_users",
            ondelete="SET NULL",
        ),
    )
    op.create_index(
        "ix_kitchen_te_ticket_created", "kitchen_ticket_events", ["ticket_id", "created_at"]
    )

    # Seed kitchen permissions.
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
    for code, desc, scope in _KITCHEN_PERMISSIONS:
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

    # Enable & FORCE RLS on all 5 new tables.
    all_tables = (
        "kitchen_stations",
        "kitchen_station_assignments",
        "kitchen_tickets",
        "kitchen_ticket_items",
        "kitchen_ticket_events",
    )
    for tbl in all_tables:
        op.execute(f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE public.{tbl} FORCE ROW LEVEL SECURITY;")
        if tbl == "kitchen_ticket_events":
            op.execute(
                """
                CREATE POLICY kitchen_ticket_events_select_policy ON public.kitchen_ticket_events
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
                CREATE POLICY kitchen_ticket_events_insert_policy ON public.kitchen_ticket_events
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
    mutable_tables = [t for t in all_tables if t != "kitchen_ticket_events"]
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
                    'GRANT SELECT, INSERT ON public.kitchen_ticket_events TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'REVOKE UPDATE, DELETE, TRUNCATE ON public.kitchen_ticket_events FROM %I',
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
    perm_ids = [_det_uuid(f"perm:{code}") for code, _, _ in _KITCHEN_PERMISSIONS]
    bind = op.get_bind()
    bind.execute(
        sa.text("DELETE FROM public.role_permissions WHERE permission_id = ANY(:ids)"),
        {"ids": perm_ids},
    )
    bind.execute(
        sa.text("DELETE FROM public.permissions WHERE id = ANY(:ids)"),
        {"ids": perm_ids},
    )

    op.drop_table("kitchen_ticket_events")
    op.drop_table("kitchen_ticket_items")
    op.drop_table("kitchen_tickets")
    op.drop_table("kitchen_station_assignments")
    op.drop_table("kitchen_stations")

    op.drop_constraint("ck_order_items_status_valid", "order_items", type_="check")
    op.create_check_constraint(
        "status_valid",
        "order_items",
        "status IN ('pending_confirmation', 'confirmed', 'partially_dispatched', "
        "'dispatched', 'partially_cancelled', 'cancelled', 'completed')",
    )
    op.drop_constraint("ck_orders_status_valid", "orders", type_="check")
    op.create_check_constraint(
        "status_valid",
        "orders",
        "status IN ('awaiting_confirmation', 'confirmed', 'partially_dispatched', "
        "'dispatched', 'partially_cancelled', 'cancelled', 'completed')",
    )
    op.drop_constraint("qty_post_disp_cancel_le_disp", "order_items", type_="check")
    op.drop_constraint("qty_post_disp_cancel_nonneg", "order_items", type_="check")
    op.drop_column("order_items", "quantity_post_dispatch_cancelled")
