import { apiRequest } from "@/lib/api/client";
import type {
  DiningTableResponse,
  PublicCustomerMenuResponse,
  PublicQrResolveResponse,
  QrIdentityIssuedResponse,
  QrIdentityResponse,
  QrTargetType,
} from "@/types/qr";

function adminBase(orgId: string, branchId: string): string {
  return `/organizations/${orgId}/branches/${branchId}`;
}

export async function listTables(
  orgId: string,
  branchId: string,
  signal?: AbortSignal,
): Promise<DiningTableResponse[]> {
  const res = await apiRequest<DiningTableResponse[]>(`${adminBase(orgId, branchId)}/tables`, {
    method: "GET",
    signal,
  });
  return res.data;
}

export async function createTable(
  orgId: string,
  branchId: string,
  payload: {
    table_code: string;
    label: string;
    area_section?: string | null;
    capacity?: number | null;
    display_order?: number;
  },
): Promise<DiningTableResponse> {
  const res = await apiRequest<DiningTableResponse>(`${adminBase(orgId, branchId)}/tables`, {
    method: "POST",
    body: payload,
  });
  return res.data;
}

export async function updateTable(
  orgId: string,
  branchId: string,
  tableId: string,
  payload: {
    label?: string;
    area_section?: string | null;
    capacity?: number | null;
    status?: "active" | "inactive";
  },
): Promise<DiningTableResponse> {
  const res = await apiRequest<DiningTableResponse>(
    `${adminBase(orgId, branchId)}/tables/${tableId}`,
    { method: "PATCH", body: payload },
  );
  return res.data;
}

export async function deactivateTable(
  orgId: string,
  branchId: string,
  tableId: string,
): Promise<DiningTableResponse> {
  const res = await apiRequest<DiningTableResponse>(
    `${adminBase(orgId, branchId)}/tables/${tableId}/deactivate`,
    { method: "POST" },
  );
  return res.data;
}

export async function listQrs(
  orgId: string,
  branchId: string,
  signal?: AbortSignal,
): Promise<QrIdentityResponse[]> {
  const res = await apiRequest<QrIdentityResponse[]>(`${adminBase(orgId, branchId)}/qr-codes`, {
    method: "GET",
    signal,
  });
  return res.data;
}

export async function createQr(
  orgId: string,
  branchId: string,
  payload: {
    target_type: QrTargetType;
    table_id?: string | null;
    label?: string | null;
  },
): Promise<QrIdentityIssuedResponse> {
  const res = await apiRequest<QrIdentityIssuedResponse>(
    `${adminBase(orgId, branchId)}/qr-codes`,
    { method: "POST", body: payload },
  );
  return res.data;
}

export async function revokeQr(
  orgId: string,
  branchId: string,
  qrId: string,
): Promise<QrIdentityResponse> {
  const res = await apiRequest<QrIdentityResponse>(
    `${adminBase(orgId, branchId)}/qr-codes/${qrId}/revoke`,
    { method: "POST" },
  );
  return res.data;
}

export async function rotateQr(
  orgId: string,
  branchId: string,
  qrId: string,
): Promise<QrIdentityIssuedResponse> {
  const res = await apiRequest<QrIdentityIssuedResponse>(
    `${adminBase(orgId, branchId)}/qr-codes/${qrId}/rotate`,
    { method: "POST" },
  );
  return res.data;
}

// --- Anonymous Public Customer Endpoints (skipRefresh: true!) ---

export async function resolvePublicQr(
  qrToken: string,
  signal?: AbortSignal,
): Promise<PublicQrResolveResponse> {
  const res = await apiRequest<PublicQrResolveResponse>(
    `/public/qr/${encodeURIComponent(qrToken)}/resolve`,
    {
      method: "POST",
      signal,
      skipRefresh: true,
    },
  );
  return res.data;
}

export async function fetchPublicMenu(
  publicReference: string,
  signal?: AbortSignal,
): Promise<PublicCustomerMenuResponse> {
  const res = await apiRequest<PublicCustomerMenuResponse>(
    `/public/menu/${encodeURIComponent(publicReference)}`,
    {
      method: "GET",
      signal,
      skipRefresh: true,
    },
  );
  return res.data;
}
