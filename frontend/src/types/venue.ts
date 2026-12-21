/** Typed frontend API contracts for Step 4 WHITE onboarding and venue configuration. */

export type OnboardingStep =
  | "not_started"
  | "organization_created"
  | "brand_configured"
  | "branch_created"
  | "venue_configured"
  | "completed";

export type ServiceModeKey =
  | "dine_in"
  | "takeaway"
  | "pickup"
  | "counter_ordering"
  | "table_service";

export type ServiceAvailability = "unconfigured" | "configured" | "paused";

export type PolicyType =
  | "cancellation"
  | "service_request"
  | "guest_access"
  | "table_sharing"
  | "tax_reference";

export interface OperatingHoursInterval {
  id?: string;
  day_of_week: number;
  is_closed: boolean;
  open_time: string | null;
  close_time: string | null;
  spans_overnight: boolean;
  interval_order?: number;
}

export interface ServiceModeItem {
  id?: string;
  service_mode: ServiceModeKey;
  enabled: boolean;
  availability_status: ServiceAvailability;
  config: Record<string, unknown>;
}

export interface PolicyItem {
  id?: string;
  policy_type: PolicyType;
  version?: number;
  is_active?: boolean;
  settings: Record<string, unknown>;
  updated_at?: string;
}

export interface VenueProfile {
  id?: string;
  branch_id?: string;
  restaurant_category: string;
  cuisine_categories: string[];
  description: string | null;
  public_contact_email: string | null;
  public_contact_phone: string | null;
  website_url: string | null;
  branding_preferences: Record<string, unknown>;
  locale: string;
  date_format: string;
  time_format: "12h" | "24h";
  unit_system: "metric" | "imperial";
  default_settings: Record<string, unknown>;
  updated_at?: string;
}

export interface VenueConfigResponse {
  branch_id: string;
  organization_id: string;
  profile: VenueProfile | null;
  operating_hours: OperatingHoursInterval[];
  service_modes: ServiceModeItem[];
  policies: PolicyItem[];
}

export interface OnboardingStatusResponse {
  session_id: string;
  vertical: string;
  current_step: OnboardingStep;
  organization_id: string | null;
  brand_id: string | null;
  branch_id: string | null;
  storage_configured: boolean;
  completed_at: string | null;
  organization: Record<string, string | null> | null;
  brand: Record<string, unknown> | null;
  branch: Record<string, unknown> | null;
  venue: VenueConfigResponse | null;
}

export interface StorageAssetResponse {
  id: string;
  organization_id: string;
  brand_id: string | null;
  purpose: string;
  storage_backend: string;
  original_filename: string;
  content_type: string;
  byte_size: number;
  visibility: string;
  created_at: string;
}
