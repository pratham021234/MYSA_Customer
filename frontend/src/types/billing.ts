export interface TaxCategoryResponse {
  id: string;
  code: string;
  name: string;
  description: string | null;
  is_exempt: boolean;
  is_zero_rated: boolean;
  is_active: boolean;
}

export interface TaxComponentInput {
  code: string;
  label: string;
  rate_percent: string;
}

export interface TaxPolicyVersionResponse {
  id: string;
  version_number: number;
  effective_from: string;
  effective_until: string | null;
  components: Array<{ code: string; label: string; rate_percent: string }>;
  category_overrides: Record<string, unknown>;
  service_charge_enabled: boolean;
  service_charge_label: string;
  service_charge_percent: string;
  tip_suggestions_percent: string[];
  tip_allocation_policy: string;
  change_note: string | null;
  created_at: string;
}

export interface TaxPolicyResponse {
  id: string;
  name: string;
  jurisdiction_code: string;
  currency_code: string;
  tax_registration_number: string | null;
  pricing_mode: "exclusive" | "inclusive";
  rounding_mode: "half_up" | "half_even";
  is_active: boolean;
  versions: TaxPolicyVersionResponse[];
}

export interface TaxBreakdownItem {
  code: string;
  label: string;
  rate_percent: string;
  taxable_amount: string;
  tax_amount: string;
}

export interface BillLineItemResponse {
  id: string;
  order_id: string;
  order_number_snapshot: string;
  item_name_snapshot: string;
  variant_name_snapshot: string | null;
  modifier_snapshots: Array<Record<string, unknown>>;
  tax_category_code: string | null;
  tax_components: TaxBreakdownItem[];
  unit_price: string;
  quantity_ordered_snapshot: number;
  quantity_cancelled_pre_dispatch: number;
  quantity_post_dispatch_cancelled: number;
  quantity_billed: number;
  line_subtotal: string;
  discount_amount: string;
  taxable_amount: string;
  tax_amount: string;
  line_total: string;
}

export interface BillAdjustmentResponse {
  id: string;
  adjustment_type: string;
  scope: string;
  bill_line_item_id: string | null;
  calc_mode: string;
  input_value: string;
  computed_amount: string;
  before_total: string;
  after_total: string;
  reason: string;
  created_at: string;
}

export interface BillSplitResponse {
  id: string;
  split_mode: string;
  split_index: number;
  label: string;
  allocated_amount: string;
  paid_amount: string;
  remaining_amount: string;
  status: string;
  items: Array<Record<string, unknown>>;
}

export interface BillResponse {
  id: string;
  bill_number: string;
  bill_ref: string;
  bill_scope: "single_order" | "guest_session" | "table_consolidated";
  status: "draft" | "finalized" | "partially_paid" | "paid" | "voided";
  table_id: string | null;
  guest_session_id: string | null;
  order_ids: string[];
  venue_name_snapshot: string;
  branch_name_snapshot: string;
  branch_address_snapshot: string;
  tax_registration_snapshot: string | null;
  currency_code: string;
  tax_configured: boolean;
  tax_policy_version_id: string | null;
  pricing_mode_snapshot: string;
  tax_breakdown: TaxBreakdownItem[];
  subtotal_amount: string;
  discount_amount: string;
  taxable_amount: string;
  tax_amount: string;
  service_charge_enabled: boolean;
  service_charge_label: string | null;
  service_charge_amount: string;
  tip_amount: string;
  rounding_adjustment: string;
  grand_total_amount: string;
  paid_amount: string;
  refunded_amount: string;
  outstanding_amount: string;
  tip_suggestions_percent: string[];
  version: number;
  finalized_at: string | null;
  paid_at: string | null;
  voided_at: string | null;
  void_reason: string | null;
  created_at: string;
  lines: BillLineItemResponse[];
  adjustments: BillAdjustmentResponse[];
  splits: BillSplitResponse[];
}

