/**
 * Typed frontend API contracts mirroring Step 2 backend organizational tenancy schemas.
 * No UI workflows or fabricated organization/brand/branch records are added in Step 2.
 */

export type OrganizationStatus = "active" | "suspended" | "archived";
export type BrandStatus = "active" | "inactive" | "archived";
export type BranchStatus =
  | "onboarding"
  | "active"
  | "temporarily_closed"
  | "closed"
  | "archived";

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface Organization {
  id: string;
  legal_name: string;
  display_name: string;
  slug: string;
  status: OrganizationStatus;
  country_code: string;
  timezone: string;
  contact_email: string | null;
  contact_phone: string | null;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface Brand {
  id: string;
  organization_id: string;
  name: string;
  slug: string;
  description: string | null;
  status: BrandStatus;
  branding_settings: Record<string, unknown>;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface Branch {
  id: string;
  organization_id: string;
  brand_id: string;
  name: string;
  branch_code: string;
  address_line_1: string;
  address_line_2: string | null;
  city: string;
  state_region: string;
  postal_code: string;
  country_code: string;
  timezone: string;
  currency_code: string;
  tax_registration_number: string | null;
  business_registration_number: string | null;
  contact_email: string | null;
  contact_phone: string | null;
  status: BranchStatus;
  archived_at: string | null;
  created_at: string;
  updated_at: string;
}
