export type TableStatus = "active" | "inactive" | "archived";
export type QrTargetType = "branch" | "table";
export type QrStatus = "active" | "inactive" | "revoked";

export interface DiningTableResponse {
  id: string;
  organization_id: string;
  branch_id: string;
  table_code: string;
  label: string;
  area_section: string | null;
  capacity: number | null;
  display_order: number;
  status: TableStatus;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface QrIdentityResponse {
  id: string;
  organization_id: string;
  branch_id: string;
  table_id: string | null;
  target_type: QrTargetType;
  label: string | null;
  token_prefix: string;
  status: QrStatus;
  expires_at: string | null;
  revoked_at: string | null;
  rotated_from_qr_id: string | null;
  last_scanned_at: string | null;
  scan_count: number;
  created_at: string;
  updated_at: string;
}

export interface QrIdentityIssuedResponse {
  qr: QrIdentityResponse;
  raw_token: string;
  public_url: string;
  qr_svg: string;
  warning: string;
}

export interface PublicVenueInfo {
  brand_name: string;
  branch_name: string;
  city: string;
  state_region: string;
  timezone: string;
  currency_code: string;
}

export interface PublicTableInfo {
  label: string;
  area_section: string | null;
}

export interface PublicQrResolveResponse {
  public_reference: string;
  expires_at: string;
  venue: PublicVenueInfo;
  table: PublicTableInfo | null;
  has_published_menu: boolean;
}

export interface PublicModifierOption {
  option_ref: string;
  name: string;
  price_adjustment: string;
  is_default: boolean;
}

export interface PublicModifierGroup {
  group_ref: string;
  name: string;
  description: string | null;
  selection_type: string;
  is_required: boolean;
  min_selections: number;
  max_selections: intLike;
  options: PublicModifierOption[];
}

type intLike = number;

export interface PublicItemVariant {
  variant_ref: string;
  name: string;
  price: string;
  is_default: boolean;
}

export interface PublicMenuItem {
  item_ref: string;
  name: string;
  short_description: string | null;
  full_description: string | null;
  has_variants: boolean;
  base_price: string | null;
  currency_code: string;
  prep_time_minutes: number | null;
  availability_status: string;
  availability_reason: string | null;
  allergen_status: string;
  dietary_labels: string[];
  allergen_codes: string[];
  variants: PublicItemVariant[];
  modifier_groups: PublicModifierGroup[];
}

export interface PublicMenuCategory {
  name: string;
  description: string | null;
  items: PublicMenuItem[];
}

export interface PublicMenuDetail {
  name: string;
  description: string | null;
  menu_type: string;
  locale: string;
  timezone: string;
  currency_code: string;
  published_version_number: number;
  published_at: string | null;
  selection_rule: string;
  categories: PublicMenuCategory[];
}

export interface PublicCustomerMenuResponse {
  public_reference: string;
  session_expires_at: string;
  venue: PublicVenueInfo;
  table: PublicTableInfo | null;
  menu: PublicMenuDetail | null;
  unavailable_reason: string | null;
}
