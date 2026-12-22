"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";

import styles from "@/app/app/menus/menus.module.css";
import { Card } from "@/components/ui/Card";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { buildApiV1Url } from "@/config/env";
import { formatLabel } from "@/features/menus/validation";
import { fetchMe } from "@/lib/api/auth";
import { ApiClientError, apiRequest } from "@/lib/api/client";
import { dispatchOrder, listStaffOrders, reviewCancellation } from "@/lib/api/kitchen";
import type { MeResponse } from "@/types/auth";
import type { StaffOrderResponse } from "@/types/kitchen";
import type { BranchSummary } from "@/types/menu";

const STATUS_TABS = [
  ["", "All"],
  ["awaiting_confirmation", "Awaiting Confirmation"],
  ["confirmed", "Confirmed"],
  ["preparing", "Preparing"],
  ["partially_ready", "Partially Ready"],
  ["ready", "Ready"],
  ["completed", "Completed"],
  ["cancelled", "Cancelled"],
] as const;

function badgeTone(status: string): "ok" | "warn" | "neutral" {
  if (status === "ready" || status === "completed") return "ok";
  if (
    status === "confirmed" ||
    status === "preparing" ||
    status === "partially_ready" ||
    status === "awaiting_confirmation"
  ) {
    return "warn";
  }
  return "neutral";
}

function ageLabel(iso: string): string {
  const diffSec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  if (diffSec < 60) return `${diffSec}s ago`;
  const min = Math.floor(diffSec / 60);
  if (min < 60) return `${min}m ago`;
  return `${Math.floor(min / 60)}h ${min % 60}m ago`;
}

