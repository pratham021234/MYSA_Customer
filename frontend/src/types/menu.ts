export type MenuType =
  | "all_day"
  | "breakfast"
  | "lunch"
  | "dinner"
  | "drinks"
  | "desserts"
  | "seasonal"
  | "custom";

export type MenuStatus = "draft" | "published" | "archived";
export type CategoryStatus = "active" | "archived";
export type ItemStatus = "active" | "inactive" | "archived";
export type AvailabilityStatus = "available" | "temporarily_unavailable" | "scheduled";
export type AllergenStatus = "unknown" | "declared" | "none_declared";
export type ModifierSelectionType = "single" | "multiple";

export const DIETARY_LABELS = [
  "vegetarian",
  "vegan",
  "jain",
  "contains_egg",
  "gluten_free",
  "dairy_free",
  "nut_free",
  "halal",
  "kosher",
] as const;

export const ALLERGEN_CODES = [
  "milk",
  "eggs",
  "fish",
  "shellfish",
  "tree_nuts",
  "peanuts",
  "wheat",
  "gluten",
  "soy",
  "sesame",
  "mustard",
  "celery",
  "sulfites",
] as const;

export const MENU_TYPES: readonly MenuType[] = [
  "all_day",
  "breakfast",
  "lunch",
  "dinner",
  "drinks",
  "desserts",
  "seasonal",
  "custom",
];

export interface MenuResponse {
  id: string;
  organization_id: string;
  name: string;
  description: string | null;
  menu_type: MenuType;
  status: MenuStatus;
  display_order: number;
  locale: string;
  timezone: string;
  currency_code: string;
  version: number;
  current_published_version_id: string | null;
  current_published_version_number: number | null;
  created_by_user_id: string | null;
  updated_by_user_id: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
  assigned_branch_ids: string[];
}

export interface MenuListResponse {
  items: MenuResponse[];
  total: number;
  limit: number;
  offset: number;
}

export interface MenuBranchAssignmentResponse {
  id: string;
  organization_id: string;
  menu_id: string;
  branch_id: string;
  is_active: boolean;
  display_order: number;
  created_at: string;
  updated_at: string;
}

export interface CategoryResponse {
  id: string;
  organization_id: string;
  menu_id: string;
  parent_category_id: string | null;
  name: string;
  description: string | null;
  display_order: number;
  is_visible: boolean;
  status: CategoryStatus;
  image_asset_id: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface VariantResponse {
  id: string;
  organization_id: string;
  item_id: string;
  name: string;
  sku: string | null;
  price: string;
  is_default: boolean;
  is_active: boolean;
  display_order: number;
  created_at: string;
  updated_at: string;
}

export interface ModifierOptionResponse {
  id: string;
  organization_id: string;
  modifier_group_id: string;
  name: string;
  price_adjustment: string;
  is_default: boolean;
  is_active: boolean;
  display_order: number;
  created_at: string;
  updated_at: string;
}

export interface ModifierGroupResponse {
  id: string;
  organization_id: string;
  name: string;
  description: string | null;
  selection_type: ModifierSelectionType;
  is_required: boolean;
  min_selections: number;
  max_selections: number;
  is_active: boolean;
  display_order: number;
  created_at: string;
  updated_at: string;
  options: ModifierOptionResponse[];
}

export interface BranchOverrideResponse {
  id: string;
  organization_id: string;
  item_id: string;
  branch_id: string;
  availability_status: AvailabilityStatus;
  availability_reason: string | null;
  available_from: string | null;
  available_until: string | null;
  price_override: string | null;
  is_visible_override: boolean | null;
  created_at: string;
  updated_at: string;
}

export interface MenuItemResponse {
  id: string;
  organization_id: string;
  menu_id: string;
  category_id: string;
  name: string;
  short_description: string | null;
  full_description: string | null;
  sku: string | null;
  image_asset_id: string | null;
  has_variants: boolean;
  base_price: string | null;
  currency_code: string;
  tax_reference_code: string | null;
  prep_time_minutes: number | null;
  notes: string | null;
  is_visible: boolean;
  status: ItemStatus;
  display_order: number;
  availability_status: AvailabilityStatus;
  availability_reason: string | null;
  available_from: string | null;
  available_until: string | null;
  allergen_status: AllergenStatus;
  dietary_labels: string[];
  allergen_codes: string[];
  version: number;
  created_by_user_id: string | null;
  updated_by_user_id: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
  variants: VariantResponse[];
  modifier_groups: ModifierGroupResponse[];
  branch_overrides: BranchOverrideResponse[];
}

export interface MenuItemListResponse {
  items: MenuItemResponse[];
  total: number;
  limit: number;
  offset: number;
}

export interface MenuValidationIssue {
  code: string;
  message: string;
  entity_type: string;
  entity_id: string | null;
}

export interface MenuSnapshotOption {
  id: string;
  name: string;
  price_adjustment: string;
  is_default: boolean;
  display_order: number;
}

export interface MenuSnapshotModifierGroup {
  id: string;
  name: string;
  description: string | null;
  selection_type: ModifierSelectionType;
  is_required: boolean;
  min_selections: number;
  max_selections: number;
  options: MenuSnapshotOption[];
}

export interface MenuSnapshotVariant {
  id: string;
  name: string;
  sku: string | null;
  price: string;
  is_default: boolean;
  display_order: number;
}

export interface MenuSnapshotItem {
  id: string;
  name: string;
  short_description: string | null;
  full_description: string | null;
  sku: string | null;
  has_variants: boolean;
  base_price: string | null;
  currency_code: string;
  tax_reference_code: string | null;
  prep_time_minutes: number | null;
  availability_status: AvailabilityStatus;
  availability_reason: string | null;
  allergen_status: AllergenStatus;
  dietary_labels: string[];
  allergen_codes: string[];
  variants: MenuSnapshotVariant[];
  modifier_groups: MenuSnapshotModifierGroup[];
}

export interface MenuSnapshotCategory {
  id: string;
  parent_category_id: string | null;
  name: string;
  description: string | null;
  display_order: number;
  items: MenuSnapshotItem[];
}

export interface MenuSnapshot {
  schema_version: number;
  menu_id: string;
  organization_id: string;
  name: string;
  description: string | null;
  menu_type: MenuType;
  locale: string;
  timezone: string;
  currency_code: string;
  version_number?: number;
  published_at?: string;
  assigned_branch_ids: string[];
  categories: MenuSnapshotCategory[];
}

export interface MenuPreviewResponse {
  menu: MenuResponse;
  is_publishable: boolean;
  validation_issues: MenuValidationIssue[];
  snapshot: MenuSnapshot;
}

export interface MenuVersionSummaryResponse {
  id: string;
  organization_id: string;
  menu_id: string;
  version_number: number;
  notes: string | null;
  published_by_user_id: string | null;
  published_at: string;
}

export interface MenuVersionDetailResponse extends MenuVersionSummaryResponse {
  snapshot: MenuSnapshot;
}

export interface BranchSummary {
  id: string;
  organization_id: string;
  brand_id: string;
  name: string;
  branch_code: string;
  city: string;
  state_region: string;
  timezone: string;
  currency_code: string;
  status: string;
}
