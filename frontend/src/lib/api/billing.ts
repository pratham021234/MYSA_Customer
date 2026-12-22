import { buildApiV1Url } from "@/config/env";
import { ApiClientError, apiRequest } from "@/lib/api/client";
import type {
  BillResponse,
  FinancialOverviewResponse,
  LedgerEntryResponse,
  PaymentIntentResponse,
  PaymentTransactionResponse,
  PublicBillResponse,
  ReceiptResponse,
  ReconciliationResponse,
  RefundResponse,
  TaxCategoryResponse,
  TaxComponentInput,
  TaxPolicyResponse,
} from "@/types/billing";

const GUEST_CSRF_COOKIE = "mysa_guest_csrf";

function readGuestCsrf(): string | null {
  if (typeof document === "undefined") return null;
  const prefix = `${GUEST_CSRF_COOKIE}=`;
  for (const part of document.cookie.split(";")) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) return decodeURIComponent(trimmed.slice(prefix.length));
  }
  return null;
}

async function guestRequest<T>(
  path: string,
  options: { method?: "GET" | "POST"; body?: unknown } = {},
): Promise<T> {
  const method = options.method ?? "GET";
  const headers: Record<string, string> = { Accept: "application/json" };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (method !== "GET") {
    const csrf = readGuestCsrf();
    if (csrf) headers["X-CSRF-Token"] = csrf;
  }
  const res = await fetch(buildApiV1Url(path), {
    method,
    credentials: "include",
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
    cache: "no-store",
  });
  const payload = (await res.json().catch(() => null)) as
    | { code?: string; message?: string }
    | T
    | null;
  if (!res.ok) {
    const err = payload as { code?: string; message?: string } | null;
    throw new ApiClientError(err?.message ?? "Billing request failed.", {
      status: res.status,
      code: err?.code ?? "billing_error",
    });
  }
  return payload as T;
}

function base(orgId: string, branchId: string): string {
  return `/organizations/${orgId}/branches/${branchId}/billing`;
}

// --- Staff APIs ---

export async function listBills(orgId: string, branchId: string): Promise<BillResponse[]> {
  return (await apiRequest<BillResponse[]>(`${base(orgId, branchId)}/bills`)).data;
}

export async function generateBill(
  orgId: string,
  branchId: string,
  body: {
    bill_scope: "single_order" | "guest_session" | "table_consolidated";
    order_ids: string[];
    idempotency_key: string;
  },
): Promise<BillResponse> {
  return (
    await apiRequest<BillResponse>(`${base(orgId, branchId)}/bills`, {
      method: "POST",
      body,
    })
  ).data;
}

export async function finalizeBill(
  orgId: string,
  branchId: string,
  billId: string,
): Promise<BillResponse> {
  return (
    await apiRequest<BillResponse>(`${base(orgId, branchId)}/bills/${billId}/finalize`, {
      method: "POST",
    })
  ).data;
}

export async function applyBillAdjustment(
  orgId: string,
  branchId: string,
  billId: string,
  body: {
    adjustment_type: "item_discount" | "bill_discount" | "manual_adjustment" | "service_charge_override";
    scope: "item" | "bill";
    bill_line_item_id?: string | null;
    calc_mode: "fixed" | "percent";
    input_value: string;
    reason: string;
  },
): Promise<BillResponse> {
  return (
    await apiRequest<BillResponse>(`${base(orgId, branchId)}/bills/${billId}/adjustments`, {
      method: "POST",
      body,
    })
  ).data;
}

export async function createBillSplits(
  orgId: string,
  branchId: string,
  billId: string,
  body: {
    split_mode: "equal" | "custom";
    equal_parts?: number;
    custom_splits?: Array<{ label: string; amount: string }>;
  },
): Promise<BillResponse> {
  return (
    await apiRequest<BillResponse>(`${base(orgId, branchId)}/bills/${billId}/splits`, {
      method: "POST",
      body,
    })
  ).data;
}

export async function recordCashPayment(
  orgId: string,
  branchId: string,
  billId: string,
  body: {
    bill_split_id?: string | null;
    amount_applied: string;
    amount_tendered: string;
    tip_amount: string;
    note?: string;
    idempotency_key: string;
  },
): Promise<{ transaction: PaymentTransactionResponse; receipt: ReceiptResponse }> {
  return (
    await apiRequest<{ transaction: PaymentTransactionResponse; receipt: ReceiptResponse }>(
      `${base(orgId, branchId)}/bills/${billId}/cash-payments`,
      { method: "POST", body },
    )
  ).data;
}

export async function listBillPayments(
  orgId: string,
  branchId: string,
  billId: string,
): Promise<{
  intents: PaymentIntentResponse[];
  transactions: PaymentTransactionResponse[];
  refunds: RefundResponse[];
}> {
  return (
    await apiRequest<{
      intents: PaymentIntentResponse[];
      transactions: PaymentTransactionResponse[];
      refunds: RefundResponse[];
    }>(`${base(orgId, branchId)}/bills/${billId}/payments`)
  ).data;
}

export async function listBillReceipts(
  orgId: string,
  branchId: string,
  billId: string,
): Promise<ReceiptResponse[]> {
  return (
    await apiRequest<ReceiptResponse[]>(`${base(orgId, branchId)}/bills/${billId}/receipts`)
  ).data;
}