export default function StaffOrdersPage() {
  const router = useRouter();
  const [me, setMe] = useState<MeResponse | null>(null);
  const [orgId, setOrgId] = useState("");
  const [branches, setBranches] = useState<BranchSummary[]>([]);
  const [branchId, setBranchId] = useState("");

  const [orders, setOrders] = useState<StaffOrderResponse[]>([]);
  const [selectedOrderId, setSelectedOrderId] = useState<string | null>(null);
  const [statusFilter, setStatusFilter] = useState("");
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<"newest" | "oldest" | "priority">("priority");
  const [liveState, setLiveState] = useState<"connected" | "fallback">("fallback");

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const loadOrders = useCallback(
    async (
      oId: string,
      bId: string,
      opts?: { status?: string; search?: string; sort?: "newest" | "oldest" | "priority" },
    ) => {
      const list = await listStaffOrders(oId, bId, opts);
      setOrders(list);
    },
    [],
  );

  useEffect(() => {
    let active = true;
    const controller = new AbortController();

    async function boot() {
      try {
        const meRes = await fetchMe(controller.signal);
        if (!active) return;
        setMe(meRes);
        const firstOrg = meRes.memberships[0]?.organization_id ?? "";
        setOrgId(firstOrg);
        if (!firstOrg) return;

        const brRes = await apiRequest<{ items: BranchSummary[] }>(
          `/organizations/${firstOrg}/branches?limit=100`,
          { method: "GET", signal: controller.signal },
        );
        if (!active) return;
        setBranches(brRes.data.items);
        const firstBranch = brRes.data.items[0]?.id ?? "";
        setBranchId(firstBranch);
        if (firstBranch) {
          const list = await listStaffOrders(
            firstOrg,
            firstBranch,
            { sort: "priority" },
            controller.signal,
          );
          if (!active) return;
          setOrders(list);
        }
      } catch (err) {
        if (!active || controller.signal.aborted) return;
        if (err instanceof ApiClientError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiClientError ? err.message : "Unable to load orders.");
      } finally {
        if (active) setLoading(false);
      }
    }

    boot();
    return () => {
      active = false;
      controller.abort();
    };
  }, [router]);

  // Authenticated branch-scoped SSE stream + missed-event recovery refetch.
  useEffect(() => {
    if (!orgId || !branchId || typeof EventSource === "undefined") return;
    const url = buildApiV1Url(
      `/organizations/${orgId}/branches/${branchId}/events/stream`,
    );
    const es = new EventSource(url, { withCredentials: true });
    es.addEventListener("connected", () => setLiveState("connected"));
    es.addEventListener("update", () => {
      loadOrders(orgId, branchId, {
        status: statusFilter || undefined,
        search: search || undefined,
        sort,
      }).catch(() => {});
    });
    es.onerror = () => setLiveState("fallback");
    return () => {
      es.close();
      setLiveState("fallback");
    };
  }, [orgId, branchId, statusFilter, search, sort, loadOrders]);

  async function handleRefresh() {
    if (!orgId || !branchId) return;
    setError(null);
    try {
      await loadOrders(orgId, branchId, {
        status: statusFilter || undefined,
        search: search || undefined,
        sort,
      });
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Refresh failed.");
    }
  }

  async function handleDispatchFull(order: StaffOrderResponse) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const idempKey = `disp-${order.id.slice(0, 8)}-v${order.version}`;
      const tickets = await dispatchOrder(orgId, branchId, order.id, {
        idempotency_key: idempKey,
      });
      setNotice(
        `Dispatched ${order.order_number} to ${tickets.length} kitchen station(s).`,
      );
      await handleRefresh();
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Dispatch failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDispatchPartial(orderId: string, itemId: string, qty: number, version: number) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const idempKey = `pdisp-${itemId.slice(0, 8)}-v${version}`;
      await dispatchOrder(orgId, branchId, orderId, {
        idempotency_key: idempKey,
        lines: [{ order_item_id: itemId, quantity: qty }],
      });
      setNotice(`Dispatched ${qty} unit(s) to kitchen.`);
      await handleRefresh();
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Partial dispatch failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleReviewCancel(
    orderId: string,
    cancellationId: string,
    decision: "approve" | "reject",
    qty: number,
  ) {
    const note = window.prompt(
      `${decision === "approve" ? "Approval" : "Rejection"} note (optional):`,
      "",
    );
    if (note === null) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await reviewCancellation(orgId, branchId, orderId, cancellationId, {
        decision,
        quantity_approved: decision === "approve" ? qty : 0,
        review_note: note.trim() || undefined,
      });
      setNotice(`Cancellation request ${decision}d.`);
      await handleRefresh();
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Review failed.");
    } finally {
      setBusy(false);
    }
  }

  const selectedOrder = orders.find((o) => o.id === selectedOrderId) ?? null;

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div className={styles.headerInner}>
          <div className={styles.brandGroup}>
            <Link href="/app" className={styles.wordmark}>
              MYSA
            </Link>
            <span className={styles.divider} aria-hidden="true" />
            <span className={styles.scopeLabel}>WHITE · Staff Order Inbox</span>
          </div>
          <div className={styles.headerActions}>
            <StatusBadge
              tone={liveState === "connected" ? "ok" : "warn"}
              label={liveState === "connected" ? "Live SSE" : "Manual refresh"}
            />
            <Link href="/app/kitchen" className={styles.secondaryBtn}>
              Kitchen Display
            </Link>
            <Link href="/app" className={styles.secondaryBtn}>
              Workspace
            </Link>
          </div>
        </div>
      </header>

      <main className={styles.main}>
        <div className={styles.topBar}>
          <div>
            <p className={styles.eyebrow}>Floor Operations</p>
            <h1 className={styles.heading}>Order Inbox</h1>
            <p className={styles.sub}>
              Review confirmed orders, inspect allergens, explicitly dispatch to kitchen stations,
              and review post-dispatch cancellation requests.
            </p>
          </div>
          <div className={styles.row}>
            {me && me.memberships.length > 1 ? (
              <select
                className={styles.select}
                value={orgId}
                onChange={(e) => setOrgId(e.target.value)}
              >
                {me.memberships.map((m) => (
                  <option key={m.id} value={m.organization_id}>
                    {m.organization_name}
                  </option>
                ))}
              </select>
            ) : null}
            {branches.length > 0 ? (
              <select
                className={styles.select}
                value={branchId}
                onChange={(e) => {
                  const next = e.target.value;
                  setBranchId(next);
                  loadOrders(orgId, next, {
                    status: statusFilter || undefined,
                    search: search || undefined,
                    sort,
                  });
                }}
              >
                {branches.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name} ({b.branch_code})
                  </option>
                ))}
              </select>
            ) : null}
            <button type="button" className={styles.secondaryBtn} onClick={handleRefresh}>
              Refresh
            </button>
          </div>
        </div>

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

        <div className={styles.tabs}>
          {STATUS_TABS.map(([val, label]) => (
            <button
              key={val || "all"}
              type="button"
              className={statusFilter === val ? styles.tabBtnActive : styles.tabBtn}
              onClick={() => {
                setStatusFilter(val);
                if (orgId && branchId) {
                  loadOrders(orgId, branchId, {
                    status: val || undefined,
                    search: search || undefined,
                    sort,
                  });
                }
              }}
            >
              {label}
            </button>
          ))}
        </div>

        <div className={styles.grid3}>
          <input
            className={styles.input}
            placeholder="Search order # or customer note…"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
          <select
            className={styles.select}
            value={sort}
            onChange={(e) => {
              const next = e.target.value as "newest" | "oldest" | "priority";
              setSort(next);
              if (orgId && branchId) {
                loadOrders(orgId, branchId, {
                  status: statusFilter || undefined,
                  search: search || undefined,
                  sort: next,
                });
              }
            }}
          >
            <option value="priority">Sort: Operational priority</option>
            <option value="newest">Sort: Newest first</option>
            <option value="oldest">Sort: Oldest first</option>
          </select>
          <button type="button" className={styles.secondaryBtn} onClick={handleRefresh}>
            Apply filters
          </button>
        </div>

        {loading ? (
          <Card>
            <p className={styles.muted}>Loading branch orders…</p>
          </Card>
        ) : orders.length === 0 ? (
          <div className={styles.emptyState}>
            <h2 className={styles.sectionTitle}>No orders match this view</h2>
            <p className={styles.muted}>
              Confirmed customer orders will appear here in real time when guests order from QR.
            </p>
          </div>
        ) : (
          <div className={styles.editorLayout} style={{ gridTemplateColumns: "1fr 1.15fr" }}>
            <div className={styles.stack}>
              {orders.map((ord) => (
                <div
                  key={ord.id}
                  className={selectedOrderId === ord.id ? styles.catRowActive : styles.itemRow}
                  style={{ cursor: "pointer", flexDirection: "column", alignItems: "stretch" }}
                  onClick={() => setSelectedOrderId(ord.id)}
                  role="button"
                  tabIndex={0}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") setSelectedOrderId(ord.id);
                  }}
                >
                  <div className={styles.spaceBetween}>
                    <div className={styles.row}>
                      <strong>{ord.order_number}</strong>
                      {ord.table_label ? (
                        <span className={styles.muted}>{ord.table_label}</span>
                      ) : null}
                      <StatusBadge tone={badgeTone(ord.status)} label={formatLabel(ord.status)} />
                      {ord.pending_cancellation_count > 0 ? (
                        <StatusBadge
                          tone="warn"
                          label={`${ord.pending_cancellation_count} cancel req`}
                        />
                      ) : null}
                    </div>
                    <span className={styles.muted}>{ageLabel(ord.submitted_at)}</span>
                  </div>
                  <div className={styles.menuCardMeta}>
                    <span>{ord.items.length} line(s)</span>
                    <span>·</span>
                    <span>
                      {ord.currency_code} {ord.total_amount}
                    </span>
                    {ord.customer_note ? <span>· Note: {ord.customer_note}</span> : null}
                  </div>
                </div>
              ))}
            </div>

            <div>
              {selectedOrder ? (
                <Card>
                  <div className={styles.spaceBetween}>
                    <div>
                      <p className={styles.eyebrow}>
                        {selectedOrder.table_label ?? "Venue Order"} · v
                        {selectedOrder.menu_version_number}
                      </p>
                      <h2 className={styles.sectionTitle}>{selectedOrder.order_number}</h2>
                    </div>
                    <StatusBadge
                      tone={badgeTone(selectedOrder.status)}
                      label={formatLabel(selectedOrder.status)}
                    />
                  </div>

                  {selectedOrder.status === "awaiting_confirmation" ? (
                    <div className={styles.alertWarn} style={{ marginBottom: "1rem" }}>
                      Awaiting explicit customer confirmation. Orders cannot be dispatched until
                      confirmed by the guest.
                    </div>
                  ) : null}

                  <div className={styles.stack}>
                    {selectedOrder.items.map((it) => {
                      const dispatchable =
                        it.quantity_ordered - it.quantity_cancelled - it.quantity_dispatched;
                      return (
                        <div key={it.id} className={styles.tableRow} style={{ flexDirection: "column", alignItems: "stretch" }}>
                          <div className={styles.spaceBetween}>
                            <div>
                              <strong>
                                {it.quantity_ordered} × {it.item_name_snapshot}
                              </strong>
                              {it.variant_name_snapshot
                                ? ` (${it.variant_name_snapshot})`
                                : ""}
                              <div className={styles.muted}>
                                Status: {formatLabel(it.status)} · Dispatched:{" "}
                                {it.quantity_dispatched} · Pre-cancel: {it.quantity_cancelled}
                                {it.quantity_post_dispatch_cancelled > 0
                                  ? ` · Post-dispatch adj: ${it.quantity_post_dispatch_cancelled}`
                                  : ""}
                              </div>
                              {it.allergen_status_snapshot === "declared" ? (
                                <div className={styles.muted} style={{ color: "var(--color-status-warn-fg)" }}>
                                  Allergens: {it.allergen_codes_snapshot.map(formatLabel).join(", ")}
                                </div>
                              ) : null}
                              {it.item_note ? (
                                <div className={styles.muted}>Note: {it.item_note}</div>
                              ) : null}
                            </div>
                            {selectedOrder.status !== "awaiting_confirmation" &&
                            dispatchable > 0 ? (
                              <button
                                type="button"
                                className={styles.secondaryBtn}
                                disabled={busy}
                                onClick={() =>
                                  handleDispatchPartial(
                                    selectedOrder.id,
                                    it.id,
                                    1,
                                    selectedOrder.version,
                                  )
                                }
                              >
                                Dispatch 1
                              </button>
                            ) : null}
                          </div>
                        </div>
                      );
                    })}
                  </div>

                  {selectedOrder.status !== "awaiting_confirmation" &&
                  selectedOrder.status !== "cancelled" &&
                  selectedOrder.items.some(
                    (it) =>
                      it.quantity_ordered - it.quantity_cancelled - it.quantity_dispatched > 0,
                  ) ? (
                    <div style={{ marginTop: "1rem" }}>
                      <button
                        type="button"
                        className={styles.primaryBtn}
                        disabled={busy}
                        onClick={() => handleDispatchFull(selectedOrder)}
                      >
                        Dispatch all eligible items to kitchen
                      </button>
                    </div>
                  ) : null}

                  {selectedOrder.cancellations.length > 0 ? (
                    <div style={{ marginTop: "1.25rem" }}>
                      <p className={styles.eyebrow}>Cancellation Records</p>
                      {selectedOrder.cancellations.map((c) => (
                        <div key={c.id} className={styles.tableRow}>
                          <div>
                            <div className={styles.catName}>
                              {formatLabel(c.cancellation_type)} ({formatLabel(c.status)})
                            </div>
                            <div className={styles.muted}>
                              Qty {c.quantity_requested} · Reason: {c.reason ?? "—"}
                            </div>
                          </div>
                          {c.status === "pending_review" ? (
                            <div className={styles.row}>
                              <button
                                type="button"
                                className={styles.primaryBtn}
                                disabled={busy}
                                onClick={() =>
                                  handleReviewCancel(
                                    selectedOrder.id,
                                    c.id,
                                    "approve",
                                    c.quantity_requested,
                                  )
                                }
                              >
                                Approve
                              </button>
                              <button
                                type="button"
                                className={styles.dangerBtn}
                                disabled={busy}
                                onClick={() =>
                                  handleReviewCancel(
                                    selectedOrder.id,
                                    c.id,
                                    "reject",
                                    0,
                                  )
                                }
                              >
                                Reject
                              </button>
                            </div>
                          ) : null}
                        </div>
                      ))}
                    </div>
                  ) : null}

                  <div style={{ marginTop: "1.25rem" }}>
                    <p className={styles.eyebrow}>Event History</p>
                    <div className={styles.stack}>
                      {selectedOrder.events.map((ev) => (
                        <div key={ev.id} className={styles.muted} style={{ fontSize: "0.78rem" }}>
                          <strong>{ev.event_type}</strong> · {ev.previous_state ?? "—"} →{" "}
                          {ev.new_state ?? "—"} · {new Date(ev.created_at).toLocaleTimeString()}
                          {ev.reason ? ` · ${ev.reason}` : ""}
                        </div>
                      ))}
                    </div>
                  </div>
                </Card>
              ) : (
                <Card>
                  <p className={styles.muted}>Select an order on the left to inspect and dispatch.</p>
                </Card>
              )}
            </div>
          </div>
        )}
      </main>
    </div>
  );
}
