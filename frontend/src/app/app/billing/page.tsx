"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useCallback, useEffect, useState } from "react";

import styles from "@/app/app/menus/menus.module.css";
import { Card } from "@/components/ui/Card";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { fetchMe } from "@/lib/api/auth";
import {
  applyBillAdjustment,
  createBillSplits,
  createTaxPolicy,
  finalizeBill,
  generateBill,
  getFinancialOverview,
  initiateRefund,
  listBillPayments,
  listBillReceipts,
  listBills,
  listLedgerEntries,
  listReconciliations,
  listTaxPolicies,
  recordCashPayment,
  reviewRefund,
  runReconciliation,
} from "@/lib/api/billing";
import { ApiClientError, apiRequest } from "@/lib/api/client";
import { listStaffOrders } from "@/lib/api/kitchen";
import { generateIdempotencyKey } from "@/features/customer-menu/cartPricing";
import type { MeResponse } from "@/types/auth";
import type {
  BillResponse,
  FinancialOverviewResponse,
  LedgerEntryResponse,
  PaymentIntentResponse,
  PaymentTransactionResponse,
  ReceiptResponse,
  ReconciliationResponse,
  RefundResponse,
  TaxPolicyResponse,
} from "@/types/billing";
import type { StaffOrderResponse } from "@/types/kitchen";
import type { BranchSummary } from "@/types/menu";

type TabKey = "bills" | "taxes" | "overview" | "ledger";

function billTone(status: string): "ok" | "warn" | "neutral" {
  if (status === "paid") return "ok";
  if (status === "finalized" || status === "partially_paid" || status === "draft") return "warn";
  return "neutral";
}