export async function initiateRefund(
  orgId: string,
  branchId: string,
  billId: string,
  body: {
    payment_transaction_id: string;
    refund_type: "full" | "partial";
    method: "provider" | "cash";
    amount: string;
    tip_refund_amount: string;
    reason: string;
    idempotency_key: string;
  },
): Promise<RefundResponse> {
  return (
    await apiRequest<RefundResponse>(`${base(orgId, branchId)}/bills/${billId}/refunds`, {
      method: "POST",
      body,
    })
  ).data;
}

export async function reviewRefund(
  orgId: string,
  branchId: string,
  refundId: string,
  body: { decision: "approve" | "reject"; review_note?: string },
): Promise<RefundResponse> {
  return (
    await apiRequest<RefundResponse>(`${base(orgId, branchId)}/refunds/${refundId}/review`, {
      method: "POST",
      body,
    })
  ).data;
}

export async function listTaxCategories(
  orgId: string,
  branchId: string,
): Promise<TaxCategoryResponse[]> {
  return (
    await apiRequest<TaxCategoryResponse[]>(`${base(orgId, branchId)}/tax-categories`)
  ).data;
}

export async function createTaxCategory(
  orgId: string,
  branchId: string,
  body: { code: string; name: string; is_exempt?: boolean; is_zero_rated?: boolean },
): Promise<TaxCategoryResponse> {
  return (
    await apiRequest<TaxCategoryResponse>(`${base(orgId, branchId)}/tax-categories`, {
      method: "POST",
      body,
    })
  ).data;
}

export async function listTaxPolicies(
  orgId: string,
  branchId: string,
): Promise<TaxPolicyResponse[]> {
  return (
    await apiRequest<TaxPolicyResponse[]>(`${base(orgId, branchId)}/tax-policies`)
  ).data;
}

export async function createTaxPolicy(
  orgId: string,
  branchId: string,
  body: {
    name: string;
    jurisdiction_code: string;
    currency_code: string;
    tax_registration_number?: string;
    pricing_mode: "exclusive" | "inclusive";
    rounding_mode: "half_up" | "half_even";
    components: TaxComponentInput[];
    service_charge_enabled: boolean;
    service_charge_label: string;
    service_charge_percent: string;
    change_note?: string;
  },
): Promise<TaxPolicyResponse> {
  return (
    await apiRequest<TaxPolicyResponse>(`${base(orgId, branchId)}/tax-policies`, {
      method: "POST",
      body,
    })
  ).data;
}

export async function listLedgerEntries(
  orgId: string,
  branchId: string,
): Promise<LedgerEntryResponse[]> {
  return (
    await apiRequest<LedgerEntryResponse[]>(`${base(orgId, branchId)}/ledger?limit=100`)
  ).data;
}

export async function listReconciliations(
  orgId: string,
  branchId: string,
): Promise<ReconciliationResponse[]> {
  return (
    await apiRequest<ReconciliationResponse[]>(`${base(orgId, branchId)}/reconciliation`)
  ).data;
}

export async function runReconciliation(
  orgId: string,
  branchId: string,
  body: {
    source_type: "provider" | "cash_drawer" | "ledger_balance";
    period_start: string;
    period_end: string;
    actual_amount: string;
    notes?: string;
  },
): Promise<ReconciliationResponse> {
  return (
    await apiRequest<ReconciliationResponse>(`${base(orgId, branchId)}/reconciliation`, {
      method: "POST",
      body,
    })
  ).data;
}

export async function getFinancialOverview(
  orgId: string,
  branchId: string,
): Promise<FinancialOverviewResponse> {
  return (
    await apiRequest<FinancialOverviewResponse>(`${base(orgId, branchId)}/overview`)
  ).data;
}

// --- Guest Public Billing APIs (HttpOnly guest session cookie + CSRF) ---

export async function listGuestBills(): Promise<PublicBillResponse[]> {
  return guestRequest<PublicBillResponse[]>("/public/billing/bills");
}

export async function createGuestPaymentIntent(
  billRef: string,
  body: {
    payment_method: "upi" | "card" | "digital_other";
    bill_split_id?: string | null;
    amount?: string;
    tip_amount: string;
    idempotency_key: string;
  },
): Promise<PaymentIntentResponse> {
  return guestRequest<PaymentIntentResponse>(
    `/public/billing/bills/${encodeURIComponent(billRef)}/payment-intents`,
    { method: "POST", body },
  );
}

export async function listGuestPayments(): Promise<{
  intents: PaymentIntentResponse[];
  transactions: PaymentTransactionResponse[];
}> {
  return guestRequest<{
    intents: PaymentIntentResponse[];
    transactions: PaymentTransactionResponse[];
  }>("/public/billing/payments");
}

export async function listGuestReceipts(): Promise<ReceiptResponse[]> {
  return guestRequest<ReceiptResponse[]>("/public/billing/receipts");
}

export async function simulateSandboxWebhook(body: {
  provider_intent_id: string;
  event_type: "payment.succeeded" | "payment.failed" | "payment.expired";
  failure_reason?: string;
}): Promise<{ status: string; bill_status?: string; receipt_number?: string }> {
  return guestRequest<{ status: string; bill_status?: string; receipt_number?: string }>(
    "/payments/sandbox/simulate-webhook",
    { method: "POST", body },
  );
}
