import { buildApiV1Url } from "@/config/env";
import { ApiClientError, apiRequest } from "@/lib/api/client";
import type {
  AllergenStatus,
  AvailabilityStatus,
  BranchOverrideResponse,
  CategoryResponse,
  MenuBranchAssignmentResponse,
  MenuItemListResponse,
  MenuItemResponse,
  MenuListResponse,
  MenuPreviewResponse,
  MenuResponse,
  MenuType,
  MenuVersionDetailResponse,
  MenuVersionSummaryResponse,
  ModifierGroupResponse,
  ModifierSelectionType,
} from "@/types/menu";
import type { StorageAssetResponse } from "@/types/venue";

function base(orgId: string): string {
  return `/organizations/${orgId}`;
}

export async function listMenus(
  orgId: string,
  signal?: AbortSignal,
): Promise<MenuListResponse> {
  const res = await apiRequest<MenuListResponse>(`${base(orgId)}/menus?limit=100`, {
    method: "GET",
    signal,
  });
  return res.data;
}

export async function createMenu(
  orgId: string,
  payload: {
    name: string;
    description?: string | null;
    menu_type: MenuType;
    display_order?: number;
    locale: string;
    timezone: string;
    currency_code: string;
  },
): Promise<MenuResponse> {
  const res = await apiRequest<MenuResponse>(`${base(orgId)}/menus`, {
    method: "POST",
    body: payload,
  });
  return res.data;
}

export async function getMenu(
  orgId: string,
  menuId: string,
  signal?: AbortSignal,
): Promise<MenuResponse> {
  const res = await apiRequest<MenuResponse>(`${base(orgId)}/menus/${menuId}`, {
    method: "GET",
    signal,
  });
  return res.data;
}

export async function updateMenu(
  orgId: string,
  menuId: string,
  payload: {
    expected_version: number;
    name?: string;
    description?: string | null;
    menu_type?: MenuType;
    display_order?: number;
    locale?: string;
    timezone?: string;
    currency_code?: string;
  },
): Promise<MenuResponse> {
  const res = await apiRequest<MenuResponse>(`${base(orgId)}/menus/${menuId}`, {
    method: "PATCH",
    body: payload,
  });
  return res.data;
}

export async function archiveMenu(
  orgId: string,
  menuId: string,
  expectedVersion: number,
): Promise<MenuResponse> {
  const res = await apiRequest<MenuResponse>(`${base(orgId)}/menus/${menuId}/archive`, {
    method: "POST",
    body: { expected_version: expectedVersion },
  });
  return res.data;
}

export async function listMenuBranches(
  orgId: string,
  menuId: string,
  signal?: AbortSignal,
): Promise<MenuBranchAssignmentResponse[]> {
  const res = await apiRequest<MenuBranchAssignmentResponse[]>(
    `${base(orgId)}/menus/${menuId}/branches`,
    { method: "GET", signal },
  );
  return res.data;
}

export async function replaceMenuBranches(
  orgId: string,
  menuId: string,
  assignments: Array<{ branch_id: string; is_active: boolean; display_order: number }>,
): Promise<MenuBranchAssignmentResponse[]> {
  const res = await apiRequest<MenuBranchAssignmentResponse[]>(
    `${base(orgId)}/menus/${menuId}/branches`,
    { method: "PUT", body: { assignments } },
  );
  return res.data;
}

export async function listCategories(
  orgId: string,
  menuId: string,
  signal?: AbortSignal,
): Promise<CategoryResponse[]> {
  const res = await apiRequest<CategoryResponse[]>(
    `${base(orgId)}/menus/${menuId}/categories`,
    { method: "GET", signal },
  );
  return res.data;
}

export async function createCategory(
  orgId: string,
  menuId: string,
  payload: {
    name: string;
    description?: string | null;
    display_order?: number;
    is_visible?: boolean;
  },
): Promise<CategoryResponse> {
  const res = await apiRequest<CategoryResponse>(
    `${base(orgId)}/menus/${menuId}/categories`,
    { method: "POST", body: payload },
  );
  return res.data;
}

