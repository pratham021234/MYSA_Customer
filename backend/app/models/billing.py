"""WHITE billing, tax engine, payments, split bills, tips, refunds, receipts & ledger models.

Key financial invariants:
- Exact NUMERIC(12, 2) monetary columns and NUMERIC(7, 4) percentage rates (never float).
- Composite `(organization_id, branch_id)` foreign keys prevent cross-tenant/cross-branch links.
- Finalized bills snapshot venue identity, line items, discounts, tax policy version, and
  tax component breakdowns so later menu/tax changes never rewrite historical bills.
- Append-only immutable tables (`SELECT, INSERT` ONLY for `mysa_app`):
  `tax_policy_versions`, `bill_adjustments`, `receipts`, `financial_ledger_entries`,
  `payment_webhook_events`.
- Double-entry balanced ledger: every `entry_group_id` satisfies SUM(debit) == SUM(credit).
- No raw card numbers, CVVs, PINs, or UPI credentials are ever stored.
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

TAX_PRICING_MODES = ("exclusive", "inclusive")
TAX_ROUNDING_MODES = ("half_up", "half_even")

BILL_SCOPES = ("single_order", "guest_session", "table_consolidated")
BILL_STATUSES = ("draft", "finalized", "partially_paid", "paid", "voided")

ADJUSTMENT_TYPES = (
    "item_discount",
    "bill_discount",
    "manual_adjustment",
    "post_dispatch_cancellation",
    "service_charge_override",
)
ADJUSTMENT_SCOPES = ("item", "bill")
ADJUSTMENT_CALC_MODES = ("fixed", "percent")

SPLIT_MODES = ("equal", "item", "quantity", "custom")
SPLIT_STATUSES = ("pending", "partially_paid", "paid", "cancelled")

PAYMENT_PROVIDERS = ("none", "sandbox")
PAYMENT_METHODS = ("upi", "card", "cash", "digital_other")
DIGITAL_PAYMENT_METHODS = ("upi", "card", "digital_other")

PAYMENT_INTENT_STATUSES = (
    "created",
    "pending",
    "requires_action",
    "processing",
    "succeeded",
    "failed",
    "expired",
    "cancelled",
    "partially_refunded",
    "refunded",
)
PAYMENT_TXN_STATUSES = ("succeeded", "failed", "partially_refunded", "refunded")
VERIFIED_BY_TYPES = ("webhook", "provider_poll", "staff_cash")

TIP_STATUSES = ("recorded", "adjusted", "refunded")

REFUND_TYPES = ("full", "partial")
REFUND_METHODS = ("provider", "cash")
REFUND_STATUSES = (
    "requested",
    "approved",
    "processing",
    "succeeded",
    "rejected",
    "failed",
)

RECEIPT_TYPES = ("partial_payment", "paid_final", "refund_note", "correction")

LEDGER_ENTRY_TYPES = (
    "bill_finalized",
    "payment_cash",
    "payment_digital",
    "tip_collected",
    "refund_issued",
    "adjustment",
    "reconciliation",
)
LEDGER_ACCOUNTS = (
    "asset:cash_on_hand",
    "asset:gateway_clearing",
    "asset:accounts_receivable",
    "revenue:food_beverage",
    "revenue:service_charge",
    "contra:discounts",
    "liability:tax_payable",
    "liability:tips_payable",
    "contra:refunds",
    "adjustment:rounding",
    "adjustment:reconciliation",
)

RECONCILIATION_SOURCES = ("provider", "cash_drawer", "ledger_balance")
RECONCILIATION_STATUSES = ("matched", "discrepancy", "resolved")
WEBHOOK_STATUSES = ("processed", "duplicate", "rejected", "ignored")


class BillSequence(Base):
    """Per-branch monotonic counters for human-readable bill and receipt numbers."""

    __tablename__ = "bill_sequences"
    __table_args__ = (
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_bill_sequences_branch_org",
            ondelete="RESTRICT",
        ),
        CheckConstraint("last_bill_value >= 0", name="bill_val_nonneg"),
        CheckConstraint("last_receipt_value >= 0", name="receipt_val_nonneg"),
    )

    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    last_bill_value: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    last_receipt_value: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class TaxCategory(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Configurable item tax classification (linked via menu_items.tax_reference_code)."""

    __tablename__ = "tax_categories"
    __table_args__ = (
        UniqueConstraint("branch_id", "code", name="uq_tax_categories_branch_code"),
        UniqueConstraint("id", "organization_id", "branch_id", name="uq_tax_cat_id_org_br"),
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_tax_categories_branch_org",
            ondelete="RESTRICT",
        ),
        CheckConstraint("char_length(btrim(code)) > 0", name="code_nonempty"),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    description: Mapped[str | None] = mapped_column(String(300), nullable=True)
    is_exempt: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_zero_rated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )


class TaxPolicy(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Branch-scoped tax policy container (versions live in immutable `tax_policy_versions`)."""

    __tablename__ = "tax_policies"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", "branch_id", name="uq_tax_pol_id_org_br"),
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_tax_policies_branch_org",
            ondelete="RESTRICT",
        ),
        CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        CheckConstraint(f"pricing_mode IN {TAX_PRICING_MODES!r}", name="pricing_mode_valid"),
        CheckConstraint(f"rounding_mode IN {TAX_ROUNDING_MODES!r}", name="rounding_mode_valid"),
        CheckConstraint("char_length(btrim(name)) > 0", name="name_nonempty"),
        Index("ix_tax_policies_org_br_active", "organization_id", "branch_id", "is_active"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(String(140), nullable=False)
    jurisdiction_code: Mapped[str] = mapped_column(String(32), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    tax_registration_number: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pricing_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="exclusive", server_default=text("'exclusive'")
    )
    rounding_mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="half_up", server_default=text("'half_up'")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class TaxPolicyVersion(Base, UUIDPrimaryKeyMixin):
    """Immutable versioned tax, service-charge, and tip-suggestion rules (append-only)."""

    __tablename__ = "tax_policy_versions"
    __table_args__ = (
        UniqueConstraint("tax_policy_id", "version_number", name="uq_tax_pol_ver_num"),
        UniqueConstraint("id", "organization_id", "branch_id", name="uq_tax_pol_ver_id_org_br"),
        ForeignKeyConstraint(
            ["tax_policy_id", "organization_id", "branch_id"],
            ["tax_policies.id", "tax_policies.organization_id", "tax_policies.branch_id"],
            name="fk_tax_pol_ver_policy_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint("version_number >= 1", name="version_pos"),
        CheckConstraint(
            "service_charge_percent >= 0 AND service_charge_percent <= 100",
            name="svc_pct_range",
        ),
        CheckConstraint(
            "effective_until IS NULL OR effective_until > effective_from",
            name="effective_window_valid",
        ),
        Index(
            "ix_tax_pol_ver_policy_effective",
            "tax_policy_id",
            "effective_from",
            "version_number",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    tax_policy_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    version_number: Mapped[int] = mapped_column(Integer, nullable=False)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    effective_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Default tax components applied when an item has no category override, e.g.
    # [{"code": "CGST", "label": "CGST", "rate_percent": "2.5000"}, ...]
    components_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    # Mapping of tax_category code -> {"is_exempt": bool, "components": [...]}
    category_overrides_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    service_charge_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    service_charge_label: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        default="Service Charge",
        server_default=text("'Service Charge'"),
    )
    service_charge_percent: Mapped[Decimal] = mapped_column(
        Numeric(7, 4), nullable=False, default=Decimal("0.0000"), server_default=text("0.0000")
    )
    tip_suggestions_percent_json: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[\"5\",\"10\",\"15\"]'::jsonb")
    )
    tip_allocation_policy: Mapped[str] = mapped_column(
        String(64),
        nullable=False,
        default="staff_pool_record_only",
        server_default=text("'staff_pool_record_only'"),
    )
    change_note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class PaymentProviderConfiguration(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Branch-level payment provider configuration (never stores raw gateway secrets)."""

    __tablename__ = "payment_provider_configurations"
    __table_args__ = (
        UniqueConstraint("branch_id", name="uq_pay_provider_cfg_branch"),
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_pay_provider_cfg_branch_org",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"provider_code IN {PAYMENT_PROVIDERS!r}", name="provider_valid"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    provider_code: Mapped[str] = mapped_column(
        String(32), nullable=False, default="none", server_default=text("'none'")
    )
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    allowed_methods_json: Mapped[list[str]] = mapped_column(
        JSONB,
        nullable=False,
        default=lambda: ["cash"],
        server_default=text("'[\"cash\"]'::jsonb"),
    )
    allow_overpayment: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    settings_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    updated_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class Bill(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Restaurant bill aggregating one or more eligible orders with immutable final snapshot."""

    __tablename__ = "bills"
    __table_args__ = (
        UniqueConstraint("branch_id", "bill_number", name="uq_bills_branch_number"),
        UniqueConstraint("branch_id", "idempotency_key", name="uq_bills_branch_idemp"),
        UniqueConstraint("bill_ref", name="uq_bills_ref"),
        UniqueConstraint("id", "organization_id", "branch_id", name="uq_bills_id_org_br"),
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_bills_branch_org",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["table_id", "organization_id", "branch_id"],
            [
                "dining_tables.id",
                "dining_tables.organization_id",
                "dining_tables.branch_id",
            ],
            name="fk_bills_table_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["tax_policy_version_id", "organization_id", "branch_id"],
            [
                "tax_policy_versions.id",
                "tax_policy_versions.organization_id",
                "tax_policy_versions.branch_id",
            ],
            name="fk_bills_tax_pol_ver_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"bill_scope IN {BILL_SCOPES!r}", name="scope_valid"),
        CheckConstraint(f"status IN {BILL_STATUSES!r}", name="status_valid"),
        CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        CheckConstraint("subtotal_amount >= 0", name="subtotal_nonneg"),
        CheckConstraint("discount_amount >= 0", name="discount_nonneg"),
        CheckConstraint("taxable_amount >= 0", name="taxable_nonneg"),
        CheckConstraint("tax_amount >= 0", name="tax_nonneg"),
        CheckConstraint("service_charge_amount >= 0", name="svc_nonneg"),
        CheckConstraint("tip_amount >= 0", name="tip_nonneg"),
        CheckConstraint("grand_total_amount >= 0", name="grand_total_nonneg"),
        CheckConstraint("paid_amount >= 0", name="paid_nonneg"),
        CheckConstraint("refunded_amount >= 0", name="refunded_nonneg"),
        CheckConstraint("refunded_amount <= paid_amount", name="refunded_le_paid"),
        CheckConstraint("outstanding_amount >= 0", name="outstanding_nonneg"),
        CheckConstraint("version >= 1", name="version_pos"),
        Index("ix_bills_org_br_status", "organization_id", "branch_id", "status"),
        Index("ix_bills_table", "table_id"),
        Index("ix_bills_guest_session", "guest_session_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    table_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    guest_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("guest_sessions.id", ondelete="RESTRICT"), nullable=True
    )
    bill_number: Mapped[str] = mapped_column(String(32), nullable=False)
    bill_ref: Mapped[str] = mapped_column(String(48), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    bill_scope: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="draft", server_default=text("'draft'")
    )
    venue_name_snapshot: Mapped[str] = mapped_column(String(160), nullable=False)
    branch_name_snapshot: Mapped[str] = mapped_column(String(160), nullable=False)
    branch_address_snapshot: Mapped[str] = mapped_column(String(300), nullable=False)
    tax_registration_snapshot: Mapped[str | None] = mapped_column(String(64), nullable=True)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    tax_policy_version_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    tax_configured: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    pricing_mode_snapshot: Mapped[str] = mapped_column(
        String(16), nullable=False, default="exclusive", server_default=text("'exclusive'")
    )
    tax_policy_snapshot: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    tax_breakdown_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    subtotal_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    taxable_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    tax_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    service_charge_enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    service_charge_label: Mapped[str | None] = mapped_column(String(80), nullable=True)
    service_charge_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    tip_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    rounding_adjustment: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    grand_total_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    paid_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    refunded_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    outstanding_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    created_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    finalized_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    finalized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    void_reason: Mapped[str | None] = mapped_column(String(400), nullable=True)


class BillOrder(Base, UUIDPrimaryKeyMixin):
    """Links orders to bills; prevents duplicate active billing of the same order."""

    __tablename__ = "bill_orders"
    __table_args__ = (
        UniqueConstraint("bill_id", "order_id", name="uq_bill_orders_pair"),
        ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_bill_orders_bill_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["order_id", "organization_id", "branch_id"],
            ["orders.id", "orders.organization_id", "orders.branch_id"],
            name="fk_bill_orders_order_org_br",
            ondelete="RESTRICT",
        ),
        Index(
            "uq_bill_orders_active_order",
            "order_id",
            unique=True,
            postgresql_where=text("is_active = true"),
        ),
        Index("ix_bill_orders_bill", "bill_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class BillLineItem(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Immutable snapshot of billed item quantities, pricing, discount, and taxes."""

    __tablename__ = "bill_line_items"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", "branch_id", name="uq_bill_li_id_org_br"),
        ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_bill_li_bill_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["order_id", "organization_id", "branch_id"],
            ["orders.id", "orders.organization_id", "orders.branch_id"],
            name="fk_bill_li_order_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint("unit_price >= 0", name="unit_price_nonneg"),
        CheckConstraint("quantity_billed >= 0", name="qty_billed_nonneg"),
        CheckConstraint("line_subtotal >= 0", name="subtotal_nonneg"),
        CheckConstraint("discount_amount >= 0", name="discount_nonneg"),
        CheckConstraint("taxable_amount >= 0", name="taxable_nonneg"),
        CheckConstraint("tax_amount >= 0", name="tax_nonneg"),
        CheckConstraint("line_total >= 0", name="total_nonneg"),
        Index("ix_bill_li_bill", "bill_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    order_item_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("order_items.id", ondelete="RESTRICT"), nullable=False
    )
    guest_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("guest_sessions.id", ondelete="RESTRICT"), nullable=True
    )
    order_number_snapshot: Mapped[str] = mapped_column(String(32), nullable=False)
    item_name_snapshot: Mapped[str] = mapped_column(String(160), nullable=False)
    variant_name_snapshot: Mapped[str | None] = mapped_column(String(80), nullable=True)
    modifier_snapshots: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    tax_category_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    tax_components_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    unit_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    quantity_ordered_snapshot: Mapped[int] = mapped_column(Integer, nullable=False)
    quantity_cancelled_pre_dispatch: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    quantity_post_dispatch_cancelled: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    quantity_billed: Mapped[int] = mapped_column(Integer, nullable=False)
    line_subtotal: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    discount_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    taxable_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    tax_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    line_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)


