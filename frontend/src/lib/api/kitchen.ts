import { apiRequest } from "@/lib/api/client";
import type {
  KitchenAssignmentResponse,
  KitchenStationResponse,
  KitchenTicketResponse,
  StaffOrderResponse,
  StationType,
} from "@/types/kitchen";

function base(orgId: string, branchId: string): string {
  return `/organizations/${orgId}/branches/${branchId}`;
}

export async function listStaffOrders(
  orgId: string,
  branchId: string,
  params?: { status?: string; search?: string; sort?: "newest" | "oldest" | "priority" },
  signal?: AbortSignal,
): Promise<StaffOrderResponse[]> {
  const qs = new URLSearchParams();
  if (params?.status) qs.set("status_filter", params.status);
  if (params?.search) qs.set("search", params.search);
  if (params?.sort) qs.set("sort", params.sort);
  const query = qs.toString() ? `?${qs.toString()}` : "";
  const res = await apiRequest<StaffOrderResponse[]>(`${base(orgId, branchId)}/orders${query}`, {
    method: "GET",
    signal,
  });
  return res.data;
}

export async function dispatchOrder(
  orgId: string,
  branchId: string,
  orderId: string,
  payload: {
    idempotency_key: string;
    lines?: Array<{ order_item_id: string; quantity: number }>;
    reason?: string | null;
  },
): Promise<KitchenTicketResponse[]> {
  const res = await apiRequest<KitchenTicketResponse[]>(
    `${base(orgId, branchId)}/orders/${orderId}/dispatch`,
    { method: "POST", body: payload },
  );
  return res.data;
}

export async function reviewCancellation(
  orgId: string,
  branchId: string,
  orderId: string,
  cancellationId: string,
  payload: { decision: "approve" | "reject"; quantity_approved?: number; review_note?: string },
): Promise<StaffOrderResponse> {
  const res = await apiRequest<StaffOrderResponse>(
    `${base(orgId, branchId)}/orders/${orderId}/cancellations/${cancellationId}/review`,
    { method: "POST", body: payload },
  );
  return res.data;
}

export async function listStations(
  orgId: string,
  branchId: string,
  signal?: AbortSignal,
): Promise<KitchenStationResponse[]> {
  const res = await apiRequest<KitchenStationResponse[]>(
    `${base(orgId, branchId)}/kitchen/stations`,
    { method: "GET", signal },
  );
  return res.data;
}

export async function createStation(
  orgId: string,
  branchId: string,
  payload: {
    code: string;
    name: string;
    station_type: StationType;
    is_default_fallback: boolean;
    display_order?: number;
  },
): Promise<KitchenStationResponse> {
  const res = await apiRequest<KitchenStationResponse>(
    `${base(orgId, branchId)}/kitchen/stations`,
    { method: "POST", body: payload },
  );
  return res.data;
}

export async function deactivateStation(
  orgId: string,
  branchId: string,
  stationId: string,
): Promise<KitchenStationResponse> {
  const res = await apiRequest<KitchenStationResponse>(
    `${base(orgId, branchId)}/kitchen/stations/${stationId}/deactivate`,
    { method: "POST" },
  );
  return res.data;
}

export async function listAssignments(
  orgId: string,
  branchId: string,
  signal?: AbortSignal,
): Promise<KitchenAssignmentResponse[]> {
  const res = await apiRequest<KitchenAssignmentResponse[]>(
    `${base(orgId, branchId)}/kitchen/assignments`,
    { method: "GET", signal },
  );
  return res.data;
}

export async function createAssignment(
  orgId: string,
  branchId: string,
  payload: {
    station_id: string;
    menu_category_id?: string | null;
    menu_item_id?: string | null;
  },
): Promise<KitchenAssignmentResponse> {
  const res = await apiRequest<KitchenAssignmentResponse>(
    `${base(orgId, branchId)}/kitchen/assignments`,
    { method: "POST", body: payload },
  );
  return res.data;
}

export async function deleteAssignment(
  orgId: string,
  branchId: string,
  assignmentId: string,
): Promise<void> {
  await apiRequest(`${base(orgId, branchId)}/kitchen/assignments/${assignmentId}`, {
    method: "DELETE",
  });
}

export async function listKdsTickets(
  orgId: string,
  branchId: string,
  params?: { station_id?: string; status?: string },
  signal?: AbortSignal,
): Promise<KitchenTicketResponse[]> {
  const qs = new URLSearchParams();
  if (params?.station_id) qs.set("station_id", params.station_id);
  if (params?.status) qs.set("status", params.status);
  const query = qs.toString() ? `?${qs.toString()}` : "";
  const res = await apiRequest<KitchenTicketResponse[]>(
    `${base(orgId, branchId)}/kds/tickets${query}`,
    { method: "GET", signal },
  );
  return res.data;
}

export async function performKdsAction(
  orgId: string,
  branchId: string,
  ticketId: string,
  ticketItemId: string,
  payload: {
    action: "start" | "ready" | "recall" | "complete" | "delay" | "note";
    quantity?: number;
    reason?: string;
    note?: string;
  },
): Promise<KitchenTicketResponse> {
  const res = await apiRequest<KitchenTicketResponse>(
    `${base(orgId, branchId)}/kds/tickets/${ticketId}/items/${ticketItemId}/action`,
    { method: "POST", body: payload },
  );
  return res.data;
}