export async function updateCategory(
  orgId: string,
  menuId: string,
  categoryId: string,
  payload: {
    name?: string;
    description?: string | null;
    display_order?: number;
    is_visible?: boolean;
    status?: "active" | "archived";
  },
): Promise<CategoryResponse> {
  const res = await apiRequest<CategoryResponse>(
    `${base(orgId)}/menus/${menuId}/categories/${categoryId}`,
    { method: "PATCH", body: payload },
  );
  return res.data;
}

export async function reorderCategories(
  orgId: string,
  menuId: string,
  items: Array<{ category_id: string; display_order: number }>,
): Promise<CategoryResponse[]> {
  const res = await apiRequest<CategoryResponse[]>(
    `${base(orgId)}/menus/${menuId}/categories/reorder`,
    { method: "POST", body: { items } },
  );
  return res.data;
}

export async function listItems(
  orgId: string,
  menuId: string,
  params?: {
    category_id?: string;
    search?: string;
    availability_status?: string;
    dietary_label?: string;
  },
  signal?: AbortSignal,
): Promise<MenuItemListResponse> {
  const qs = new URLSearchParams({ limit: "200" });
  if (params?.category_id) qs.set("category_id", params.category_id);
  if (params?.search) qs.set("search", params.search);
  if (params?.availability_status) qs.set("availability_status", params.availability_status);
  if (params?.dietary_label) qs.set("dietary_label", params.dietary_label);
  const res = await apiRequest<MenuItemListResponse>(
    `${base(orgId)}/menus/${menuId}/items?${qs.toString()}`,
    { method: "GET", signal },
  );
  return res.data;
}

export async function createItem(
  orgId: string,
  menuId: string,
  payload: {
    category_id: string;
    name: string;
    short_description?: string | null;
    full_description?: string | null;
    sku?: string | null;
    has_variants: boolean;
    base_price: string | null;
    currency_code?: string | null;
    tax_reference_code?: string | null;
    prep_time_minutes?: number | null;
    notes?: string | null;
    is_visible?: boolean;
    status?: "active" | "inactive";
    availability_status?: AvailabilityStatus;
    availability_reason?: string | null;
    allergen_status?: AllergenStatus;
    dietary_labels?: string[];
    allergen_codes?: string[];
    variants?: Array<{
      name: string;
      sku?: string | null;
      price: string;
      is_default?: boolean;
      is_active?: boolean;
      display_order?: number;
    }>;
    modifier_group_ids?: string[];
  },
): Promise<MenuItemResponse> {
  const res = await apiRequest<MenuItemResponse>(
    `${base(orgId)}/menus/${menuId}/items`,
    { method: "POST", body: payload },
  );
  return res.data;
}

export async function updateItem(
  orgId: string,
  menuId: string,
  itemId: string,
  payload: Record<string, unknown>,
): Promise<MenuItemResponse> {
  const res = await apiRequest<MenuItemResponse>(
    `${base(orgId)}/menus/${menuId}/items/${itemId}`,
    { method: "PATCH", body: payload },
  );
  return res.data;
}

export async function archiveItem(
  orgId: string,
  menuId: string,
  itemId: string,
  expectedVersion: number,
): Promise<MenuItemResponse> {
  const res = await apiRequest<MenuItemResponse>(
    `${base(orgId)}/menus/${menuId}/items/${itemId}/archive`,
    { method: "POST", body: { expected_version: expectedVersion } },
  );
  return res.data;
}

export async function replaceItemVariants(
  orgId: string,
  menuId: string,
  itemId: string,
  expectedVersion: number,
  variants: Array<{
    id?: string;
    name: string;
    sku?: string | null;
    price: string;
    is_default: boolean;
    is_active: boolean;
    display_order: number;
  }>,
): Promise<MenuItemResponse> {
  const res = await apiRequest<MenuItemResponse>(
    `${base(orgId)}/menus/${menuId}/items/${itemId}/variants`,
    { method: "PUT", body: { expected_version: expectedVersion, variants } },
  );
  return res.data;
}