class BillAdjustment(Base, UUIDPrimaryKeyMixin):
    """Append-only record of discounts, manual adjustments & post-dispatch credits."""

    __tablename__ = "bill_adjustments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_bill_adj_bill_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["bill_line_item_id", "organization_id", "branch_id"],
            [
                "bill_line_items.id",
                "bill_line_items.organization_id",
                "bill_line_items.branch_id",
            ],
            name="fk_bill_adj_li_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"adjustment_type IN {ADJUSTMENT_TYPES!r}", name="type_valid"),
        CheckConstraint(f"scope IN {ADJUSTMENT_SCOPES!r}", name="scope_valid"),
        CheckConstraint(f"calc_mode IN {ADJUSTMENT_CALC_MODES!r}", name="calc_mode_valid"),
        CheckConstraint("input_value >= 0", name="input_nonneg"),
        CheckConstraint("computed_amount >= 0", name="computed_nonneg"),
        CheckConstraint("before_total >= 0 AND after_total >= 0", name="totals_nonneg"),
        Index("ix_bill_adj_bill", "bill_id", "created_at"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_line_item_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    adjustment_type: Mapped[str] = mapped_column(String(40), nullable=False)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    calc_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    input_value: Mapped[Decimal] = mapped_column(Numeric(12, 4), nullable=False)
    computed_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    before_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    after_total: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    reason: Mapped[str] = mapped_column(String(400), nullable=False)
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class BillSplit(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Split allocation on a bill (equal, item, quantity, or custom amount)."""

    __tablename__ = "bill_splits"
    __table_args__ = (
        UniqueConstraint("id", "organization_id", "branch_id", name="uq_bill_splits_id_org_br"),
        ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_bill_splits_bill_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"split_mode IN {SPLIT_MODES!r}", name="mode_valid"),
        CheckConstraint(f"status IN {SPLIT_STATUSES!r}", name="status_valid"),
        CheckConstraint("allocated_amount >= 0", name="alloc_nonneg"),
        CheckConstraint("paid_amount >= 0", name="paid_nonneg"),
        CheckConstraint("split_index >= 0", name="idx_nonneg"),
        Index("ix_bill_splits_bill", "bill_id", "split_index"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    guest_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("guest_sessions.id", ondelete="RESTRICT"), nullable=True
    )
    split_mode: Mapped[str] = mapped_column(String(24), nullable=False)
    split_index: Mapped[int] = mapped_column(Integer, nullable=False)
    label: Mapped[str] = mapped_column(String(120), nullable=False)
    allocated_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    paid_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    items_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default=text("'pending'")
    )


class PaymentIntent(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Server-created digital payment intent (NOT proof of payment until verified)."""

    __tablename__ = "payment_intents"
    __table_args__ = (
        UniqueConstraint("intent_ref", name="uq_payment_intents_ref"),
        UniqueConstraint("bill_id", "idempotency_key", name="uq_pay_intents_bill_idemp"),
        UniqueConstraint("id", "organization_id", "branch_id", name="uq_pay_intents_id_org_br"),
        ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_pay_intents_bill_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["bill_split_id", "organization_id", "branch_id"],
            ["bill_splits.id", "bill_splits.organization_id", "bill_splits.branch_id"],
            name="fk_pay_intents_split_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"provider_code IN {PAYMENT_PROVIDERS!r}", name="provider_valid"),
        CheckConstraint(f"payment_method IN {DIGITAL_PAYMENT_METHODS!r}", name="method_valid"),
        CheckConstraint(f"status IN {PAYMENT_INTENT_STATUSES!r}", name="status_valid"),
        CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        CheckConstraint("amount > 0", name="amount_pos"),
        CheckConstraint("tip_amount >= 0", name="tip_nonneg"),
        CheckConstraint("total_charge_amount = amount + tip_amount", name="total_consistent"),
        Index("ix_pay_intents_bill_status", "bill_id", "status"),
        Index("ix_pay_intents_provider_ref", "provider_code", "provider_intent_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_split_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    guest_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("guest_sessions.id", ondelete="RESTRICT"), nullable=True
    )
    intent_ref: Mapped[str] = mapped_column(String(48), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    provider_code: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_intent_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payment_method: Mapped[str] = mapped_column(String(24), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    tip_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    total_charge_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="created", server_default=text("'created'")
    )
    client_action_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(400), nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class PaymentTransaction(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Verified financial transaction record (digital webhook/poll or staff-confirmed cash)."""

    __tablename__ = "payment_transactions"
    __table_args__ = (
        UniqueConstraint("transaction_ref", name="uq_pay_txns_ref"),
        UniqueConstraint("id", "organization_id", "branch_id", name="uq_pay_txns_id_org_br"),
        ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_pay_txns_bill_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["payment_intent_id", "organization_id", "branch_id"],
            [
                "payment_intents.id",
                "payment_intents.organization_id",
                "payment_intents.branch_id",
            ],
            name="fk_pay_txns_intent_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"payment_method IN {PAYMENT_METHODS!r}", name="method_valid"),
        CheckConstraint(f"status IN {PAYMENT_TXN_STATUSES!r}", name="status_valid"),
        CheckConstraint(f"verified_by_type IN {VERIFIED_BY_TYPES!r}", name="verified_by_valid"),
        CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        CheckConstraint("amount >= 0", name="amount_nonneg"),
        CheckConstraint("tip_amount >= 0", name="tip_nonneg"),
        CheckConstraint("refunded_amount >= 0", name="refunded_nonneg"),
        CheckConstraint("total_amount = amount + tip_amount", name="total_consistent"),
        CheckConstraint("refunded_amount <= total_amount", name="refunded_le_total"),
        Index(
            "uq_pay_txns_provider_event",
            "provider_code",
            "provider_event_id",
            unique=True,
            postgresql_where=text("provider_event_id IS NOT NULL"),
        ),
        Index("ix_pay_txns_bill_status", "bill_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    payment_intent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    guest_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("guest_sessions.id", ondelete="RESTRICT"), nullable=True
    )
    transaction_ref: Mapped[str] = mapped_column(String(48), nullable=False)
    provider_code: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_transaction_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    provider_event_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payment_method: Mapped[str] = mapped_column(String(24), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    tip_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    total_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    refunded_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    verified_by_type: Mapped[str] = mapped_column(String(24), nullable=False)
    verified_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    verified_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )


class PaymentAllocation(Base, UUIDPrimaryKeyMixin):
    """Links verified payment transactions to bills and optional split shares."""

    __tablename__ = "payment_allocations"
    __table_args__ = (
        ForeignKeyConstraint(
            ["payment_transaction_id", "organization_id", "branch_id"],
            [
                "payment_transactions.id",
                "payment_transactions.organization_id",
                "payment_transactions.branch_id",
            ],
            name="fk_pay_alloc_txn_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_pay_alloc_bill_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["bill_split_id", "organization_id", "branch_id"],
            ["bill_splits.id", "bill_splits.organization_id", "bill_splits.branch_id"],
            name="fk_pay_alloc_split_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint("allocated_amount >= 0", name="alloc_nonneg"),
        CheckConstraint("tip_amount >= 0", name="tip_nonneg"),
        Index("ix_pay_alloc_bill", "bill_id"),
        Index("ix_pay_alloc_txn", "payment_transaction_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    payment_transaction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_split_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    allocated_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    tip_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class CashPayment(Base, UUIDPrimaryKeyMixin):
    """Auditable record of staff-confirmed cash collection (distinct from gateway checks)."""

    __tablename__ = "cash_payments"
    __table_args__ = (
        UniqueConstraint("payment_transaction_id", name="uq_cash_pay_txn"),
        ForeignKeyConstraint(
            ["payment_transaction_id", "organization_id", "branch_id"],
            [
                "payment_transactions.id",
                "payment_transactions.organization_id",
                "payment_transactions.branch_id",
            ],
            name="fk_cash_pay_txn_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_cash_pay_bill_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint("amount_tendered >= 0", name="tendered_nonneg"),
        CheckConstraint("amount_applied > 0", name="applied_pos"),
        CheckConstraint("tip_amount >= 0", name="tip_nonneg"),
        CheckConstraint("change_returned >= 0", name="change_nonneg"),
        CheckConstraint(
            "amount_tendered >= amount_applied + tip_amount",
            name="tendered_covers_total",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    payment_transaction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_split_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    amount_tendered: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    amount_applied: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    tip_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    change_returned: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    confirmed_by_user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False
    )
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Tip(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Optional guest tip tracked separately from venue food revenue and statutory tax."""

    __tablename__ = "tips"
    __table_args__ = (
        ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_tips_bill_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["payment_transaction_id", "organization_id", "branch_id"],
            [
                "payment_transactions.id",
                "payment_transactions.organization_id",
                "payment_transactions.branch_id",
            ],
            name="fk_tips_txn_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"status IN {TIP_STATUSES!r}", name="status_valid"),
        CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        CheckConstraint("amount >= 0", name="amount_nonneg"),
        Index("ix_tips_bill", "bill_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_split_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    payment_transaction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    guest_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("guest_sessions.id", ondelete="RESTRICT"), nullable=True
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    allocation_policy: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="recorded", server_default=text("'recorded'")
    )
    note: Mapped[str | None] = mapped_column(String(300), nullable=True)


class Refund(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Authorized full or partial refund record linked to an immutable original transaction."""

    __tablename__ = "refunds"
    __table_args__ = (
        UniqueConstraint("refund_ref", name="uq_refunds_ref"),
        UniqueConstraint("branch_id", "idempotency_key", name="uq_refunds_branch_idemp"),
        ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_refunds_bill_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["payment_transaction_id", "organization_id", "branch_id"],
            [
                "payment_transactions.id",
                "payment_transactions.organization_id",
                "payment_transactions.branch_id",
            ],
            name="fk_refunds_txn_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"refund_type IN {REFUND_TYPES!r}", name="type_valid"),
        CheckConstraint(f"method IN {REFUND_METHODS!r}", name="method_valid"),
        CheckConstraint(f"status IN {REFUND_STATUSES!r}", name="status_valid"),
        CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        CheckConstraint("amount >= 0", name="amount_nonneg"),
        CheckConstraint("tip_refund_amount >= 0", name="tip_nonneg"),
        CheckConstraint("amount + tip_refund_amount > 0", name="total_pos"),
        Index("ix_refunds_bill_status", "bill_id", "status"),
        Index("ix_refunds_txn", "payment_transaction_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    payment_transaction_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    refund_ref: Mapped[str] = mapped_column(String(48), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False)
    refund_type: Mapped[str] = mapped_column(String(16), nullable=False)
    method: Mapped[str] = mapped_column(String(16), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    tip_refund_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    reason: Mapped[str] = mapped_column(String(400), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="requested", server_default=text("'requested'")
    )
    provider_refund_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    failure_reason: Mapped[str | None] = mapped_column(String(400), nullable=True)
    requested_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    approved_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    review_note: Mapped[str | None] = mapped_column(String(400), nullable=True)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Receipt(Base, UUIDPrimaryKeyMixin):
    """Immutable append-only receipt snapshot issued only after verified payment/refund."""

    __tablename__ = "receipts"
    __table_args__ = (
        UniqueConstraint("branch_id", "receipt_number", name="uq_receipts_branch_number"),
        UniqueConstraint("receipt_ref", name="uq_receipts_ref"),
        ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_receipts_bill_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["payment_transaction_id", "organization_id", "branch_id"],
            [
                "payment_transactions.id",
                "payment_transactions.organization_id",
                "payment_transactions.branch_id",
            ],
            name="fk_receipts_txn_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"receipt_type IN {RECEIPT_TYPES!r}", name="type_valid"),
        Index("ix_receipts_bill_issued", "bill_id", "issued_at"),
        Index("ix_receipts_guest", "guest_session_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    bill_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    payment_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    guest_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("guest_sessions.id", ondelete="RESTRICT"), nullable=True
    )
    receipt_number: Mapped[str] = mapped_column(String(32), nullable=False)
    receipt_ref: Mapped[str] = mapped_column(String(48), nullable=False)
    receipt_type: Mapped[str] = mapped_column(String(24), nullable=False)
    supersedes_receipt_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("receipts.id", ondelete="RESTRICT"), nullable=True
    )
    snapshot_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    issued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class FinancialLedgerEntry(Base, UUIDPrimaryKeyMixin):
    """Append-only double-entry ledger line (SUM(debit) == SUM(credit) per entry_group_id)."""

    __tablename__ = "financial_ledger_entries"
    __table_args__ = (
        UniqueConstraint("branch_id", "idempotency_key", name="uq_ledger_branch_idemp"),
        ForeignKeyConstraint(
            ["bill_id", "organization_id", "branch_id"],
            ["bills.id", "bills.organization_id", "bills.branch_id"],
            name="fk_ledger_bill_org_br",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["payment_transaction_id", "organization_id", "branch_id"],
            [
                "payment_transactions.id",
                "payment_transactions.organization_id",
                "payment_transactions.branch_id",
            ],
            name="fk_ledger_txn_org_br",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"entry_type IN {LEDGER_ENTRY_TYPES!r}", name="type_valid"),
        CheckConstraint(f"account_code IN {LEDGER_ACCOUNTS!r}", name="account_valid"),
        CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        CheckConstraint("debit_amount >= 0 AND credit_amount >= 0", name="amounts_nonneg"),
        CheckConstraint(
            "(debit_amount > 0 AND credit_amount = 0) "
            "OR (credit_amount > 0 AND debit_amount = 0)",
            name="single_sided_entry",
        ),
        Index("ix_ledger_org_br_created", "organization_id", "branch_id", "created_at"),
        Index("ix_ledger_group", "entry_group_id"),
        Index("ix_ledger_bill", "bill_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    entry_group_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(160), nullable=False)
    bill_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    payment_transaction_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    refund_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("refunds.id", ondelete="RESTRICT"), nullable=True
    )
    entry_type: Mapped[str] = mapped_column(String(32), nullable=False)
    account_code: Mapped[str] = mapped_column(String(48), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    debit_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    credit_amount: Mapped[Decimal] = mapped_column(
        Numeric(12, 2), nullable=False, default=Decimal("0.00"), server_default=text("0.00")
    )
    description: Mapped[str] = mapped_column(String(300), nullable=False)
    actor_type: Mapped[str] = mapped_column(String(24), nullable=False)
    actor_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    entry_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ReconciliationRecord(Base, UUIDPrimaryKeyMixin, TimestampMixin):
    """Tracks provider/cash drawer/ledger reconciliation results for a branch period."""

    __tablename__ = "reconciliation_records"
    __table_args__ = (
        ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_recon_branch_org",
            ondelete="RESTRICT",
        ),
        CheckConstraint(f"source_type IN {RECONCILIATION_SOURCES!r}", name="source_valid"),
        CheckConstraint(f"status IN {RECONCILIATION_STATUSES!r}", name="status_valid"),
        CheckConstraint("currency_code ~ '^[A-Z]{3}$'", name="currency_iso3"),
        CheckConstraint("period_end >= period_start", name="period_valid"),
        Index("ix_recon_org_br_period", "organization_id", "branch_id", "period_end"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    branch_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    currency_code: Mapped[str] = mapped_column(String(3), nullable=False)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expected_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    actual_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    difference_amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    notes: Mapped[str | None] = mapped_column(String(400), nullable=True)
    checked_by_user_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class PaymentWebhookEvent(Base, UUIDPrimaryKeyMixin):
    """Immutable deduplication and audit log of incoming payment provider webhooks."""

    __tablename__ = "payment_webhook_events"
    __table_args__ = (
        CheckConstraint(f"processing_status IN {WEBHOOK_STATUSES!r}", name="status_valid"),
        CheckConstraint("char_length(payload_sha256) = 64", name="sha256_len"),
        Index("ix_pay_webhook_provider_event", "provider_code", "provider_event_id"),
    )

    provider_code: Mapped[str] = mapped_column(String(32), nullable=False)
    provider_event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    signature_valid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    payload_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    processing_status: Mapped[str] = mapped_column(String(24), nullable=False)
    error_message: Mapped[str | None] = mapped_column(String(400), nullable=True)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