export interface PublicBillResponse {
  bill_ref: string;
  bill_number: string;
  bill_scope: string;
  status: string;
  venue_name_snapshot: string;
  branch_name_snapshot: string;
  branch_address_snapshot: string;
  tax_registration_snapshot: string | null;
  currency_code: string;
  tax_configured: boolean;
  pricing_mode_snapshot: string;
  tax_breakdown: TaxBreakdownItem[];
  subtotal_amount: string;
  discount_amount: string;
  taxable_amount: string;
  tax_amount: string;
  service_charge_enabled: boolean;
  service_charge_label: string | null;
  service_charge_amount: string;
  tip_amount: string;
  grand_total_amount: string;
  paid_amount: string;
  outstanding_amount: string;
  tip_suggestions_percent: string[];
  payment_provider_code: string;
  digital_payments_available: boolean;
  allowed_methods: string[];
  finalized_at: string | null;
  paid_at: string | null;
  lines: BillLineItemResponse[];
  splits: BillSplitResponse[];
}

export interface PaymentIntentResponse {
  id: string;
  intent_ref: string;
  bill_id: string;
  bill_ref: string;
  bill_split_id: string | null;
  provider_code: string;
  provider_intent_id: string | null;
  payment_method: string;
  currency_code: string;
  amount: string;
  tip_amount: string;
  total_charge_amount: string;
  status: string;
  client_action_url: string | null;
  failure_reason: string | null;
  expires_at: string;
  created_at: string;
}

export interface PaymentTransactionResponse {
  id: string;
  transaction_ref: string;
  bill_id: string;
  payment_intent_id: string | null;
  provider_code: string;
  provider_transaction_id: string | null;
  payment_method: string;
  currency_code: string;
  amount: string;
  tip_amount: string;
  total_amount: string;
  refunded_amount: string;
  status: string;
  verified_by_type: string;
  verified_at: string;
  created_at: string;
}

export interface RefundResponse {
  id: string;
  refund_ref: string;
  bill_id: string;
  payment_transaction_id: string;
  refund_type: string;
  method: string;
  currency_code: string;
  amount: string;
  tip_refund_amount: string;
  reason: string;
  status: string;
  provider_refund_id: string | null;
  failure_reason: string | null;
  review_note: string | null;
  processed_at: string | null;
  created_at: string;
}

export interface ReceiptResponse {
  id: string;
  receipt_number: string;
  receipt_ref: string;
  bill_id: string;
  payment_transaction_id: string | null;
  receipt_type: string;
  snapshot_json: Record<string, unknown>;
  issued_at: string;
}

export interface LedgerEntryResponse {
  id: string;
  entry_group_id: string;
  bill_id: string | null;
  payment_transaction_id: string | null;
  refund_id: string | null;
  entry_type: string;
  account_code: string;
  currency_code: string;
  debit_amount: string;
  credit_amount: string;
  description: string;
  actor_type: string;
  entry_metadata: Record<string, unknown>;
  created_at: string;
}

export interface ReconciliationResponse {
  id: string;
  source_type: string;
  currency_code: string;
  period_start: string;
  period_end: string;
  expected_amount: string;
  actual_amount: string;
  difference_amount: string;
  status: string;
  notes: string | null;
  created_at: string;
}

export interface FinancialOverviewResponse {
  currency_code: string;
  ordered_revenue_not_billed: string;
  gross_billed_amount: string;
  discounts_total: string;
  tax_collected: string;
  service_charge_total: string;
  tips_collected: string;
  cash_collected: string;
  digital_collected: string;
  refunds_total: string;
  outstanding_balances: string;
  net_collected_amount: string;
  payment_method_breakdown: Record<string, string>;
  bills_count_by_status: Record<string, number>;
  reconciliation_status_counts: Record<string, number>;
  ledger_total_debits: string;
  ledger_total_credits: string;
  ledger_balanced: boolean;
}