export async function replaceItemModifiers(
  orgId: string,
  menuId: string,
  itemId: string,
  expectedVersion: number,
  modifierGroupIds: string[],
): Promise<MenuItemResponse> {
  const res = await apiRequest<MenuItemResponse>(
    `${base(orgId)}/menus/${menuId}/items/${itemId}/modifiers`,
    {
      method: "PUT",
      body: {
        expected_version: expectedVersion,
        modifier_groups: modifierGroupIds.map((id, idx) => ({
          modifier_group_id: id,
          display_order: idx,
        })),
      },
    },
  );
  return res.data;
}

export async function uploadItemImage(
  orgId: string,
  menuId: string,
  itemId: string,
  file: File,
): Promise<StorageAssetResponse> {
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

  const res = await fetch(
    buildApiV1Url(`${base(orgId)}/menus/${menuId}/items/${itemId}/image`),
    {
      method: "POST",
      credentials: "include",
      headers: csrf ? { "X-CSRF-Token": csrf } : undefined,
      body: form,
    },
  );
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

export async function upsertBranchOverride(
  orgId: string,
  menuId: string,
  itemId: string,
  branchId: string,
  payload: {
    availability_status: AvailabilityStatus;
    availability_reason?: string | null;
    price_override?: string | null;
    is_visible_override?: boolean | null;
  },
): Promise<BranchOverrideResponse> {
  const res = await apiRequest<BranchOverrideResponse>(
    `${base(orgId)}/menus/${menuId}/items/${itemId}/branch-overrides/${branchId}`,
    { method: "PUT", body: payload },
  );
  return res.data;
}

export async function listModifierGroups(
  orgId: string,
  signal?: AbortSignal,
): Promise<ModifierGroupResponse[]> {
  const res = await apiRequest<ModifierGroupResponse[]>(
    `${base(orgId)}/modifier-groups`,
    { method: "GET", signal },
  );
  return res.data;
}

export async function createModifierGroup(
  orgId: string,
  payload: {
    name: string;
    description?: string | null;
    selection_type: ModifierSelectionType;
    is_required: boolean;
    min_selections: number;
    max_selections: number;
    options: Array<{
      name: string;
      price_adjustment: string;
      is_default?: boolean;
      is_active?: boolean;
      display_order?: number;
    }>;
  },
): Promise<ModifierGroupResponse> {
  const res = await apiRequest<ModifierGroupResponse>(`${base(orgId)}/modifier-groups`, {
    method: "POST",
    body: payload,
  });
  return res.data;
}

export async function previewMenu(
  orgId: string,
  menuId: string,
  signal?: AbortSignal,
): Promise<MenuPreviewResponse> {
  const res = await apiRequest<MenuPreviewResponse>(
    `${base(orgId)}/menus/${menuId}/preview`,
    { method: "GET", signal },
  );
  return res.data;
}

export async function publishMenu(
  orgId: string,
  menuId: string,
  expectedVersion: number,
  notes?: string | null,
): Promise<MenuVersionDetailResponse> {
  const res = await apiRequest<MenuVersionDetailResponse>(
    `${base(orgId)}/menus/${menuId}/publish`,
    { method: "POST", body: { expected_version: expectedVersion, notes: notes || null } },
  );
  return res.data;
}

export async function listMenuVersions(
  orgId: string,
  menuId: string,
  signal?: AbortSignal,
): Promise<MenuVersionSummaryResponse[]> {
  const res = await apiRequest<MenuVersionSummaryResponse[]>(
    `${base(orgId)}/menus/${menuId}/versions`,
    { method: "GET", signal },
  );
  return res.data;
}

export async function getMenuVersion(
  orgId: string,
  menuId: string,
  versionId: string,
  signal?: AbortSignal,
): Promise<MenuVersionDetailResponse> {
  const res = await apiRequest<MenuVersionDetailResponse>(
    `${base(orgId)}/menus/${menuId}/versions/${versionId}`,
    { method: "GET", signal },
  );
  return res.data;
}
