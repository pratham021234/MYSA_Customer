"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiClientError } from "@/lib/api/client";
import {
  createGuestPaymentIntent,
  listGuestBills,
  listGuestPayments,
  listGuestReceipts,
  simulateSandboxWebhook,
} from "@/lib/api/billing";
import type {
  PaymentIntentResponse,
  PaymentTransactionResponse,
  PublicBillResponse,
  ReceiptResponse,
} from "@/types/billing";

import { generateIdempotencyKey } from "./cartPricing";
import styles from "./CustomerMenuView.module.css";

interface CustomerBillingPanelProps {
  currencyFallback: string;
}

export function CustomerBillingPanel({ currencyFallback }: CustomerBillingPanelProps) {
  const [bills, setBills] = useState<PublicBillResponse[]>([]);
  const [intents, setIntents] = useState<PaymentIntentResponse[]>([]);
  const [txns, setTxns] = useState<PaymentTransactionResponse[]>([]);
  const [receipts, setReceipts] = useState<ReceiptResponse[]>([]);

  const [selectedBillRef, setSelectedBillRef] = useState<string>("");
  const [selectedSplitId, setSelectedSplitId] = useState<string>("");
  const [tipAmount, setTipAmount] = useState<string>("0.00");
  const [customAmount, setCustomAmount] = useState<string>("");
  const [method, setMethod] = useState<"upi" | "card">("upi");

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadBilling = useCallback(async () => {
    try {
      const [bList, payRes, rcptList] = await Promise.all([
        listGuestBills(),
        listGuestPayments(),
        listGuestReceipts(),
      ]);
      setBills(bList);
      setIntents(payRes.intents);
      setTxns(payRes.transactions);
      setReceipts(rcptList);
      setSelectedBillRef((cur) => cur || (bList[0]?.bill_ref ?? ""));
      setError(null);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not load billing.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let active = true;
    Promise.all([listGuestBills(), listGuestPayments(), listGuestReceipts()])
      .then(([bList, payRes, rcptList]) => {
        if (!active) return;
        setBills(bList);
        setIntents(payRes.intents);
        setTxns(payRes.transactions);
        setReceipts(rcptList);
        setSelectedBillRef((cur) => cur || (bList[0]?.bill_ref ?? ""));
        setError(null);
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof ApiClientError ? err.message : "Could not load billing.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const activeBill = bills.find((b) => b.bill_ref === selectedBillRef) ?? bills[0] ?? null;

  function applyTipPercent(pctStr: string) {
    if (!activeBill) return;
    const baseNum = Number(customAmount || activeBill.outstanding_amount || "0");
    const pct = Number(pctStr);
    if (!Number.isFinite(baseNum) || !Number.isFinite(pct) || pct <= 0) {
      setTipAmount("0.00");
      return;
    }
    setTipAmount(((baseNum * pct) / 100).toFixed(2));
  }

  async function handleStartPayment() {
    if (!activeBill) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const pi = await createGuestPaymentIntent(activeBill.bill_ref, {
        payment_method: method,
        bill_split_id: selectedSplitId || null,
        amount: customAmount.trim() || undefined,
        tip_amount: tipAmount.trim() || "0.00",
        idempotency_key: generateIdempotencyKey("pi"),
      });
      setNotice(
        `Payment initiated (${pi.intent_ref}). Status is "${pi.status}" — bill is NOT paid until verified by the payment provider.`,
      );
      await loadBilling();
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not initiate payment.");
    } finally {
      setBusy(false);
    }
  }

  async function handleSandboxCallback(
    providerIntentId: string,
    eventType: "payment.succeeded" | "payment.failed",
  ) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const res = await simulateSandboxWebhook({
        provider_intent_id: providerIntentId,
        event_type: eventType,
        failure_reason:
          eventType === "payment.failed" ? "Sandbox customer declined payment." : undefined,
      });
      setNotice(
        eventType === "payment.succeeded"
          ? `Signed webhook verified! Bill status: ${res.bill_status ?? "updated"}${res.receipt_number ? ` · Receipt ${res.receipt_number}` : ""}.`
          : `Signed failure webhook processed. Bill remains unpaid.`,
      );
      await loadBilling();
    } catch (err) {
      setError(
        err instanceof ApiClientError ? err.message : "Could not process sandbox callback.",
      );
    } finally {
      setBusy(false);
    }
  }

  if (loading) {
    return (
      <div className={styles.stateCard}>
        <p className={styles.venueMeta}>Loading your bill…</p>
      </div>
    );
  }

  return (
    <div style={{ display: "grid", gap: "1rem" }}>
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

      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
        <h2 className={styles.categoryTitle}>My Bill &amp; Receipts</h2>
        <button type="button" className={styles.secondaryBtn} onClick={loadBilling}>
          Refresh
        </button>
      </div>

      {bills.length === 0 ? (
        <div className={styles.stateCard}>
          <h3 className={styles.itemName}>No bill generated yet</h3>
          <p className={styles.venueMeta}>
            Ask your server when you are ready for the bill. Your itemized charges and receipt
            will appear here.
          </p>
        </div>
      ) : (
        <>
          {bills.length > 1 ? (
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
              {bills.map((b) => (
                <button
                  key={b.bill_ref}
                  type="button"
                  className={
                    activeBill?.bill_ref === b.bill_ref
                      ? styles.catChipActive
                      : styles.catChip
                  }
                  onClick={() => setSelectedBillRef(b.bill_ref)}
                >
                  {b.bill_number}
                </button>
              ))}
            </div>
          ) : null}

          {activeBill ? (
            <div className={styles.stateCard} style={{ textAlign: "left" }}>
              <div className={styles.itemHeader}>
                <div>
                  <h3 className={styles.itemName}>{activeBill.bill_number}</h3>
                  <p className={styles.venueMeta}>
                    {activeBill.venue_name_snapshot} · {activeBill.branch_name_snapshot}
                    {activeBill.tax_registration_snapshot
                      ? ` · Tax ID: ${activeBill.tax_registration_snapshot}`
                      : ""}
                  </p>
                </div>
                <span className={`${styles.pill} ${styles.pillAccent}`}>
                  {activeBill.status.replace(/_/g, " ")}
                </span>
              </div>

              <div style={{ display: "grid", gap: "0.45rem", marginTop: "0.75rem" }}>
                {activeBill.lines.map((ln) => (
                  <div
                    key={ln.id}
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      fontSize: "0.9rem",
                    }}
                  >
                    <span>
                      {ln.quantity_billed} × {ln.item_name_snapshot}
                      {ln.variant_name_snapshot ? ` (${ln.variant_name_snapshot})` : ""}
                    </span>
                    <span>
                      {activeBill.currency_code} {ln.line_subtotal}
                    </span>
                  </div>
                ))}
              </div>

              <hr
                style={{
                  border: "none",
                  borderTop: "1px solid rgba(40,36,32,0.12)",
                  margin: "0.85rem 0",
                }}
              />

              <div style={{ display: "grid", gap: "0.25rem", fontSize: "0.9rem" }}>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span>Subtotal</span>
                  <span>
                    {activeBill.currency_code} {activeBill.subtotal_amount}
                  </span>
                </div>
                {activeBill.discount_amount !== "0.00" ? (
                  <div style={{ display: "flex", justifyContent: "space-between" }}>
                    <span>Discounts</span>
                    <span>
                      −{activeBill.currency_code} {activeBill.discount_amount}
                    </span>
                  </div>
                ) : null}
                {activeBill.tax_configured ? (
                  activeBill.tax_breakdown.map((tb, idx) => (
                    <div
                      key={`${tb.code}-${idx}`}
                      style={{ display: "flex", justifyContent: "space-between" }}
                    >
                      <span>
                        {tb.label} ({Number(tb.rate_percent)}%)
                      </span>
                      <span>
                        {activeBill.currency_code} {tb.tax_amount}
                      </span>
                    </div>
                  ))
                ) : (
                  <p className={styles.venueMeta}>No tax policy configured for this bill.</p>
                )}
                {activeBill.service_charge_enabled ? (
                  <div style={{ display: "flex", justifyContent: "space-between" }}>
                    <span>{activeBill.service_charge_label ?? "Service Charge"}</span>
                    <span>
                      {activeBill.currency_code} {activeBill.service_charge_amount}
                    </span>
                  </div>
                ) : null}
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    fontWeight: 700,
                    marginTop: "0.35rem",
                  }}
                >
                  <span>Bill Total</span>
                  <span>
                    {activeBill.currency_code} {activeBill.grand_total_amount}
                  </span>
                </div>
                <div style={{ display: "flex", justifyContent: "space-between" }}>
                  <span>Paid (verified)</span>
                  <span>
                    {activeBill.currency_code} {activeBill.paid_amount}
                  </span>
                </div>
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    fontWeight: 600,
                  }}
                >
                  <span>Outstanding balance</span>
                  <span>
                    {activeBill.currency_code} {activeBill.outstanding_amount}
                  </span>
                </div>
                {activeBill.tip_amount !== "0.00" ? (
                  <div style={{ display: "flex", justifyContent: "space-between" }}>
                    <span>Tips recorded separately</span>
                    <span>
                      {activeBill.currency_code} {activeBill.tip_amount}
                    </span>
                  </div>
                ) : null}
              </div>

              {activeBill.splits.length > 0 ? (
                <div style={{ marginTop: "0.85rem" }}>
                  <p className={styles.infoLabel}>Split shares</p>
                  <div style={{ display: "grid", gap: "0.35rem", marginTop: "0.35rem" }}>
                    {activeBill.splits.map((sp) => (
                      <label
                        key={sp.id}
                        className={styles.variantRow}
                        style={{ cursor: "pointer" }}
                      >
                        <span>
                          <input
                            type="radio"
                            name="splitShare"
                            checked={selectedSplitId === sp.id}
                            disabled={sp.status === "paid"}
                            onChange={() => {
                              setSelectedSplitId(sp.id);
                              setCustomAmount(sp.remaining_amount);
                            }}
                          />{" "}
                          {sp.label} ({sp.status})
                        </span>
                        <span>
                          {activeBill.currency_code} {sp.remaining_amount} left
                        </span>
                      </label>
                    ))}
                  </div>
                </div>
              ) : null}

              {activeBill.status === "finalized" || activeBill.status === "partially_paid" ? (
                <div style={{ marginTop: "1rem", display: "grid", gap: "0.6rem" }}>
                  <p className={styles.infoLabel}>Optional Tip (not compulsory)</p>
                  <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
                    <button
                      type="button"
                      className={tipAmount === "0.00" ? styles.catChipActive : styles.catChip}
                      onClick={() => setTipAmount("0.00")}
                    >
                      No tip
                    </button>
                    {activeBill.tip_suggestions_percent.map((pct) => (
                      <button
                        key={pct}
                        type="button"
                        className={styles.catChip}
                        onClick={() => applyTipPercent(pct)}
                      >
                        {pct}%
                      </button>
                    ))}
                    <input
                      type="text"
                      className={styles.searchInput}
                      style={{ maxWidth: 120 }}
                      aria-label="Custom tip amount"
                      value={tipAmount}
                      onChange={(e) => setTipAmount(e.target.value)}
                      placeholder="0.00"
                    />
                  </div>

                  <label className={styles.infoLabel}>
                    Pay amount ({activeBill.currency_code}, leave blank for full remaining balance)
                    <input
                      type="text"
                      className={styles.searchInput}
                      value={customAmount}
                      onChange={(e) => setCustomAmount(e.target.value)}
                      placeholder={activeBill.outstanding_amount}
                    />
                  </label>

                  {activeBill.digital_payments_available ? (
                    <>
                      <div style={{ display: "flex", gap: "0.5rem" }}>
                        <button
                          type="button"
                          className={method === "upi" ? styles.catChipActive : styles.catChip}
                          onClick={() => setMethod("upi")}
                        >
                          UPI
                        </button>
                        <button
                          type="button"
                          className={method === "card" ? styles.catChipActive : styles.catChip}
                          onClick={() => setMethod("card")}
                        >
                          Card
                        </button>
                      </div>
                      <button
                        type="button"
                        className={styles.primaryBtn}
                        disabled={busy}
                        onClick={handleStartPayment}
                      >
                        {busy
                          ? "Initiating…"
                          : `Pay via ${method.toUpperCase()} (${activeBill.payment_provider_code})`}
                      </button>
                    </>
                  ) : (
                    <p className={styles.venueMeta}>
                      Digital payments are not configured for this venue yet. Please settle by
                      cash with your server.
                    </p>
                  )}
                </div>
              ) : null}
            </div>
          ) : null}
        </>
      )}

      {intents.length > 0 ? (
        <div className={styles.stateCard} style={{ textAlign: "left" }}>
          <h3 className={styles.itemName}>My Payment Attempts</h3>
          <div style={{ display: "grid", gap: "0.6rem", marginTop: "0.5rem" }}>
            {intents.map((pi) => (
              <div
                key={pi.id}
                style={{
                  border: "1px solid rgba(40,36,32,0.12)",
                  borderRadius: 8,
                  padding: "0.6rem",
                }}
              >
                <div className={styles.itemHeader}>
                  <strong>{pi.intent_ref}</strong>
                  <span className={styles.pill}>{pi.status}</span>
                </div>
                <p className={styles.venueMeta}>
                  {pi.payment_method.toUpperCase()} · {pi.currency_code} {pi.amount}
                  {pi.tip_amount !== "0.00" ? ` + tip ${pi.tip_amount}` : ""}
                </p>
                {pi.failure_reason ? (
                  <p className={styles.venueMeta}>Failure: {pi.failure_reason}</p>
                ) : null}
                {pi.provider_code === "sandbox" &&
                pi.provider_intent_id &&
                (pi.status === "requires_action" || pi.status === "pending") ? (
                  <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.5rem" }}>
                    <button
                      type="button"
                      className={styles.primaryBtn}
                      disabled={busy}
                      onClick={() =>
                        handleSandboxCallback(pi.provider_intent_id!, "payment.succeeded")
                      }
                    >
                      Verify Sandbox Payment
                    </button>
                    <button
                      type="button"
                      className={styles.secondaryBtn}
                      disabled={busy}
                      onClick={() =>
                        handleSandboxCallback(pi.provider_intent_id!, "payment.failed")
                      }
                    >
                      Simulate Failure
                    </button>
                  </div>
                ) : null}
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {txns.length > 0 ? (
        <div className={styles.stateCard} style={{ textAlign: "left" }}>
          <h3 className={styles.itemName}>My Verified Payments</h3>
          <div style={{ display: "grid", gap: "0.4rem", marginTop: "0.5rem" }}>
            {txns.map((t) => (
              <div key={t.id} style={{ display: "flex", justifyContent: "space-between" }}>
                <span>
                  {t.transaction_ref} · {t.payment_method.toUpperCase()} ({t.status})
                </span>
                <span>
                  {t.currency_code || currencyFallback} {t.total_amount}
                </span>
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {receipts.length > 0 ? (
        <div className={styles.stateCard} style={{ textAlign: "left" }}>
          <h3 className={styles.itemName}>My Receipts</h3>
          <div style={{ display: "grid", gap: "0.6rem", marginTop: "0.5rem" }}>
            {receipts.map((r) => (
              <div
                key={r.id}
                style={{
                  border: "1px solid rgba(40,36,32,0.12)",
                  borderRadius: 8,
                  padding: "0.65rem",
                }}
              >
                <div className={styles.itemHeader}>
                  <strong>{r.receipt_number}</strong>
                  <span className={`${styles.pill} ${styles.pillAccent}`}>
                    {r.receipt_type === "paid_final" ? "Paid Receipt" : r.receipt_type}
                  </span>
                </div>
                <p className={styles.venueMeta}>
                  Bill {String(r.snapshot_json.bill_number ?? "")} · Paid{" "}
                  {String(r.snapshot_json.currency_code ?? "")}{" "}
                  {String(r.snapshot_json.paid_amount ?? "")} · Outstanding{" "}
                  {String(r.snapshot_json.outstanding_amount ?? "")}
                </p>
              </div>
            ))}
          </div>
        </div>
      ) : null}
    </div>
  );
}
