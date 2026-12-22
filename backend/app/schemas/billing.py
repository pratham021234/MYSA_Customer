"""Strict Pydantic v2 schemas for WHITE billing, tax engine, payments, splits & ledger."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Tax Configuration ---


class TaxComponentInput(StrictModel):
    code: str = Field(..., min_length=1, max_length=32)
    label: str = Field(..., min_length=1, max_length=64)
    rate_percent: str = Field(..., description="Exact decimal percentage string, e.g. '2.5000'")


class TaxCategoryCreateRequest(StrictModel):
    code: str = Field(..., min_length=1, max_length=64)
    name: str = Field(..., min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=300)
    is_exempt: bool = False
    is_zero_rated: bool = False


class TaxCategoryResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    description: str | None
    is_exempt: bool
    is_zero_rated: bool
    is_active: bool


class CategoryTaxOverrideInput(StrictModel):
    is_exempt: bool = False
    is_zero_rated: bool = False
    components: list[TaxComponentInput] = Field(default_factory=list)


class TaxPolicyCreateRequest(StrictModel):
    name: str = Field(..., min_length=1, max_length=140)
    jurisdiction_code: str = Field(..., min_length=2, max_length=32)
    currency_code: str = Field(..., min_length=3, max_length=3)
    tax_registration_number: str | None = Field(default=None, max_length=64)
    pricing_mode: Literal["exclusive", "inclusive"] = "exclusive"
    rounding_mode: Literal["half_up", "half_even"] = "half_up"
    effective_from: datetime | None = None
    effective_until: datetime | None = None
    components: list[TaxComponentInput] = Field(default_factory=list)
    category_overrides: dict[str, CategoryTaxOverrideInput] = Field(default_factory=dict)
    service_charge_enabled: bool = False
    service_charge_label: str = Field(default="Service Charge", max_length=80)
    service_charge_percent: str = Field(default="0.0000")
    tip_suggestions_percent: list[str] = Field(default_factory=lambda: ["5", "10", "15"])
    tip_allocation_policy: str = Field(default="staff_pool_record_only", max_length=64)
    change_note: str | None = Field(default=None, max_length=300)


class TaxPolicyVersionCreateRequest(StrictModel):
    effective_from: datetime | None = None
    effective_until: datetime | None = None
    components: list[TaxComponentInput] = Field(default_factory=list)
    category_overrides: dict[str, CategoryTaxOverrideInput] = Field(default_factory=dict)
    service_charge_enabled: bool = False
    service_charge_label: str = Field(default="Service Charge", max_length=80)
    service_charge_percent: str = Field(default="0.0000")
    tip_suggestions_percent: list[str] = Field(default_factory=lambda: ["5", "10", "15"])
    tip_allocation_policy: str = Field(default="staff_pool_record_only", max_length=64)
    change_note: str | None = Field(default=None, max_length=300)


class TaxPolicyVersionResponse(BaseModel):
    id: uuid.UUID
    version_number: int
    effective_from: datetime
    effective_until: datetime | None
    components: list[dict[str, Any]]
    category_overrides: dict[str, Any]
    service_charge_enabled: bool
    service_charge_label: str
    service_charge_percent: str
    tip_suggestions_percent: list[str]
    tip_allocation_policy: str
    change_note: str | None
    created_at: datetime


class TaxPolicyResponse(BaseModel):
    id: uuid.UUID
    name: str
    jurisdiction_code: str
    currency_code: str
    tax_registration_number: str | None
    pricing_mode: str
    rounding_mode: str
    is_active: bool
    versions: list[TaxPolicyVersionResponse]


# --- Provider Configuration ---


class PaymentProviderConfigUpdateRequest(StrictModel):
    provider_code: Literal["none", "sandbox"]
    enabled: bool = False
    allowed_methods: list[Literal["upi", "card", "cash", "digital_other"]] = Field(
        default_factory=lambda: ["cash"]
    )
    allow_overpayment: bool = False


class PaymentProviderConfigResponse(BaseModel):
    provider_code: str
    environment_provider_code: str
    environment_configured: bool
    enabled: bool
    allowed_methods: list[str]
    allow_overpayment: bool


# --- Bills, Line Items, Adjustments, Splits ---


class BillGenerateRequest(StrictModel):
    bill_scope: Literal["single_order", "guest_session", "table_consolidated"]
    order_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=50)
    idempotency_key: str = Field(..., min_length=4, max_length=128)


class BillVoidRequest(StrictModel):
    reason: str = Field(..., min_length=3, max_length=400)


class BillAdjustmentCreateRequest(StrictModel):
    adjustment_type: Literal[
        "item_discount",
        "bill_discount",
        "manual_adjustment",
        "service_charge_override",
    ]
    scope: Literal["item", "bill"] = "bill"
    bill_line_item_id: uuid.UUID | None = None
    calc_mode: Literal["fixed", "percent"] = "fixed"
    input_value: str = Field(..., description="Exact decimal string (amount or percentage)")
    reason: str = Field(..., min_length=3, max_length=400)


class SplitCustomEntry(StrictModel):
    label: str = Field(..., min_length=1, max_length=120)
    amount: str
    guest_session_id: uuid.UUID | None = None


class SplitItemEntry(StrictModel):
    bill_line_item_id: uuid.UUID
    quantity: int = Field(..., ge=1)


class SplitByItemsGroup(StrictModel):
    label: str = Field(..., min_length=1, max_length=120)
    guest_session_id: uuid.UUID | None = None
    items: list[SplitItemEntry] = Field(..., min_length=1)


class BillSplitCreateRequest(StrictModel):
    split_mode: Literal["equal", "item", "quantity", "custom"]
    equal_parts: int | None = Field(default=None, ge=2, le=50)
    custom_splits: list[SplitCustomEntry] | None = None
    item_splits: list[SplitByItemsGroup] | None = None


class BillLineItemResponse(BaseModel):
    id: uuid.UUID
    order_id: uuid.UUID
    order_number_snapshot: str
    item_name_snapshot: str
    variant_name_snapshot: str | None
    modifier_snapshots: list[dict[str, Any]]
    tax_category_code: str | None
    tax_components: list[dict[str, Any]]
    unit_price: str
    quantity_ordered_snapshot: int
    quantity_cancelled_pre_dispatch: int
    quantity_post_dispatch_cancelled: int
    quantity_billed: int
    line_subtotal: str
    discount_amount: str
    taxable_amount: str
    tax_amount: str
    line_total: str


class BillAdjustmentResponse(BaseModel):
    id: uuid.UUID
    adjustment_type: str
    scope: str
    bill_line_item_id: uuid.UUID | None
    calc_mode: str
    input_value: str
    computed_amount: str
    before_total: str
    after_total: str
    reason: str
    created_at: datetime


class BillSplitResponse(BaseModel):
    id: uuid.UUID
    split_mode: str
    split_index: int
    label: str
    allocated_amount: str
    paid_amount: str
    remaining_amount: str
    status: str
    items: list[dict[str, Any]]


class BillResponse(BaseModel):
    id: uuid.UUID
    bill_number: str
    bill_ref: str
    bill_scope: str
    status: str
    table_id: uuid.UUID | None
    guest_session_id: uuid.UUID | None
    order_ids: list[uuid.UUID]
    venue_name_snapshot: str
    branch_name_snapshot: str
    branch_address_snapshot: str
    tax_registration_snapshot: str | None
    currency_code: str
    tax_configured: bool
    tax_policy_version_id: uuid.UUID | None
    pricing_mode_snapshot: str
    tax_breakdown: list[dict[str, Any]]
    subtotal_amount: str
    discount_amount: str
    taxable_amount: str
    tax_amount: str
    service_charge_enabled: bool
    service_charge_label: str | None
    service_charge_amount: str
    tip_amount: str
    rounding_adjustment: str
    grand_total_amount: str
    paid_amount: str
    refunded_amount: str
    outstanding_amount: str
    tip_suggestions_percent: list[str]
    version: int
    finalized_at: datetime | None
    paid_at: datetime | None
    voided_at: datetime | None
    void_reason: str | None
    created_at: datetime
    lines: list[BillLineItemResponse]
    adjustments: list[BillAdjustmentResponse]
    splits: list[BillSplitResponse]


# --- Public Guest Bill (Stripped of other guests' private payment details) ---


class PublicBillResponse(BaseModel):
    bill_ref: str
    bill_number: str
    bill_scope: str
    status: str
    venue_name_snapshot: str
    branch_name_snapshot: str
    branch_address_snapshot: str
    tax_registration_snapshot: str | None
    currency_code: str
    tax_configured: bool
    pricing_mode_snapshot: str
    tax_breakdown: list[dict[str, Any]]
    subtotal_amount: str
    discount_amount: str
    taxable_amount: str
    tax_amount: str
    service_charge_enabled: bool
    service_charge_label: str | None
    service_charge_amount: str
    tip_amount: str
    grand_total_amount: str
    paid_amount: str
    outstanding_amount: str
    tip_suggestions_percent: list[str]
    payment_provider_code: str
    digital_payments_available: bool
    allowed_methods: list[str]
    finalized_at: datetime | None
    paid_at: datetime | None
    lines: list[BillLineItemResponse]
    splits: list[BillSplitResponse]


# --- Payments, Cash, Refunds, Receipts, Ledger, Reconciliation, Overview ---


class GuestPaymentIntentCreateRequest(StrictModel):
    payment_method: Literal["upi", "card", "digital_other"]
    bill_split_id: uuid.UUID | None = None
    amount: str | None = Field(default=None, description="Optional partial amount string")
    tip_amount: str = Field(default="0.00")
    idempotency_key: str = Field(..., min_length=4, max_length=128)


class PaymentIntentResponse(BaseModel):
    id: uuid.UUID
    intent_ref: str
    bill_id: uuid.UUID
    bill_ref: str
    bill_split_id: uuid.UUID | None
    provider_code: str
    provider_intent_id: str | None
    payment_method: str
    currency_code: str
    amount: str
    tip_amount: str
    total_charge_amount: str
    status: str
    client_action_url: str | None
    failure_reason: str | None
    expires_at: datetime
    created_at: datetime


class CashPaymentCreateRequest(StrictModel):
    bill_split_id: uuid.UUID | None = None
    amount_applied: str
    amount_tendered: str
    tip_amount: str = Field(default="0.00")
    note: str | None = Field(default=None, max_length=300)
    idempotency_key: str = Field(..., min_length=4, max_length=128)


class PaymentTransactionResponse(BaseModel):
    id: uuid.UUID
    transaction_ref: str
    bill_id: uuid.UUID
    payment_intent_id: uuid.UUID | None
    provider_code: str
    provider_transaction_id: str | None
    payment_method: str
    currency_code: str
    amount: str
    tip_amount: str
    total_amount: str
    refunded_amount: str
    status: str
    verified_by_type: str
    verified_at: datetime
    created_at: datetime


class RefundCreateRequest(StrictModel):
    payment_transaction_id: uuid.UUID
    refund_type: Literal["full", "partial"]
    method: Literal["provider", "cash"]
    amount: str
    tip_refund_amount: str = Field(default="0.00")
    reason: str = Field(..., min_length=3, max_length=400)
    idempotency_key: str = Field(..., min_length=4, max_length=128)


class RefundReviewRequest(StrictModel):
    decision: Literal["approve", "reject"]
    review_note: str | None = Field(default=None, max_length=400)


class RefundResponse(BaseModel):
    id: uuid.UUID
    refund_ref: str
    bill_id: uuid.UUID
    payment_transaction_id: uuid.UUID
    refund_type: str
    method: str
    currency_code: str
    amount: str
    tip_refund_amount: str
    reason: str
    status: str
    provider_refund_id: str | None
    failure_reason: str | None
    review_note: str | None
    processed_at: datetime | None
    created_at: datetime


class ReceiptResponse(BaseModel):
    id: uuid.UUID
    receipt_number: str
    receipt_ref: str
    bill_id: uuid.UUID
    payment_transaction_id: uuid.UUID | None
    receipt_type: str
    snapshot_json: dict[str, Any]
    issued_at: datetime


class LedgerEntryResponse(BaseModel):
    id: uuid.UUID
    entry_group_id: uuid.UUID
    bill_id: uuid.UUID | None
    payment_transaction_id: uuid.UUID | None
    refund_id: uuid.UUID | None
    entry_type: str
    account_code: str
    currency_code: str
    debit_amount: str
    credit_amount: str
    description: str
    actor_type: str
    entry_metadata: dict[str, Any]
    created_at: datetime


class ReconciliationCreateRequest(StrictModel):
    source_type: Literal["provider", "cash_drawer", "ledger_balance"]
    period_start: datetime
    period_end: datetime
    actual_amount: str
    notes: str | None = Field(default=None, max_length=400)


class ReconciliationResponse(BaseModel):
    id: uuid.UUID
    source_type: str
    currency_code: str
    period_start: datetime
    period_end: datetime
    expected_amount: str
    actual_amount: str
    difference_amount: str
    status: str
    notes: str | None
    created_at: datetime


class FinancialOverviewResponse(BaseModel):
    currency_code: str
    ordered_revenue_not_billed: str
    gross_billed_amount: str
    discounts_total: str
    tax_collected: str
    service_charge_total: str
    tips_collected: str
    cash_collected: str
    digital_collected: str
    refunds_total: str
    outstanding_balances: str
    net_collected_amount: str
    payment_method_breakdown: dict[str, str]
    bills_count_by_status: dict[str, int]
    reconciliation_status_counts: dict[str, int]
    ledger_total_debits: str
    ledger_total_credits: str
    ledger_balanced: bool


class SandboxWebhookSimulateRequest(StrictModel):
    provider_intent_id: str
    event_type: Literal["payment.succeeded", "payment.failed", "payment.expired"] = (
        "payment.succeeded"
    )
    failure_reason: str | None = None
    event_id: str | None = None
