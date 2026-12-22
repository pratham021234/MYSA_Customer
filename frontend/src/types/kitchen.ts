export type StationType =
  | "main"
  | "pizza"
  | "beverage"
  | "dessert"
  | "grill"
  | "bar"
  | "cold"
  | "custom";

export interface KitchenStationResponse {
  id: string;
  organization_id: string;
  branch_id: string;
  code: string;
  name: string;
  station_type: StationType;
  is_default_fallback: boolean;
  is_active: boolean;
  display_order: number;
  created_at: string;
  updated_at: string;
}

export interface KitchenAssignmentResponse {
  id: string;
  organization_id: string;
  branch_id: string;
  station_id: string;
  menu_category_id: string | null;
  menu_item_id: string | null;
  created_at: string;
  updated_at: string;
}

export interface KitchenTicketItemResponse {
  id: string;
  ticket_id: string;
  order_item_id: string;
  item_name_snapshot: string;
  variant_name_snapshot: string | null;
  modifier_snapshots: Array<{ group_name: string; option_name: string; price_adjustment: string }>;
  dietary_labels_snapshot: string[];
  allergen_status_snapshot: string;
  allergen_codes_snapshot: string[];
  item_note_snapshot: string | null;
  quantity_dispatched: number;
  quantity_queued: number;
  quantity_preparing: number;
  quantity_ready: number;
  quantity_completed: number;
  post_dispatch_cancelled_qty: number;
  status: string;
  delay_reported: boolean;
  delay_note: string | null;
  operational_note: string | null;
  started_at: string | null;
  ready_at: string | null;
  completed_at: string | null;
}

export interface KitchenTicketResponse {
  id: string;
  organization_id: string;
  branch_id: string;
  order_id: string;
  station_id: string;
  ticket_number: string;
  order_number_snapshot: string;
  table_label_snapshot: string | null;
  station_code_snapshot: string;
  station_name_snapshot: string;
  customer_note_snapshot: string | null;
  status: string;
  dispatched_at: string;
  items: KitchenTicketItemResponse[];
}

export interface StaffOrderItemResponse {
  id: string;
  item_ref: string;
  item_name_snapshot: string;
  variant_name_snapshot: string | null;
  modifier_snapshots: Array<{ group_name: string; option_name: string; price_adjustment: string }>;
  dietary_labels_snapshot: string[];
  allergen_status_snapshot: string;
  allergen_codes_snapshot: string[];
  unit_price: string;
  quantity_ordered: number;
  quantity_cancelled: number;
  quantity_dispatched: number;
  quantity_post_dispatch_cancelled: number;
  quantity_prepared: number;
  line_subtotal: string;
  status: string;
  item_note: string | null;
}

export interface StaffOrderEventSummary {
  id: string;
  event_type: string;
  previous_state: string | null;
  new_state: string | null;
  actor_type: string;
  reason: string | null;
  created_at: string;
}

export interface StaffOrderCancellationSummary {
  id: string;
  order_item_id: string;
  cancellation_type: string;
  status: string;
  quantity_requested: number;
  quantity_approved: number;
  reason: string | null;
  related_dispatch_state: string;
  financial_adjustment_amount: string;
  requested_at: string;
  reviewed_at: string | null;
  review_note: string | null;
}

export interface StaffOrderResponse {
  id: string;
  organization_id: string;
  branch_id: string;
  table_id: string | null;
  table_label: string | null;
  order_number: string;
  order_ref: string;
  status: string;
  menu_version_number: number;
  currency_code: string;
  subtotal_amount: string;
  tax_amount: string;
  tax_configured: boolean;
  total_amount: string;
  customer_note: string | null;
  submitted_at: string;
  confirmed_at: string | null;
  cancellation_deadline_at: string | null;
  version: number;
  pending_cancellation_count: number;
  items: StaffOrderItemResponse[];
  events: StaffOrderEventSummary[];
  cancellations: StaffOrderCancellationSummary[];
}
