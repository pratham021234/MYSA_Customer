"""Create WHITE billing, tax engine, payments, splits, tips, refunds, receipts & ledger.

Revision ID: 0009_white_billing_payments
Revises: 0008_white_staff_kitchen_ops
Create Date: 2026-12-23
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import get_settings

revision: str = "0009_white_billing_payments"
down_revision: str | None = "0008_white_staff_kitchen_ops"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAMESPACE = uuid.UUID("7f9d3b8a-4e2c-41a6-9c1d-2b5e8f0a3c4d")

_BILLING_PERMISSIONS: tuple[tuple[str, str, str], ...] = (
    ("billing.read", "Read bills, line items, splits, and receipts", "branch"),
    ("billing.generate", "Generate and recalculate draft bills from eligible orders", "branch"),
    ("billing.finalize", "Finalize and void draft bills", "branch"),
    ("billing.cash.record", "Record staff-confirmed cash payments", "branch"),
    ("billing.payment.view", "View payment intents and verified transactions", "branch"),
    ("billing.split.manage", "Create and manage split bill allocations", "branch"),
    ("billing.refund.initiate", "Initiate full or partial refund requests", "branch"),
    ("billing.refund.approve", "Approve or reject refund requests", "branch"),
    ("billing.tax.manage", "Manage tax categories, policies, and policy versions", "branch"),
    ("billing.discount.manage", "Apply discounts and manual bill adjustments", "branch"),
    ("billing.reports.view", "View ledger, reconciliation, and financial overview", "branch"),
    ("billing.provider.manage", "Manage branch payment provider configuration", "branch"),
)

_ALL_BILLING_PERMS = tuple(code for code, _, _ in _BILLING_PERMISSIONS)

_ROLE_GRANTS: dict[str, tuple[str, ...]] = {
    "platform_admin": _ALL_BILLING_PERMS,
    "org_owner": _ALL_BILLING_PERMS,
    "org_admin": _ALL_BILLING_PERMS,
    "brand_manager": tuple(p for p in _ALL_BILLING_PERMS if p != "billing.provider.manage"),
    "branch_manager": (
        "billing.read",
        "billing.generate",
        "billing.finalize",
        "billing.cash.record",
        "billing.payment.view",
        "billing.split.manage",
        "billing.refund.initiate",
        "billing.refund.approve",
        "billing.discount.manage",
        "billing.reports.view",
    ),
    "staff": (
        "billing.read",
        "billing.generate",
        "billing.cash.record",
        "billing.payment.view",
        "billing.split.manage",
        "billing.refund.initiate",
    ),
}

_TENANT_MUTABLE_TABLES: tuple[str, ...] = (
    "bill_sequences",
    "tax_categories",
    "tax_policies",
    "payment_provider_configurations",
    "bills",
    "bill_orders",
    "bill_line_items",
    "bill_splits",
    "payment_intents",
    "payment_transactions",
    "payment_allocations",
    "cash_payments",
    "tips",
    "refunds",
    "reconciliation_records",
)

_TENANT_APPEND_ONLY_TABLES: tuple[str, ...] = (
    "tax_policy_versions",
    "bill_adjustments",
    "receipts",
    "financial_ledger_entries",
)

_ALL_TENANT_TABLES: tuple[str, ...] = _TENANT_MUTABLE_TABLES + _TENANT_APPEND_ONLY_TABLES


def _det_uuid(label: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, label)


def upgrade() -> None:
    # 1. bill_sequences
    op.create_table(
        "bill_sequences",
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "last_bill_value", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "last_receipt_value", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("last_bill_value >= 0", name="bill_val_nonneg"),
        sa.CheckConstraint("last_receipt_value >= 0", name="receipt_val_nonneg"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_bill_sequences_branch_org",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("branch_id", name=op.f("pk_bill_sequences")),
    )

    # 2. tax_categories
    op.create_table(
        "tax_categories",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=300), nullable=True),
        sa.Column(
            "is_exempt", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "is_zero_rated", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False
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
        sa.CheckConstraint("char_length(btrim(code)) > 0", name="code_nonempty"),
        sa.CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_tax_categories_branch_org",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tax_categories")),
        sa.UniqueConstraint("branch_id", "code", name="uq_tax_categories_branch_code"),
        sa.UniqueConstraint("id", "organization_id", "branch_id", name="uq_tax_cat_id_org_br"),
    )

    # 3. tax_policies
    op.create_table(
        "tax_policies",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=140), nullable=False),
        sa.Column("jurisdiction_code", sa.String(length=32), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("tax_registration_number", sa.String(length=64), nullable=True),
        sa.Column(
            "pricing_mode",
            sa.String(length=16),
            server_default=sa.text("'exclusive'"),
            nullable=False,
        ),
        sa.Column(
            "rounding_mode",
            sa.String(length=16),
            server_default=sa.text("'half_up'"),
            nullable=False,
        ),
        sa.Column(
            "is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        sa.CheckConstraint(
            "pricing_mode IN ('exclusive', 'inclusive')", name="pricing_mode_valid"
        ),
        sa.CheckConstraint(
            "rounding_mode IN ('half_up', 'half_even')", name="rounding_mode_valid"
        ),
        sa.CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_tax_policies_branch_org",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_tax_policies_created_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tax_policies")),
        sa.UniqueConstraint("id", "organization_id", "branch_id", name="uq_tax_pol_id_org_br"),
    )
    op.create_index(
        "ix_tax_policies_org_br_active",
        "tax_policies",
        ["organization_id", "branch_id", "is_active"],
    )

    # 4. tax_policy_versions (append-only)
    op.create_table(
        "tax_policy_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tax_policy_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "components_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "category_overrides_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "service_charge_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "service_charge_label",
            sa.String(length=80),
            server_default=sa.text("'Service Charge'"),
            nullable=False,
        ),
        sa.Column(
            "service_charge_percent",
            sa.Numeric(precision=7, scale=4),
            server_default=sa.text("0.0000"),
            nullable=False,
        ),
        sa.Column(
            "tip_suggestions_percent_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[\"5\",\"10\",\"15\"]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "tip_allocation_policy",
            sa.String(length=64),
            server_default=sa.text("'staff_pool_record_only'"),
            nullable=False,
        ),
        sa.Column("change_note", sa.String(length=300), nullable=True),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("version_number >= 1", name="version_pos"),
        sa.CheckConstraint(
            "service_charge_percent >= 0 AND service_charge_percent <= 100",
            name="svc_pct_range",
        ),
        sa.CheckConstraint(
            "effective_until IS NULL OR effective_until > effective_from",
            name="effective_window_valid",
        ),
        sa.ForeignKeyConstraint(
            ["tax_policy_id", "organization_id", "branch_id"],
            ["tax_policies.id", "tax_policies.organization_id", "tax_policies.branch_id"],
            name="fk_tax_pol_ver_policy_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_tax_policy_versions_created_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tax_policy_versions")),
        sa.UniqueConstraint("tax_policy_id", "version_number", name="uq_tax_pol_ver_num"),
        sa.UniqueConstraint(
            "id", "organization_id", "branch_id", name="uq_tax_pol_ver_id_org_br"
        ),
    )
    op.create_index(
        "ix_tax_pol_ver_policy_effective",
        "tax_policy_versions",
        ["tax_policy_id", "effective_from", "version_number"],
    )

    # 5. payment_provider_configurations
    op.create_table(
        "payment_provider_configurations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "provider_code",
            sa.String(length=32),
            server_default=sa.text("'none'"),
            nullable=False,
        ),
        sa.Column(
            "enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "allowed_methods_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[\"cash\"]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "allow_overpayment", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "settings_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.CheckConstraint("provider_code IN ('none', 'sandbox')", name="provider_valid"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_pay_provider_cfg_branch_org",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name=op.f("fk_payment_provider_configurations_updated_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_provider_configurations")),
        sa.UniqueConstraint("branch_id", name="uq_pay_provider_cfg_branch"),
    )

    # 6. bills
    op.create_table(
        "bills",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("table_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("guest_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("bill_number", sa.String(length=32), nullable=False),
        sa.Column("bill_ref", sa.String(length=48), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("bill_scope", sa.String(length=32), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'draft'"),
            nullable=False,
        ),
        sa.Column("venue_name_snapshot", sa.String(length=160), nullable=False),
        sa.Column("branch_name_snapshot", sa.String(length=160), nullable=False),
        sa.Column("branch_address_snapshot", sa.String(length=300), nullable=False),
        sa.Column("tax_registration_snapshot", sa.String(length=64), nullable=True),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("tax_policy_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "tax_configured", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "pricing_mode_snapshot",
            sa.String(length=16),
            server_default=sa.text("'exclusive'"),
            nullable=False,
        ),
        sa.Column(
            "tax_policy_snapshot",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "tax_breakdown_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "subtotal_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "discount_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "taxable_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "tax_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "service_charge_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("service_charge_label", sa.String(length=80), nullable=True),
        sa.Column(
            "service_charge_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "tip_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "rounding_adjustment",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "grand_total_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "paid_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "refunded_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "outstanding_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("finalized_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("void_reason", sa.String(length=400), nullable=True),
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
        sa.CheckConstraint(
            "bill_scope IN ('single_order', 'guest_session', 'table_consolidated')",
            name="scope_valid",
        ),
        sa.CheckConstraint(
            "status IN ('draft', 'finalized', 'partially_paid', 'paid', 'voided')",
            name="status_valid",
        ),
        sa.CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        sa.CheckConstraint("subtotal_amount >= 0", name="subtotal_nonneg"),
        sa.CheckConstraint("discount_amount >= 0", name="discount_nonneg"),
        sa.CheckConstraint("taxable_amount >= 0", name="taxable_nonneg"),
        sa.CheckConstraint("tax_amount >= 0", name="tax_nonneg"),
        sa.CheckConstraint("service_charge_amount >= 0", name="svc_nonneg"),
        sa.CheckConstraint("tip_amount >= 0", name="tip_nonneg"),
        sa.CheckConstraint("grand_total_amount >= 0", name="grand_total_nonneg"),
        sa.CheckConstraint("paid_amount >= 0", name="paid_nonneg"),
        sa.CheckConstraint("refunded_amount >= 0", name="refunded_nonneg"),
        sa.CheckConstraint("refunded_amount <= paid_amount", name="refunded_le_paid"),
        sa.CheckConstraint("outstanding_amount >= 0", name="outstanding_nonneg"),
        sa.CheckConstraint("version >= 1", name="version_pos"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_bills_branch_org",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["table_id", "organization_id", "branch_id"],
            ["dining_tables.id", "dining_tables.organization_id", "dining_tables.branch_id"],
            name="fk_bills_table_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["tax_policy_version_id", "organization_id", "branch_id"],
            [
                "tax_policy_versions.id",
                "tax_policy_versions.organization_id",
                "tax_policy_versions.branch_id",
            ],
            name="fk_bills_tax_pol_ver_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["guest_session_id"],
            ["guest_sessions.id"],
            name=op.f("fk_bills_guest_session_id_guest_sessions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name=op.f("fk_bills_created_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["finalized_by_user_id"],
            ["users.id"],
            name=op.f("fk_bills_finalized_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bills")),
        sa.UniqueConstraint("branch_id", "bill_number", name="uq_bills_branch_number"),
        sa.UniqueConstraint("branch_id", "idempotency_key", name="uq_bills_branch_idemp"),
        sa.UniqueConstraint("bill_ref", name="uq_bills_ref"),
        sa.UniqueConstraint("id", "organization_id", "branch_id", name="uq_bills_id_org_br"),
    )
    op.create_index(
        "ix_bills_org_br_status", "bills", ["organization_id", "branch_id", "status"]
    )
    op.create_index("ix_bills_table", "bills", ["table_id"])
    op.create_index("ix_bills_guest_session", "bills", ["guest_session_id"])

    # 7. bill_orders
    op.create_table(
        "bill_orders",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_bill_orders_bill_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_id", "organization_id", "branch_id"],
            ["orders.id", "orders.organization_id", "orders.branch_id"],
            name="fk_bill_orders_order_org_br",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bill_orders")),
        sa.UniqueConstraint("bill_id", "order_id", name="uq_bill_orders_pair"),
    )
    op.create_index(
        "uq_bill_orders_active_order",
        "bill_orders",
        ["order_id"],
        unique=True,
        postgresql_where=sa.text("is_active = true"),
    )
    op.create_index("ix_bill_orders_bill", "bill_orders", ["bill_id"])

    # 8. bill_line_items
    op.create_table(
        "bill_line_items",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("order_item_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("guest_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("order_number_snapshot", sa.String(length=32), nullable=False),
        sa.Column("item_name_snapshot", sa.String(length=160), nullable=False),
        sa.Column("variant_name_snapshot", sa.String(length=80), nullable=True),
        sa.Column(
            "modifier_snapshots",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("tax_category_code", sa.String(length=64), nullable=True),
        sa.Column(
            "tax_components_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("unit_price", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("quantity_ordered_snapshot", sa.Integer(), nullable=False),
        sa.Column(
            "quantity_cancelled_pre_dispatch",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "quantity_post_dispatch_cancelled",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("quantity_billed", sa.Integer(), nullable=False),
        sa.Column("line_subtotal", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "discount_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "taxable_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "tax_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column("line_total", sa.Numeric(precision=12, scale=2), nullable=False),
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
        sa.CheckConstraint("unit_price >= 0", name="unit_price_nonneg"),
        sa.CheckConstraint("quantity_billed >= 0", name="qty_billed_nonneg"),
        sa.CheckConstraint("line_subtotal >= 0", name="subtotal_nonneg"),
        sa.CheckConstraint("discount_amount >= 0", name="discount_nonneg"),
        sa.CheckConstraint("taxable_amount >= 0", name="taxable_nonneg"),
        sa.CheckConstraint("tax_amount >= 0", name="tax_nonneg"),
        sa.CheckConstraint("line_total >= 0", name="total_nonneg"),
        sa.ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_bill_li_bill_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_id", "organization_id", "branch_id"],
            ["orders.id", "orders.organization_id", "orders.branch_id"],
            name="fk_bill_li_order_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["order_item_id"],
            ["order_items.id"],
            name=op.f("fk_bill_line_items_order_item_id_order_items"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["guest_session_id"],
            ["guest_sessions.id"],
            name=op.f("fk_bill_line_items_guest_session_id_guest_sessions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bill_line_items")),
        sa.UniqueConstraint("id", "organization_id", "branch_id", name="uq_bill_li_id_org_br"),
    )
    op.create_index("ix_bill_li_bill", "bill_line_items", ["bill_id"])

    # 9. bill_adjustments (append-only)
    op.create_table(
        "bill_adjustments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_line_item_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("adjustment_type", sa.String(length=40), nullable=False),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("calc_mode", sa.String(length=16), nullable=False),
        sa.Column("input_value", sa.Numeric(precision=12, scale=4), nullable=False),
        sa.Column("computed_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("before_total", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("after_total", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("reason", sa.String(length=400), nullable=False),
        sa.Column("actor_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "adjustment_type IN ('item_discount', 'bill_discount', 'manual_adjustment', "
            "'post_dispatch_cancellation', 'service_charge_override')",
            name="type_valid",
        ),
        sa.CheckConstraint("scope IN ('item', 'bill')", name="scope_valid"),
        sa.CheckConstraint("calc_mode IN ('fixed', 'percent')", name="calc_mode_valid"),
        sa.CheckConstraint("input_value >= 0", name="input_nonneg"),
        sa.CheckConstraint("computed_amount >= 0", name="computed_nonneg"),
        sa.CheckConstraint("before_total >= 0 AND after_total >= 0", name="totals_nonneg"),
        sa.ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_bill_adj_bill_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["bill_line_item_id", "organization_id", "branch_id"],
            [
                "bill_line_items.id",
                "bill_line_items.organization_id",
                "bill_line_items.branch_id",
            ],
            name="fk_bill_adj_li_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_bill_adjustments_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bill_adjustments")),
    )
    op.create_index("ix_bill_adj_bill", "bill_adjustments", ["bill_id", "created_at"])

    # 10. bill_splits
    op.create_table(
        "bill_splits",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("guest_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("split_mode", sa.String(length=24), nullable=False),
        sa.Column("split_index", sa.Integer(), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=False),
        sa.Column("allocated_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "paid_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "items_json",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'pending'"),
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
        sa.CheckConstraint(
            "split_mode IN ('equal', 'item', 'quantity', 'custom')", name="mode_valid"
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'partially_paid', 'paid', 'cancelled')",
            name="status_valid",
        ),
        sa.CheckConstraint("allocated_amount >= 0", name="alloc_nonneg"),
        sa.CheckConstraint("paid_amount >= 0", name="paid_nonneg"),
        sa.CheckConstraint("split_index >= 0", name="idx_nonneg"),
        sa.ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_bill_splits_bill_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["guest_session_id"],
            ["guest_sessions.id"],
            name=op.f("fk_bill_splits_guest_session_id_guest_sessions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_bill_splits")),
        sa.UniqueConstraint("id", "organization_id", "branch_id", name="uq_bill_splits_id_org_br"),
    )
    op.create_index("ix_bill_splits_bill", "bill_splits", ["bill_id", "split_index"])

    # 11. payment_intents
    op.create_table(
        "payment_intents",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_split_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("guest_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("intent_ref", sa.String(length=48), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("provider_code", sa.String(length=32), nullable=False),
        sa.Column("provider_intent_id", sa.String(length=128), nullable=True),
        sa.Column("payment_method", sa.String(length=24), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "tip_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column("total_charge_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'created'"),
            nullable=False,
        ),
        sa.Column("client_action_url", sa.String(length=500), nullable=True),
        sa.Column("failure_reason", sa.String(length=400), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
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
        sa.CheckConstraint("provider_code IN ('none', 'sandbox')", name="provider_valid"),
        sa.CheckConstraint(
            "payment_method IN ('upi', 'card', 'digital_other')", name="method_valid"
        ),
        sa.CheckConstraint(
            "status IN ('created', 'pending', 'requires_action', 'processing', 'succeeded', "
            "'failed', 'expired', 'cancelled', 'partially_refunded', 'refunded')",
            name="status_valid",
        ),
        sa.CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        sa.CheckConstraint("amount > 0", name="amount_pos"),
        sa.CheckConstraint("tip_amount >= 0", name="tip_nonneg"),
        sa.CheckConstraint("total_charge_amount = amount + tip_amount", name="total_consistent"),
        sa.ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_pay_intents_bill_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["bill_split_id", "organization_id", "branch_id"],
            ["bill_splits.id", "bill_splits.organization_id", "bill_splits.branch_id"],
            name="fk_pay_intents_split_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["guest_session_id"],
            ["guest_sessions.id"],
            name=op.f("fk_payment_intents_guest_session_id_guest_sessions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_intents")),
        sa.UniqueConstraint("intent_ref", name="uq_payment_intents_ref"),
        sa.UniqueConstraint("bill_id", "idempotency_key", name="uq_pay_intents_bill_idemp"),
        sa.UniqueConstraint(
            "id", "organization_id", "branch_id", name="uq_pay_intents_id_org_br"
        ),
    )
    op.create_index("ix_pay_intents_bill_status", "payment_intents", ["bill_id", "status"])
    op.create_index(
        "ix_pay_intents_provider_ref",
        "payment_intents",
        ["provider_code", "provider_intent_id"],
    )

    # 12. payment_transactions
    op.create_table(
        "payment_transactions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_intent_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("guest_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("transaction_ref", sa.String(length=48), nullable=False),
        sa.Column("provider_code", sa.String(length=32), nullable=False),
        sa.Column("provider_transaction_id", sa.String(length=128), nullable=True),
        sa.Column("provider_event_id", sa.String(length=128), nullable=True),
        sa.Column("payment_method", sa.String(length=24), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "tip_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column("total_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "refunded_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("verified_by_type", sa.String(length=24), nullable=False),
        sa.Column("verified_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "metadata_json",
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
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "payment_method IN ('upi', 'card', 'cash', 'digital_other')", name="method_valid"
        ),
        sa.CheckConstraint(
            "status IN ('succeeded', 'failed', 'partially_refunded', 'refunded')",
            name="status_valid",
        ),
        sa.CheckConstraint(
            "verified_by_type IN ('webhook', 'provider_poll', 'staff_cash')",
            name="verified_by_valid",
        ),
        sa.CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        sa.CheckConstraint("amount >= 0", name="amount_nonneg"),
        sa.CheckConstraint("tip_amount >= 0", name="tip_nonneg"),
        sa.CheckConstraint("refunded_amount >= 0", name="refunded_nonneg"),
        sa.CheckConstraint("total_amount = amount + tip_amount", name="total_consistent"),
        sa.CheckConstraint("refunded_amount <= total_amount", name="refunded_le_total"),
        sa.ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_pay_txns_bill_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["payment_intent_id", "organization_id", "branch_id"],
            [
                "payment_intents.id",
                "payment_intents.organization_id",
                "payment_intents.branch_id",
            ],
            name="fk_pay_txns_intent_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["guest_session_id"],
            ["guest_sessions.id"],
            name=op.f("fk_payment_transactions_guest_session_id_guest_sessions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["verified_by_user_id"],
            ["users.id"],
            name=op.f("fk_payment_transactions_verified_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_transactions")),
        sa.UniqueConstraint("transaction_ref", name="uq_pay_txns_ref"),
        sa.UniqueConstraint(
            "id", "organization_id", "branch_id", name="uq_pay_txns_id_org_br"
        ),
    )
    op.create_index(
        "uq_pay_txns_provider_event",
        "payment_transactions",
        ["provider_code", "provider_event_id"],
        unique=True,
        postgresql_where=sa.text("provider_event_id IS NOT NULL"),
    )
    op.create_index(
        "ix_pay_txns_bill_status", "payment_transactions", ["bill_id", "status"]
    )

    # 13. payment_allocations
    op.create_table(
        "payment_allocations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_transaction_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_split_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("allocated_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "tip_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("allocated_amount >= 0", name="alloc_nonneg"),
        sa.CheckConstraint("tip_amount >= 0", name="tip_nonneg"),
        sa.ForeignKeyConstraint(
            ["payment_transaction_id", "organization_id", "branch_id"],
            [
                "payment_transactions.id",
                "payment_transactions.organization_id",
                "payment_transactions.branch_id",
            ],
            name="fk_pay_alloc_txn_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_pay_alloc_bill_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["bill_split_id", "organization_id", "branch_id"],
            ["bill_splits.id", "bill_splits.organization_id", "bill_splits.branch_id"],
            name="fk_pay_alloc_split_org_br",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_allocations")),
    )
    op.create_index("ix_pay_alloc_bill", "payment_allocations", ["bill_id"])
    op.create_index(
        "ix_pay_alloc_txn", "payment_allocations", ["payment_transaction_id"]
    )

    # 14. cash_payments
    op.create_table(
        "cash_payments",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_transaction_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_split_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("amount_tendered", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("amount_applied", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "tip_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "change_returned",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column("confirmed_by_user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.Column(
            "confirmed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount_tendered >= 0", name="tendered_nonneg"),
        sa.CheckConstraint("amount_applied > 0", name="applied_pos"),
        sa.CheckConstraint("tip_amount >= 0", name="tip_nonneg"),
        sa.CheckConstraint("change_returned >= 0", name="change_nonneg"),
        sa.CheckConstraint(
            "amount_tendered >= amount_applied + tip_amount", name="tendered_covers_total"
        ),
        sa.ForeignKeyConstraint(
            ["payment_transaction_id", "organization_id", "branch_id"],
            [
                "payment_transactions.id",
                "payment_transactions.organization_id",
                "payment_transactions.branch_id",
            ],
            name="fk_cash_pay_txn_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_cash_pay_bill_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by_user_id"],
            ["users.id"],
            name=op.f("fk_cash_payments_confirmed_by_user_id_users"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_cash_payments")),
        sa.UniqueConstraint("payment_transaction_id", name="uq_cash_pay_txn"),
    )

    # 15. tips
    op.create_table(
        "tips",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_split_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("payment_transaction_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("guest_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("allocation_policy", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'recorded'"),
            nullable=False,
        ),
        sa.Column("note", sa.String(length=300), nullable=True),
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
        sa.CheckConstraint("status IN ('recorded', 'adjusted', 'refunded')", name="status_valid"),
        sa.CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        sa.CheckConstraint("amount >= 0", name="amount_nonneg"),
        sa.ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_tips_bill_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["payment_transaction_id", "organization_id", "branch_id"],
            [
                "payment_transactions.id",
                "payment_transactions.organization_id",
                "payment_transactions.branch_id",
            ],
            name="fk_tips_txn_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["guest_session_id"],
            ["guest_sessions.id"],
            name=op.f("fk_tips_guest_session_id_guest_sessions"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tips")),
    )
    op.create_index("ix_tips_bill", "tips", ["bill_id"])

    # 16. refunds
    op.create_table(
        "refunds",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_transaction_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("refund_ref", sa.String(length=48), nullable=False),
        sa.Column("idempotency_key", sa.String(length=128), nullable=False),
        sa.Column("refund_type", sa.String(length=16), nullable=False),
        sa.Column("method", sa.String(length=16), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "tip_refund_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column("reason", sa.String(length=400), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'requested'"),
            nullable=False,
        ),
        sa.Column("provider_refund_id", sa.String(length=128), nullable=True),
        sa.Column("failure_reason", sa.String(length=400), nullable=True),
        sa.Column("requested_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("approved_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("review_note", sa.String(length=400), nullable=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("refund_type IN ('full', 'partial')", name="type_valid"),
        sa.CheckConstraint("method IN ('provider', 'cash')", name="method_valid"),
        sa.CheckConstraint(
            "status IN ('requested', 'approved', 'processing', 'succeeded', "
            "'rejected', 'failed')",
            name="status_valid",
        ),
        sa.CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        sa.CheckConstraint("amount >= 0", name="amount_nonneg"),
        sa.CheckConstraint("tip_refund_amount >= 0", name="tip_nonneg"),
        sa.CheckConstraint("amount + tip_refund_amount > 0", name="total_pos"),
        sa.ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_refunds_bill_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["payment_transaction_id", "organization_id", "branch_id"],
            [
                "payment_transactions.id",
                "payment_transactions.organization_id",
                "payment_transactions.branch_id",
            ],
            name="fk_refunds_txn_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by_user_id"],
            ["users.id"],
            name=op.f("fk_refunds_requested_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["approved_by_user_id"],
            ["users.id"],
            name=op.f("fk_refunds_approved_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_refunds")),
        sa.UniqueConstraint("refund_ref", name="uq_refunds_ref"),
        sa.UniqueConstraint("branch_id", "idempotency_key", name="uq_refunds_branch_idemp"),
    )
    op.create_index("ix_refunds_bill_status", "refunds", ["bill_id", "status"])
    op.create_index("ix_refunds_txn", "refunds", ["payment_transaction_id"])

    # 17. receipts (append-only)
    op.create_table(
        "receipts",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("bill_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("payment_transaction_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("guest_session_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("receipt_number", sa.String(length=32), nullable=False),
        sa.Column("receipt_ref", sa.String(length=48), nullable=False),
        sa.Column("receipt_type", sa.String(length=24), nullable=False),
        sa.Column("supersedes_receipt_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("snapshot_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "issued_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "receipt_type IN ('partial_payment', 'paid_final', 'refund_note', 'correction')",
            name="type_valid",
        ),
        sa.ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_receipts_bill_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["payment_transaction_id", "organization_id", "branch_id"],
            [
                "payment_transactions.id",
                "payment_transactions.organization_id",
                "payment_transactions.branch_id",
            ],
            name="fk_receipts_txn_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["guest_session_id"],
            ["guest_sessions.id"],
            name=op.f("fk_receipts_guest_session_id_guest_sessions"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_receipt_id"],
            ["receipts.id"],
            name=op.f("fk_receipts_supersedes_receipt_id_receipts"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_receipts")),
        sa.UniqueConstraint("branch_id", "receipt_number", name="uq_receipts_branch_number"),
        sa.UniqueConstraint("receipt_ref", name="uq_receipts_ref"),
    )
    op.create_index("ix_receipts_bill_issued", "receipts", ["bill_id", "issued_at"])
    op.create_index("ix_receipts_guest", "receipts", ["guest_session_id"])

    # 18. financial_ledger_entries (append-only double-entry balanced ledger)
    op.create_table(
        "financial_ledger_entries",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("entry_group_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("idempotency_key", sa.String(length=160), nullable=False),
        sa.Column("bill_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("payment_transaction_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("refund_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("entry_type", sa.String(length=32), nullable=False),
        sa.Column("account_code", sa.String(length=48), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column(
            "debit_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column(
            "credit_amount",
            sa.Numeric(precision=12, scale=2),
            server_default=sa.text("0.00"),
            nullable=False,
        ),
        sa.Column("description", sa.String(length=300), nullable=False),
        sa.Column("actor_type", sa.String(length=24), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=True),
        sa.Column(
            "entry_metadata",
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
        sa.CheckConstraint(
            "entry_type IN ('bill_finalized', 'payment_cash', 'payment_digital', "
            "'tip_collected', 'refund_issued', 'adjustment', 'reconciliation')",
            name="type_valid",
        ),
        sa.CheckConstraint(
            "account_code IN ('asset:cash_on_hand', 'asset:gateway_clearing', "
            "'asset:accounts_receivable', 'revenue:food_beverage', 'revenue:service_charge', "
            "'contra:discounts', 'liability:tax_payable', 'liability:tips_payable', "
            "'contra:refunds', 'adjustment:rounding', 'adjustment:reconciliation')",
            name="account_valid",
        ),
        sa.CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        sa.CheckConstraint("debit_amount >= 0 AND credit_amount >= 0", name="amounts_nonneg"),
        sa.CheckConstraint(
            "(debit_amount > 0 AND credit_amount = 0) "
            "OR (credit_amount > 0 AND debit_amount = 0)",
            name="single_sided_entry",
        ),
        sa.ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_ledger_bill_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["payment_transaction_id", "organization_id", "branch_id"],
            [
                "payment_transactions.id",
                "payment_transactions.organization_id",
                "payment_transactions.branch_id",
            ],
            name="fk_ledger_txn_org_br",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["refund_id"],
            ["refunds.id"],
            name=op.f("fk_financial_ledger_entries_refund_id_refunds"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_financial_ledger_entries")),
        sa.UniqueConstraint("branch_id", "idempotency_key", name="uq_ledger_branch_idemp"),
    )
    op.create_index(
        "ix_ledger_org_br_created",
        "financial_ledger_entries",
        ["organization_id", "branch_id", "created_at"],
    )
    op.create_index("ix_ledger_group", "financial_ledger_entries", ["entry_group_id"])
    op.create_index("ix_ledger_bill", "financial_ledger_entries", ["bill_id"])

    # 19. reconciliation_records
    op.create_table(
        "reconciliation_records",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("period_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("period_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expected_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("actual_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("difference_amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("status", sa.String(length=24), nullable=False),
        sa.Column("notes", sa.String(length=400), nullable=True),
        sa.Column("checked_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.CheckConstraint(
            "source_type IN ('provider', 'cash_drawer', 'ledger_balance')",
            name="source_valid",
        ),
        sa.CheckConstraint(
            "status IN ('matched', 'discrepancy', 'resolved')", name="status_valid"
        ),
        sa.CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        sa.CheckConstraint("period_end >= period_start", name="period_valid"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_recon_branch_org",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["checked_by_user_id"],
            ["users.id"],
            name=op.f("fk_reconciliation_records_checked_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reconciliation_records")),
    )
    op.create_index(
        "ix_recon_org_br_period",
        "reconciliation_records",
        ["organization_id", "branch_id", "period_end"],
    )

    # 20. payment_webhook_events (append-only webhook deduplication/audit log)
    op.create_table(
        "payment_webhook_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("provider_code", sa.String(length=32), nullable=False),
        sa.Column("provider_event_id", sa.String(length=128), nullable=False),
        sa.Column("event_type", sa.String(length=64), nullable=False),
        sa.Column("signature_valid", sa.Boolean(), nullable=False),
        sa.Column("payload_sha256", sa.String(length=64), nullable=False),
        sa.Column("processing_status", sa.String(length=24), nullable=False),
        sa.Column("error_message", sa.String(length=400), nullable=True),
        sa.Column(
            "received_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "processing_status IN ('processed', 'duplicate', 'rejected', 'ignored')",
            name="status_valid",
        ),
        sa.CheckConstraint("char_length(payload_sha256) = 64", name="sha256_len"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payment_webhook_events")),
    )
    op.create_index(
        "ix_pay_webhook_provider_event",
        "payment_webhook_events",
        ["provider_code", "provider_event_id"],
    )

    # --- Narrow SECURITY DEFINER resolver for signed provider webhooks ---
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.mysa_lookup_payment_intent_by_provider_ref(
            p_provider_code text,
            p_provider_intent_id text
        )
        RETURNS TABLE (
            intent_id uuid,
            organization_id uuid,
            branch_id uuid,
            bill_id uuid,
            bill_split_id uuid,
            guest_session_id uuid,
            status text,
            currency_code text,
            amount numeric(12, 2),
            tip_amount numeric(12, 2),
            total_charge_amount numeric(12, 2)
        )
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT
                pi.id,
                pi.organization_id,
                pi.branch_id,
                pi.bill_id,
                pi.bill_split_id,
                pi.guest_session_id,
                pi.status::text,
                pi.currency_code::text,
                pi.amount,
                pi.tip_amount,
                pi.total_charge_amount
            FROM public.payment_intents pi
            WHERE pi.provider_code = p_provider_code
              AND pi.provider_intent_id = p_provider_intent_id
            LIMIT 1;
        $$;
        """
    )

    # --- Seed granular billing permissions & least-privilege role grants ---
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
    for code, desc, scope in _BILLING_PERMISSIONS:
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

    # --- Enable FORCE RLS on every tenant-owned financial table ---
    for tbl in _ALL_TENANT_TABLES:
        op.execute(f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE public.{tbl} FORCE ROW LEVEL SECURITY;")
        if tbl in _TENANT_APPEND_ONLY_TABLES:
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
                CREATE POLICY {tbl}_insert_policy ON public.{tbl}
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

    # --- Least-privilege grants for mysa_app ---
    app_role = get_settings().APP_DB_ROLE
    mut_grants = "\n".join(
        f"EXECUTE format('GRANT SELECT, INSERT, UPDATE, DELETE ON public.{t} TO %I', "
        "'__APP_ROLE__');"
        for t in _TENANT_MUTABLE_TABLES
    )
    ao_tables = _TENANT_APPEND_ONLY_TABLES + ("payment_webhook_events",)
    ao_grants = "\n".join(
        f"EXECUTE format('GRANT SELECT, INSERT ON public.{t} TO %I', '__APP_ROLE__');\n"
        f"EXECUTE format('REVOKE UPDATE, DELETE, TRUNCATE ON public.{t} FROM %I', "
        "'__APP_ROLE__');"
        for t in ao_tables
    )
    grant_sql = (
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '__APP_ROLE__') THEN
                __MUT_GRANTS__
                __AO_GRANTS__
                EXECUTE format(
                    'GRANT EXECUTE ON FUNCTION '
                    'public.mysa_lookup_payment_intent_by_provider_ref(text, text) TO %I',
                    '__APP_ROLE__'
                );
            END IF;
        END
        $$
        """
        .replace("__MUT_GRANTS__", mut_grants)
        .replace("__AO_GRANTS__", ao_grants)
        .replace("__APP_ROLE__", app_role)
    )
    op.execute(grant_sql)


def downgrade() -> None:
    perm_ids = [_det_uuid(f"perm:{code}") for code, _, _ in _BILLING_PERMISSIONS]
    bind = op.get_bind()
    bind.execute(
        sa.text("DELETE FROM public.role_permissions WHERE permission_id = ANY(:ids)"),
        {"ids": perm_ids},
    )
    bind.execute(
        sa.text("DELETE FROM public.permissions WHERE id = ANY(:ids)"),
        {"ids": perm_ids},
    )

    op.execute(
        "DROP FUNCTION IF EXISTS public.mysa_lookup_payment_intent_by_provider_ref(text, text);"
    )

    for tbl in (
        "payment_webhook_events",
        "reconciliation_records",
        "financial_ledger_entries",
        "receipts",
        "refunds",
        "tips",
        "cash_payments",
        "payment_allocations",
        "payment_transactions",
        "payment_intents",
        "bill_splits",
        "bill_adjustments",
        "bill_line_items",
        "bill_orders",
        "bills",
        "payment_provider_configurations",
        "tax_policy_versions",
        "tax_policies",
        "tax_categories",
        "bill_sequences",
    ):
        op.drop_table(tbl)