export default function BillingWorkspacePage() {
  const router = useRouter();
  const [me, setMe] = useState<MeResponse | null>(null);
  const [orgId, setOrgId] = useState("");
  const [branches, setBranches] = useState<BranchSummary[]>([]);
  const [branchId, setBranchId] = useState("");
  const [tab, setTab] = useState<TabKey>("bills");

  const [bills, setBills] = useState<BillResponse[]>([]);
  const [orders, setOrders] = useState<StaffOrderResponse[]>([]);
  const [selectedBillId, setSelectedBillId] = useState<string | null>(null);
  const [selectedOrderIds, setSelectedOrderIds] = useState<string[]>([]);
  const [billScope, setBillScope] = useState<
    "single_order" | "guest_session" | "table_consolidated"
  >("single_order");

  const [billPayments, setBillPayments] = useState<{
    intents: PaymentIntentResponse[];
    transactions: PaymentTransactionResponse[];
    refunds: RefundResponse[];
  }>({ intents: [], transactions: [], refunds: [] });
  const [billReceipts, setBillReceipts] = useState<ReceiptResponse[]>([]);

  // Actions state
  const [discountVal, setDiscountVal] = useState("10");
  const [discountReason, setDiscountReason] = useState("Guest courtesy discount");
  const [splitParts, setSplitParts] = useState("2");
  const [cashApplied, setCashApplied] = useState("");
  const [cashTendered, setCashTendered] = useState("");
  const [cashTip, setCashTip] = useState("0.00");
  const [refundAmount, setRefundAmount] = useState("");
  const refundReason = "Order adjustment refund";

  // Tax policy state
  const [policies, setPolicies] = useState<TaxPolicyResponse[]>([]);
  const [taxName, setTaxName] = useState("Branch GST Policy");
  const [jurisdiction, setJurisdiction] = useState("IN-KA");
  const [taxRegNo, setTaxRegNo] = useState("");
  const [pricingMode, setPricingMode] = useState<"exclusive" | "inclusive">("exclusive");
  const [cgstRate, setCgstRate] = useState("2.5000");
  const [sgstRate, setSgstRate] = useState("2.5000");
  const [svcEnabled, setSvcEnabled] = useState(false);
  const [svcPercent, setSvcPercent] = useState("0.0000");

  // Overview / ledger / reconciliation
  const [overview, setOverview] = useState<FinancialOverviewResponse | null>(null);
  const [overviewDenied, setOverviewDenied] = useState(false);
  const [ledger, setLedger] = useState<LedgerEntryResponse[]>([]);
  const [recons, setRecons] = useState<ReconciliationResponse[]>([]);
  const [reconActual, setReconActual] = useState("0.00");
  const [reconSource, setReconSource] = useState<"cash_drawer" | "provider" | "ledger_balance">(
    "cash_drawer",
  );

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadCore = useCallback(async (oId: string, bId: string) => {
    const [bList, oList, pList] = await Promise.all([
      listBills(oId, bId),
      listStaffOrders(oId, bId, { sort: "newest" }),
      listTaxPolicies(oId, bId),
    ]);
    setBills(bList);
    setOrders(oList);
    setPolicies(pList);
    setSelectedBillId((cur) => (cur && bList.some((b) => b.id === cur) ? cur : (bList[0]?.id ?? null)));
  }, []);

  const loadBillDetail = useCallback(async (oId: string, bId: string, billId: string) => {
    const [pay, rcpts] = await Promise.all([
      listBillPayments(oId, bId, billId),
      listBillReceipts(oId, bId, billId),
    ]);
    setBillPayments(pay);
    setBillReceipts(rcpts);
  }, []);

  const loadReports = useCallback(async (oId: string, bId: string) => {
    try {
      const [ov, led, rec] = await Promise.all([
        getFinancialOverview(oId, bId),
        listLedgerEntries(oId, bId),
        listReconciliations(oId, bId),
      ]);
      setOverview(ov);
      setLedger(led);
      setRecons(rec);
      setOverviewDenied(false);
    } catch (err) {
      if (err instanceof ApiClientError && err.status === 403) {
        setOverviewDenied(true);
      } else {
        setError(err instanceof ApiClientError ? err.message : "Failed to load financial reports.");
      }
    }
  }, []);

  useEffect(() => {
    let active = true;
    fetchMe()
      .then(async (meRes) => {
        if (!active) return;
        setMe(meRes);
        const firstOrg = meRes.memberships[0]?.organization_id ?? "";
        if (!firstOrg) {
          setLoading(false);
          return;
        }
        setOrgId(firstOrg);
        const brRes = await apiRequest<{ items: BranchSummary[] }>(
          `/organizations/${firstOrg}/branches?limit=100`,
        );
        if (!active) return;
        setBranches(brRes.data.items);
        const firstBr = brRes.data.items[0]?.id ?? "";
        setBranchId(firstBr);
        if (firstBr) {
          await loadCore(firstOrg, firstBr);
        }
      })
      .catch((err) => {
        if (!active) return;
        if (err instanceof ApiClientError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiClientError ? err.message : "Unable to load billing.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [router, loadCore]);

  useEffect(() => {
    if (!orgId || !branchId || !selectedBillId) return;
    let active = true;
    Promise.all([
      listBillPayments(orgId, branchId, selectedBillId),
      listBillReceipts(orgId, branchId, selectedBillId),
    ])
      .then(([pay, rcpts]) => {
        if (!active) return;
        setBillPayments(pay);
        setBillReceipts(rcpts);
      })
      .catch(() => {});
    return () => {
      active = false;
    };
  }, [orgId, branchId, selectedBillId]);

  const activeBill = bills.find((b) => b.id === selectedBillId) ?? null;
  const activeBranch = branches.find((b) => b.id === branchId);

  async function handleGenerateBill() {
    if (!orgId || !branchId || selectedOrderIds.length === 0) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const bill = await generateBill(orgId, branchId, {
        bill_scope: billScope,
        order_ids: selectedOrderIds,
        idempotency_key: `ui-bill-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`,
      });
      setNotice(`Generated draft bill ${bill.bill_number}.`);
      setSelectedOrderIds([]);
      await loadCore(orgId, branchId);
      setSelectedBillId(bill.id);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not generate bill.");
    } finally {
      setBusy(false);
    }
  }

  async function handleFinalize() {
    if (!orgId || !branchId || !activeBill) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await finalizeBill(orgId, branchId, activeBill.id);
      setNotice(`Finalized ${updated.bill_number}. Snapshot locked and ledger posted.`);
      await loadCore(orgId, branchId);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not finalize bill.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDiscount(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !branchId || !activeBill) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await applyBillAdjustment(orgId, branchId, activeBill.id, {
        adjustment_type: "bill_discount",
        scope: "bill",
        calc_mode: "percent",
        input_value: discountVal,
        reason: discountReason,
      });
      setNotice(`Applied ${discountVal}% bill discount.`);
      await loadCore(orgId, branchId);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Discount failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleEqualSplit() {
    if (!orgId || !branchId || !activeBill) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await createBillSplits(orgId, branchId, activeBill.id, {
        split_mode: "equal",
        equal_parts: Number(splitParts),
      });
      setNotice(`Bill split equally into ${splitParts} shares.`);
      await loadCore(orgId, branchId);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Split failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleCashPayment(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !branchId || !activeBill) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const amt = cashApplied.trim() || activeBill.outstanding_amount;
      const tend = cashTendered.trim() || (Number(amt) + Number(cashTip || "0")).toFixed(2);
      const res = await recordCashPayment(orgId, branchId, activeBill.id, {
        amount_applied: amt,
        amount_tendered: tend,
        tip_amount: cashTip.trim() || "0.00",
        idempotency_key: generateIdempotencyKey("ui-cash"),
      });
      setNotice(`Cash payment confirmed. Issued receipt ${res.receipt.receipt_number}.`);
      setCashApplied("");
      setCashTendered("");
      setCashTip("0.00");
      await loadCore(orgId, branchId);
      await loadBillDetail(orgId, branchId, activeBill.id);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Cash confirmation failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateTaxPolicy(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !branchId || !activeBranch) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const components = [];
      if (Number(cgstRate) > 0) {
        components.push({ code: "CGST", label: "CGST", rate_percent: cgstRate });
      }
      if (Number(sgstRate) > 0) {
        components.push({ code: "SGST", label: "SGST", rate_percent: sgstRate });
      }
      await createTaxPolicy(orgId, branchId, {
        name: taxName,
        jurisdiction_code: jurisdiction,
        currency_code: "INR",
        tax_registration_number: taxRegNo.trim() || undefined,
        pricing_mode: pricingMode,
        rounding_mode: "half_up",
        components,
        service_charge_enabled: svcEnabled,
        service_charge_label: "Service Charge",
        service_charge_percent: svcEnabled ? svcPercent : "0.0000",
        change_note: "Configured via billing workspace",
      });
      setNotice("Tax policy created and activated for new draft bills.");
      await loadCore(orgId, branchId);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Tax policy creation failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleRefundRequest(txnId: string) {
    if (!orgId || !branchId || !activeBill) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const rf = await initiateRefund(orgId, branchId, activeBill.id, {
        payment_transaction_id: txnId,
        refund_type: "partial",
        method: "cash",
        amount: refundAmount.trim() || "10.00",
        tip_refund_amount: "0.00",
        reason: refundReason,
        idempotency_key: generateIdempotencyKey("ui-rf"),
      });
      setNotice(`Refund request ${rf.refund_ref} created (pending approval).`);
      await loadBillDetail(orgId, branchId, activeBill.id);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Refund request failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleRefundReview(refundId: string, decision: "approve" | "reject") {
    if (!orgId || !branchId || !activeBill) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const rf = await reviewRefund(orgId, branchId, refundId, {
        decision,
        review_note: `Reviewed in billing workspace (${decision})`,
      });
      setNotice(`Refund ${rf.refund_ref}: ${rf.status}.`);
      await loadCore(orgId, branchId);
      await loadBillDetail(orgId, branchId, activeBill.id);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Refund review failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleRunRecon(e: FormEvent) {
    e.preventDefault();
    if (!orgId || !branchId) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const now = new Date();
      const start = new Date(now.getTime() - 24 * 3600 * 1000);
      const rec = await runReconciliation(orgId, branchId, {
        source_type: reconSource,
        period_start: start.toISOString(),
        period_end: now.toISOString(),
        actual_amount: reconActual,
      });
      setNotice(`Reconciliation recorded: ${rec.status} (diff ${rec.difference_amount}).`);
      await loadReports(orgId, branchId);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Reconciliation failed.");
    } finally {
      setBusy(false);
    }
  }

  if (loading) {
    return (
      <div className={styles.page}>
        <p className={styles.muted}>Loading billing workspace…</p>
      </div>
    );
  }

  return (
    <div className={styles.page}>
      <header className={styles.topBar}>
        <div>
          <p className={styles.eyebrow}>MYSA WHITE · Financial Operations</p>
          <h1 className={styles.title}>Billing, Payments &amp; Financial Ledger</h1>
        </div>
        <div className={styles.actions}>
          <Link href="/app/orders" className={styles.secondaryBtn}>
            Orders
          </Link>
          <Link href="/app" className={styles.secondaryBtn}>
            Workspace
          </Link>
        </div>
      </header>

      {!me || branches.length === 0 ? (
        <Card>
          <p className={styles.muted}>Complete venue onboarding to manage billing.</p>
        </Card>
      ) : (
        <>
          {error ? (
            <div className={styles.alertError} role="alert">
              {error}
            </div>
          ) : null}
          {notice ? (
            <div className={styles.alertOk} role="status">
              {notice}
            </div>
          ) : null}

          <div style={{ display: "flex", gap: "0.5rem", marginBottom: "1rem", flexWrap: "wrap" }}>
            <button
              type="button"
              className={tab === "bills" ? styles.primaryBtn : styles.secondaryBtn}
              onClick={() => setTab("bills")}
            >
              Bills &amp; Payments
            </button>
            <button
              type="button"
              className={tab === "taxes" ? styles.primaryBtn : styles.secondaryBtn}
              onClick={() => setTab("taxes")}
            >
              Tax Policies
            </button>
            <button
              type="button"
              className={tab === "overview" ? styles.primaryBtn : styles.secondaryBtn}
              onClick={() => {
                setTab("overview");
                if (orgId && branchId) loadReports(orgId, branchId);
              }}
            >
              Owner Financial Overview
            </button>
            <button
              type="button"
              className={tab === "ledger" ? styles.primaryBtn : styles.secondaryBtn}
              onClick={() => {
                setTab("ledger");
                if (orgId && branchId) loadReports(orgId, branchId);
              }}
            >
              Ledger &amp; Reconciliation
            </button>
          </div>

          {tab === "bills" ? (
            <div style={{ display: "grid", gap: "1rem" }}>
              <Card>
                <h2 className={styles.cardTitle}>Generate Bill from Eligible Orders</h2>
                <div style={{ display: "flex", gap: "0.75rem", flexWrap: "wrap", marginTop: "0.5rem" }}>
                  <select
                    className={styles.input}
                    style={{ maxWidth: 220 }}
                    value={billScope}
                    onChange={(e) =>
                      setBillScope(
                        e.target.value as
                          | "single_order"
                          | "guest_session"
                          | "table_consolidated",
                      )
                    }
                  >
                    <option value="single_order">Single order bill</option>
                    <option value="guest_session">Guest session bill</option>
                    <option value="table_consolidated">Consolidated table bill</option>
                  </select>
                  <button
                    type="button"
                    className={styles.primaryBtn}
                    disabled={busy || selectedOrderIds.length === 0}
                    onClick={handleGenerateBill}
                  >
                    Generate Draft Bill ({selectedOrderIds.length})
                  </button>
                </div>
                <div style={{ display: "grid", gap: "0.35rem", marginTop: "0.75rem" }}>
                  {orders
                    .filter(
                      (o) =>
                        o.status !== "awaiting_confirmation" && o.status !== "cancelled",
                    )
                    .map((o) => (
                      <label
                        key={o.id}
                        style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}
                      >
                        <input
                          type="checkbox"
                          checked={selectedOrderIds.includes(o.id)}
                          onChange={(e) =>
                            setSelectedOrderIds((prev) =>
                              e.target.checked
                                ? [...prev, o.id]
                                : prev.filter((id) => id !== o.id),
                            )
                          }
                        />
                        <span>
                          {o.order_number} · {o.status} · INR {o.total_amount}
                        </span>
                      </label>
                    ))}
                </div>
              </Card>

              <div style={{ display: "grid", gridTemplateColumns: "1fr 2fr", gap: "1rem" }}>
                <Card>
                  <h2 className={styles.cardTitle}>Bills ({bills.length})</h2>
                  <div style={{ display: "grid", gap: "0.5rem", marginTop: "0.5rem" }}>
                    {bills.length === 0 ? (
                      <p className={styles.muted}>No bills generated yet.</p>
                    ) : (
                      bills.map((b) => (
                        <button
                          key={b.id}
                          type="button"
                          onClick={() => setSelectedBillId(b.id)}
                          style={{
                            textAlign: "left",
                            padding: "0.65rem",
                            borderRadius: 8,
                            border:
                              activeBill?.id === b.id
                                ? "2px solid var(--color-champagne)"
                                : "1px solid rgba(40,36,32,0.14)",
                            background: "var(--color-surface)",
                            cursor: "pointer",
                          }}
                        >
                          <div style={{ display: "flex", justifyContent: "space-between" }}>
                            <strong>{b.bill_number}</strong>
                            <StatusBadge tone={billTone(b.status)} label={b.status} />
                          </div>
                          <div className={styles.muted}>
                            {b.bill_scope} · {b.currency_code} {b.grand_total_amount} · Due{" "}
                            {b.outstanding_amount}
                          </div>
                        </button>
                      ))
                    )}
                  </div>
                </Card>

                <Card>
                  {!activeBill ? (
                    <p className={styles.muted}>Select a bill to inspect details and settle.</p>
                  ) : (
                    <div style={{ display: "grid", gap: "0.75rem" }}>
                      <div style={{ display: "flex", justifyContent: "space-between" }}>
                        <div>
                          <h2 className={styles.cardTitle}>{activeBill.bill_number}</h2>
                          <p className={styles.muted}>
                            {activeBill.venue_name_snapshot} · {activeBill.bill_scope} · Taxes:{" "}
                            {activeBill.tax_configured ? "Configured" : "None configured"}
                          </p>
                        </div>
                        <StatusBadge tone={billTone(activeBill.status)} label={activeBill.status} />
                      </div>

                      <div>
                        {activeBill.lines.map((ln) => (
                          <div
                            key={ln.id}
                            style={{ display: "flex", justifyContent: "space-between" }}
                          >
                            <span>
                              {ln.quantity_billed} × {ln.item_name_snapshot}
                              {ln.quantity_cancelled_pre_dispatch > 0
                                ? ` (${ln.quantity_cancelled_pre_dispatch} cancelled)`
                                : ""}
                            </span>
                            <span>
                              {activeBill.currency_code} {ln.line_subtotal}
                            </span>
                          </div>
                        ))}
                      </div>

                      <div style={{ borderTop: "1px solid rgba(40,36,32,0.12)", paddingTop: "0.5rem" }}>
                        <div>
                          Subtotal: {activeBill.currency_code} {activeBill.subtotal_amount} ·
                          Discounts: {activeBill.discount_amount} · Tax: {activeBill.tax_amount} ·
                          Service Charge: {activeBill.service_charge_amount}
                        </div>
                        <strong>
                          Grand Total: {activeBill.currency_code} {activeBill.grand_total_amount} ·
                          Paid: {activeBill.paid_amount} · Outstanding:{" "}
                          {activeBill.outstanding_amount} · Tips: {activeBill.tip_amount}
                        </strong>
                      </div>

                      {activeBill.status === "draft" ? (
                        <div style={{ display: "grid", gap: "0.5rem" }}>
                          <form onSubmit={handleDiscount} style={{ display: "flex", gap: "0.5rem" }}>
                            <input
                              className={styles.input}
                              style={{ maxWidth: 100 }}
                              value={discountVal}
                              onChange={(e) => setDiscountVal(e.target.value)}
                              aria-label="Discount percent"
                            />
                            <input
                              className={styles.input}
                              value={discountReason}
                              onChange={(e) => setDiscountReason(e.target.value)}
                              aria-label="Discount reason"
                            />
                            <button type="submit" className={styles.secondaryBtn} disabled={busy}>
                              Apply % Discount
                            </button>
                          </form>
                          <button
                            type="button"
                            className={styles.primaryBtn}
                            disabled={busy}
                            onClick={handleFinalize}
                          >
                            Finalize Bill &amp; Post Ledger
                          </button>
                        </div>
                      ) : null}

                      {(activeBill.status === "finalized" ||
                        activeBill.status === "draft") &&
                      activeBill.paid_amount === "0.00" ? (
                        <div style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                          <input
                            className={styles.input}
                            style={{ maxWidth: 90 }}
                            value={splitParts}
                            onChange={(e) => setSplitParts(e.target.value)}
                            aria-label="Equal split parts"
                          />
                          <button
                            type="button"
                            className={styles.secondaryBtn}
                            disabled={busy}
                            onClick={handleEqualSplit}
                          >
                            Split Equally
                          </button>
                        </div>
                      ) : null}

                      {activeBill.splits.length > 0 ? (
                        <div>
                          <strong>Splits:</strong>
                          {activeBill.splits.map((sp) => (
                            <div key={sp.id}>
                              {sp.label}: {activeBill.currency_code} {sp.allocated_amount} (Paid{" "}
                              {sp.paid_amount}, {sp.status})
                            </div>
                          ))}
                        </div>
                      ) : null}

                      {(activeBill.status === "finalized" ||
                        activeBill.status === "partially_paid") ? (
                        <form
                          onSubmit={handleCashPayment}
                          style={{
                            display: "flex",
                            gap: "0.5rem",
                            flexWrap: "wrap",
                            borderTop: "1px solid rgba(40,36,32,0.12)",
                            paddingTop: "0.5rem",
                          }}
                        >
                          <input
                            className={styles.input}
                            style={{ maxWidth: 140 }}
                            placeholder={`Amount (${activeBill.outstanding_amount})`}
                            value={cashApplied}
                            onChange={(e) => setCashApplied(e.target.value)}
                            aria-label="Cash amount applied"
                          />
                          <input
                            className={styles.input}
                            style={{ maxWidth: 140 }}
                            placeholder="Tendered"
                            value={cashTendered}
                            onChange={(e) => setCashTendered(e.target.value)}
                            aria-label="Cash tendered"
                          />
                          <input
                            className={styles.input}
                            style={{ maxWidth: 100 }}
                            placeholder="Tip"
                            value={cashTip}
                            onChange={(e) => setCashTip(e.target.value)}
                            aria-label="Cash tip"
                          />
                          <button type="submit" className={styles.primaryBtn} disabled={busy}>
                            Confirm Cash Payment
                          </button>
                        </form>
                      ) : null}

                      {billPayments.transactions.length > 0 ? (
                        <div style={{ borderTop: "1px solid rgba(40,36,32,0.12)", paddingTop: "0.5rem" }}>
                          <strong>Transactions &amp; Refunds:</strong>
                          {billPayments.transactions.map((t) => (
                            <div
                              key={t.id}
                              style={{
                                display: "flex",
                                justifyContent: "space-between",
                                alignItems: "center",
                                gap: "0.5rem",
                              }}
                            >
                              <span>
                                {t.transaction_ref} · {t.payment_method} · {t.currency_code}{" "}
                                {t.total_amount} ({t.status})
                              </span>
                              <div style={{ display: "flex", gap: "0.35rem" }}>
                                <input
                                  className={styles.input}
                                  style={{ maxWidth: 80 }}
                                  placeholder="Refund"
                                  value={refundAmount}
                                  onChange={(e) => setRefundAmount(e.target.value)}
                                />
                                <button
                                  type="button"
                                  className={styles.secondaryBtn}
                                  disabled={busy}
                                  onClick={() => handleRefundRequest(t.id)}
                                >
                                  Request Refund
                                </button>
                              </div>
                            </div>
                          ))}
                          {billPayments.refunds.map((rf) => (
                            <div
                              key={rf.id}
                              style={{
                                display: "flex",
                                justifyContent: "space-between",
                                marginTop: "0.35rem",
                              }}
                            >
                              <span>
                                {rf.refund_ref} · {rf.currency_code} {rf.amount} ({rf.status})
                              </span>
                              {rf.status === "requested" ? (
                                <div style={{ display: "flex", gap: "0.35rem" }}>
                                  <button
                                    type="button"
                                    className={styles.primaryBtn}
                                    disabled={busy}
                                    onClick={() => handleRefundReview(rf.id, "approve")}
                                  >
                                    Approve
                                  </button>
                                  <button
                                    type="button"
                                    className={styles.secondaryBtn}
                                    disabled={busy}
                                    onClick={() => handleRefundReview(rf.id, "reject")}
                                  >
                                    Reject
                                  </button>
                                </div>
                              ) : null}
                            </div>
                          ))}
                        </div>
                      ) : null}

                      {billReceipts.length > 0 ? (
                        <div style={{ borderTop: "1px solid rgba(40,36,32,0.12)", paddingTop: "0.5rem" }}>
                          <strong>Immutable Receipts:</strong>
                          {billReceipts.map((r) => (
                            <div key={r.id}>
                              {r.receipt_number} · {r.receipt_type} · Paid{" "}
                              {String(r.snapshot_json.paid_amount ?? "")}
                            </div>
                          ))}
                        </div>
                      ) : null}
                    </div>
                  )}
                </Card>
              </div>
            </div>
          ) : null}

          {tab === "taxes" ? (
            <div style={{ display: "grid", gap: "1rem" }}>
              <Card>
                <h2 className={styles.cardTitle}>Create Configurable Tax Policy</h2>
                <p className={styles.muted}>
                  Configure rates verified by your tax professional. No statutory GST rate is
                  hardcoded by MYSA.
                </p>
                <form
                  onSubmit={handleCreateTaxPolicy}
                  style={{ display: "grid", gap: "0.6rem", maxWidth: 520, marginTop: "0.75rem" }}
                >
                  <input
                    className={styles.input}
                    value={taxName}
                    onChange={(e) => setTaxName(e.target.value)}
                    placeholder="Policy name"
                    required
                  />
                  <div style={{ display: "flex", gap: "0.5rem" }}>
                    <input
                      className={styles.input}
                      value={jurisdiction}
                      onChange={(e) => setJurisdiction(e.target.value)}
                      placeholder="Jurisdiction (e.g. IN-KA)"
                      required
                    />
                    <input
                      className={styles.input}
                      value={taxRegNo}
                      onChange={(e) => setTaxRegNo(e.target.value)}
                      placeholder="GST/Tax reg (optional)"
                    />
                  </div>
                  <select
                    className={styles.input}
                    value={pricingMode}
                    onChange={(e) => setPricingMode(e.target.value as "exclusive" | "inclusive")}
                  >
                    <option value="exclusive">Exclusive (tax added on top)</option>
                    <option value="inclusive">Inclusive (tax extracted from price)</option>
                  </select>
                  <div style={{ display: "flex", gap: "0.5rem" }}>
                    <label style={{ flex: 1 }}>
                      CGST %
                      <input
                        className={styles.input}
                        value={cgstRate}
                        onChange={(e) => setCgstRate(e.target.value)}
                      />
                    </label>
                    <label style={{ flex: 1 }}>
                      SGST %
                      <input
                        className={styles.input}
                        value={sgstRate}
                        onChange={(e) => setSgstRate(e.target.value)}
                      />
                    </label>
                  </div>
                  <label style={{ display: "flex", gap: "0.5rem", alignItems: "center" }}>
                    <input
                      type="checkbox"
                      checked={svcEnabled}
                      onChange={(e) => setSvcEnabled(e.target.checked)}
                    />
                    Enable optional Service Charge
                  </label>
                  {svcEnabled ? (
                    <input
                      className={styles.input}
                      value={svcPercent}
                      onChange={(e) => setSvcPercent(e.target.value)}
                      placeholder="Service charge %"
                    />
                  ) : null}
                  <button type="submit" className={styles.primaryBtn} disabled={busy}>
                    Save &amp; Activate Tax Policy
                  </button>
                </form>
              </Card>

              <Card>
                <h2 className={styles.cardTitle}>Configured Policies ({policies.length})</h2>
                {policies.map((p) => (
                  <div key={p.id} style={{ padding: "0.5rem 0", borderBottom: "1px solid rgba(40,36,32,0.1)" }}>
                    <strong>
                      {p.name} ({p.jurisdiction_code}) · {p.pricing_mode} ·{" "}
                      {p.is_active ? "Active" : "Inactive"}
                    </strong>
                    {p.versions.map((v) => (
                      <div key={v.id} className={styles.muted}>
                        v{v.version_number}:{" "}
                        {v.components.map((c) => `${c.code} ${c.rate_percent}%`).join(" + ") ||
                          "0% / exempt"}{" "}
                        {v.service_charge_enabled
                          ? `· ${v.service_charge_label} ${v.service_charge_percent}%`
                          : ""}
                      </div>
                    ))}
                  </div>
                ))}
              </Card>
            </div>
          ) : null}

          {tab === "overview" ? (
            <Card>
              <h2 className={styles.cardTitle}>Owner Financial Overview (Verified Records Only)</h2>
              {overviewDenied ? (
                <p className={styles.muted}>
                  You do not have permission (`billing.reports.view`) to view owner financial
                  reports.
                </p>
              ) : !overview ? (
                <p className={styles.muted}>Loading…</p>
              ) : (
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(180px, 1fr))", gap: "0.75rem", marginTop: "0.75rem" }}>
                  <div><span className={styles.muted}>Ordered (Unbilled)</span><div><strong>{overview.currency_code} {overview.ordered_revenue_not_billed}</strong></div></div>
                  <div><span className={styles.muted}>Gross Billed</span><div><strong>{overview.currency_code} {overview.gross_billed_amount}</strong></div></div>
                  <div><span className={styles.muted}>Discounts</span><div><strong>{overview.currency_code} {overview.discounts_total}</strong></div></div>
                  <div><span className={styles.muted}>Tax Collected</span><div><strong>{overview.currency_code} {overview.tax_collected}</strong></div></div>
                  <div><span className={styles.muted}>Service Charge</span><div><strong>{overview.currency_code} {overview.service_charge_total}</strong></div></div>
                  <div><span className={styles.muted}>Tips (Separate)</span><div><strong>{overview.currency_code} {overview.tips_collected}</strong></div></div>
                  <div><span className={styles.muted}>Cash Collected</span><div><strong>{overview.currency_code} {overview.cash_collected}</strong></div></div>
                  <div><span className={styles.muted}>Digital Collected</span><div><strong>{overview.currency_code} {overview.digital_collected}</strong></div></div>
                  <div><span className={styles.muted}>Refunds</span><div><strong>{overview.currency_code} {overview.refunds_total}</strong></div></div>
                  <div><span className={styles.muted}>Outstanding</span><div><strong>{overview.currency_code} {overview.outstanding_balances}</strong></div></div>
                  <div><span className={styles.muted}>Net Collected</span><div><strong>{overview.currency_code} {overview.net_collected_amount}</strong></div></div>
                  <div><span className={styles.muted}>Ledger Balanced</span><div><strong>{overview.ledger_balanced ? "YES" : "NO"}</strong></div></div>
                </div>
              )}
            </Card>
          ) : null}

          {tab === "ledger" ? (
            <div style={{ display: "grid", gap: "1rem" }}>
              <Card>
                <h2 className={styles.cardTitle}>Run Reconciliation Check</h2>
                <form onSubmit={handleRunRecon} style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", marginTop: "0.5rem" }}>
                  <select
                    className={styles.input}
                    style={{ maxWidth: 180 }}
                    value={reconSource}
                    onChange={(e) =>
                      setReconSource(
                        e.target.value as "cash_drawer" | "provider" | "ledger_balance",
                      )
                    }
                  >
                    <option value="cash_drawer">Cash drawer</option>
                    <option value="provider">Digital provider</option>
                    <option value="ledger_balance">Ledger balance</option>
                  </select>
                  <input
                    className={styles.input}
                    style={{ maxWidth: 140 }}
                    value={reconActual}
                    onChange={(e) => setReconActual(e.target.value)}
                    placeholder="Actual amount"
                  />
                  <button type="submit" className={styles.primaryBtn} disabled={busy}>
                    Record Check
                  </button>
                </form>
                {recons.map((r) => (
                  <div key={r.id} style={{ marginTop: "0.5rem" }}>
                    {r.source_type}: expected {r.expected_amount}, actual {r.actual_amount}, diff{" "}
                    {r.difference_amount} ({r.status})
                  </div>
                ))}
              </Card>

              <Card>
                <h2 className={styles.cardTitle}>Append-Only Double-Entry Ledger ({ledger.length})</h2>
                <div style={{ display: "grid", gap: "0.3rem", marginTop: "0.5rem", fontSize: "0.85rem" }}>
                  {ledger.map((e) => (
                    <div key={e.id} style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem" }}>
                      <span>
                        {e.account_code} · {e.description}
                      </span>
                      <span>
                        {e.debit_amount !== "0.00" ? `DR ${e.debit_amount}` : `CR ${e.credit_amount}`}
                      </span>
                    </div>
                  ))}
                </div>
              </Card>
            </div>
          ) : null}
        </>
      )}
    </div>
  );
}
