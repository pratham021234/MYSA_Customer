import { buildApiV1Url } from "@/config/env";
import { ApiClientError, apiRequest } from "@/lib/api/client";
import type {
  OnboardingStatusResponse,
  OperatingHoursInterval,
  PolicyItem,
  ServiceModeItem,
  StorageAssetResponse,
  VenueConfigResponse,
  VenueProfile,
} from "@/types/venue";

export async function fetchOnboardingStatus(
  signal?: AbortSignal,
): Promise<OnboardingStatusResponse> {
  const res = await apiRequest<OnboardingStatusResponse>("/onboarding/status", {
    method: "GET",
    signal,
  });
  return res.data;
}

export async function saveOnboardingOrganization(payload: {
  legal_name: string;
  display_name: string;
  slug: string;
  country_code: string;
  timezone: string;
  default_language: string;
  default_currency: string;
  contact_email?: string | null;
  contact_phone?: string | null;
  idempotency_key?: string | null;
}): Promise<OnboardingStatusResponse> {
  const res = await apiRequest<OnboardingStatusResponse>("/onboarding/organization", {
    method: "POST",
    body: payload,
  });
  return res.data;
}

export async function saveOnboardingBrand(payload: {
  name: string;
  public_display_name?: string | null;
  slug: string;
  description?: string | null;
  website_url?: string | null;
  primary_color?: string | null;
  accent_color?: string | null;
  social_links?: Record<string, string>;
}): Promise<OnboardingStatusResponse> {
  const res = await apiRequest<OnboardingStatusResponse>("/onboarding/brand", {
    method: "PUT",
    body: payload,
  });
  return res.data;
}

export async function uploadBrandLogo(file: File): Promise<StorageAssetResponse> {
  const form = new FormData();
  form.append("file", file);

  let csrf = "";
  if (typeof document !== "undefined") {
    const match = document.cookie
      .split(";")
      .map((s) => s.trim())
      .find((s) => s.startsWith("mysa_csrf_token="));
    if (match) csrf = decodeURIComponent(match.slice("mysa_csrf_token=".length));
  }

  const res = await fetch(buildApiV1Url("/onboarding/brand/logo"), {
    method: "POST",
    credentials: "include",
    headers: csrf ? { "X-CSRF-Token": csrf } : undefined,
    body: form,
  });
  const parsed: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    const message =
      parsed && typeof parsed === "object" && "message" in parsed
        ? String((parsed as { message: unknown }).message)
        : `Upload failed with HTTP ${res.status}.`;
    throw new ApiClientError(message, { status: res.status, code: "upload_failed" });
  }
  return parsed as StorageAssetResponse;
}

export async function saveOnboardingBranch(payload: {
  name: string;
  branch_code: string;
  address_line_1: string;
  address_line_2?: string | null;
  locality?: string | null;
  city: string;
  state_region: string;
  postal_code: string;
  country_code: string;
  latitude?: number | null;
  longitude?: number | null;
  timezone: string;
  currency_code: string;
  tax_registration_number?: string | null;
  business_registration_number?: string | null;
  contact_email?: string | null;
  contact_phone?: string | null;
}): Promise<OnboardingStatusResponse> {
  const res = await apiRequest<OnboardingStatusResponse>("/onboarding/branch", {
    method: "POST",
    body: payload,
  });
  return res.data;
}

export async function saveOnboardingVenue(payload: {
  profile: Omit<VenueProfile, "id" | "branch_id" | "updated_at">;
  operating_hours: { intervals: Omit<OperatingHoursInterval, "id" | "interval_order">[] };
  service_modes: { modes: Omit<ServiceModeItem, "id">[] };
  policies: { policies: Array<{ policy_type: PolicyItem["policy_type"]; settings: Record<string, unknown> }> };
}): Promise<OnboardingStatusResponse> {
  const res = await apiRequest<OnboardingStatusResponse>("/onboarding/venue", {
    method: "PUT",
    body: payload,
  });
  return res.data;
}

export async function completeOnboardingFlow(): Promise<OnboardingStatusResponse> {
  const res = await apiRequest<OnboardingStatusResponse>("/onboarding/complete", {
    method: "POST",
  });
  return res.data;
}

export async function fetchVenueConfig(
  organizationId: string,
  branchId: string,
  signal?: AbortSignal,
): Promise<VenueConfigResponse> {
  const res = await apiRequest<VenueConfigResponse>(
    `/organizations/${organizationId}/branches/${branchId}/venue`,
    { method: "GET", signal },
  );
  return res.data;
}
