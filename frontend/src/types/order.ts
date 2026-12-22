export interface CartLineDraft {
  cart_line_id: string;
  item_ref: string;
  item_name: string;
  variant_ref: string | null;
  variant_name: string | null;
  modifier_option_refs: string[];
  modifier_labels: string[];
  unit_price_cents: number;
  currency_code: string;
  quantity: number;
  note: string;
}

export interface ValidatedModifierSnapshot {
  group_name: string;
  option_name: string;
  price_adjustment: string;
}

export interface ValidatedCartLine {
  item_ref: string;
  item_name: string;
  variant_ref: string | null;
  variant_name: string | null;
  modifiers: ValidatedModifierSnapshot[];
  unit_price: string;
  quantity: number;
  line_subtotal: string;
  note: string | null;
  branch_override_applied: boolean;
}

export interface CartValidateResponse {
  menu_version_number: number;
  currency_code: string;
  lines: ValidatedCartLine[];
  subtotal_amount: string;
  tax_amount: string;
  tax_configured: boolean;
  tax_disclosure: string;
  total_amount: string;
}

export interface PublicCancellationRecord {
  cancellation_type: string;
  status: string;
  quantity_requested: number;
  quantity_approved: number;
  reason: string | null;
  financial_adjustment_amount: string;
  requested_at: string;
  reviewed_at: string | null;
  review_note: string | null;
}

export interface PublicOrderItemResponse {
  item_ref: string;
  item_name: string;
  variant_name: string | null;
  modifiers: ValidatedModifierSnapshot[];
  dietary_labels: string[];
  allergen_status: string;
  allergen_codes: string[];
  unit_price: string;
  quantity_ordered: number;
  quantity_cancelled: number;
  quantity_dispatched: number;
  quantity_cancellable: number;
  line_subtotal: string;
  status: string;
  item_note: string | null;
  cancellation_deadline_at: string | null;
  cancellations: PublicCancellationRecord[];
}

export interface PublicOrderResponse {
  order_ref: string;
  order_number: string;
  status: string;
  menu_version_number: number;
  currency_code: string;
  subtotal_amount: string;
  tax_amount: string;
  tax_configured: boolean;
  tax_disclosure: string;
  total_amount: string;
  customer_note: string | null;
  table_label: string | null;
  submitted_at: string;
  confirmed_at: string | null;
  cancellation_deadline_at: string | null;
  server_now: string;
  items: PublicOrderItemResponse[];
}
