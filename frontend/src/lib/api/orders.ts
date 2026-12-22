import { buildApiV1Url } from "@/config/env";
import { ApiClientError } from "@/lib/api/client";
import type { CartValidateResponse, PublicOrderResponse } from "@/types/order";

function readGuestCsrf(): string | null {
  if (typeof document === "undefined") return null;
  const prefix = "mysa_guest_csrf=";
  const found = document.cookie
    .split(";")
    .map((s) => s.trim())
    .find((s) => s.startsWith(prefix));
  return found ? decodeURIComponent(found.slice(prefix.length)) : null;
}

async function guestRequest<T>(
  path: string,
  options: { method?: "GET" | "POST"; body?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET") {
    const csrf = readGuestCsrf();
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }

  let res: Response;
  try {
    res = await fetch(buildApiV1Url(path), {
      method,
      headers,
      credentials: "include",
      body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
      cache: "no-store",
      signal: options.signal,
    });
  } catch {
    throw new ApiClientError("Unable to reach the restaurant ordering service.", {
      code: "network_error",
    });
  }

  const parsed: unknown = await res.json().catch(() => null);
  if (!res.ok) {
    if (parsed && typeof parsed === "object" && "message" in parsed && "code" in parsed) {
      const obj = parsed as { message: string; code: string; request_id?: string | null };
      throw new ApiClientError(obj.message, {
        status: res.status,
        code: obj.code,
        requestId: obj.request_id ?? null,
      });
    }
    throw new ApiClientError(`Request failed with HTTP ${res.status}.`, {
      status: res.status,
      code: `http_${res.status}`,
    });
  }
  return parsed as T;
}

export interface CartLinePayload {
  item_ref: string;
  variant_ref: string | null;
  modifier_option_refs: string[];
  quantity: number;
  note: string | null;
}

export function validateGuestCart(payload: {
  expected_menu_version_number: number;
  lines: CartLinePayload[];
}): Promise<CartValidateResponse> {
  return guestRequest<CartValidateResponse>("/public/orders/cart/validate", {
    method: "POST",
    body: payload,
  });
}

export function submitGuestOrder(payload: {
  idempotency_key: string;
  expected_menu_version_number: number;
  lines: CartLinePayload[];
  customer_note?: string | null;
}): Promise<PublicOrderResponse> {
  return guestRequest<PublicOrderResponse>("/public/orders", {
    method: "POST",
    body: payload,
  });
}

export function confirmGuestOrder(orderRef: string): Promise<PublicOrderResponse> {
  return guestRequest<PublicOrderResponse>(
    `/public/orders/${encodeURIComponent(orderRef)}/confirm`,
    { method: "POST" },
  );
}

export function listGuestOrders(signal?: AbortSignal): Promise<PublicOrderResponse[]> {
  return guestRequest<PublicOrderResponse[]>("/public/orders", { method: "GET", signal });
}

export function getGuestOrder(
  orderRef: string,
  signal?: AbortSignal,
): Promise<PublicOrderResponse> {
  return guestRequest<PublicOrderResponse>(
    `/public/orders/${encodeURIComponent(orderRef)}`,
    { method: "GET", signal },
  );
}

export function cancelGuestOrderItem(
  orderRef: string,
  itemRef: string,
  payload: { idempotency_key: string; quantity: number; reason?: string | null },
): Promise<PublicOrderResponse> {
  return guestRequest<PublicOrderResponse>(
    `/public/orders/${encodeURIComponent(orderRef)}/items/${encodeURIComponent(itemRef)}/cancel`,
    { method: "POST", body: payload },
  );
}

export function requestPostDispatchCancellation(
  orderRef: string,
  itemRef: string,
  payload: { idempotency_key: string; quantity: number; reason: string },
): Promise<PublicOrderResponse> {
  return guestRequest<PublicOrderResponse>(
    `/public/orders/${encodeURIComponent(orderRef)}/items/${encodeURIComponent(itemRef)}/cancellation-request`,
    { method: "POST", body: payload },
  );
}
