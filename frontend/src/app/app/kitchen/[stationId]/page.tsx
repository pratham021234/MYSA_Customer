"use client";

import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState } from "react";

import styles from "@/app/app/menus/menus.module.css";
import { Card } from "@/components/ui/Card";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { buildApiV1Url } from "@/config/env";
import { formatLabel } from "@/features/menus/validation";
import { fetchMe } from "@/lib/api/auth";
import { ApiClientError, apiRequest } from "@/lib/api/client";
import { listKdsTickets, listStations, performKdsAction } from "@/lib/api/kitchen";
import type { KitchenStationResponse, KitchenTicketResponse } from "@/types/kitchen";
import type { BranchSummary } from "@/types/menu";

function elapsedMinutes(iso: string): string {
  const sec = Math.max(0, Math.floor((Date.now() - new Date(iso).getTime()) / 1000));
  const min = Math.floor(sec / 60);
  const rem = sec % 60;
  return `${min}m ${String(rem).padStart(2, "0")}s`;
}

function tone(status: string): "ok" | "warn" | "neutral" {
  if (status === "ready" || status === "completed") return "ok";
  if (status === "preparing" || status === "partially_ready" || status === "recalled") {
    return "warn";
  }
  return "neutral";
}

function KdsStationInner() {
  const params = useParams<{ stationId: string }>();
  const searchParams = useSearchParams();
  const router = useRouter();
  const stationId = params.stationId;

  const [orgId, setOrgId] = useState(searchParams.get("orgId") ?? "");
  const [branchId, setBranchId] = useState(searchParams.get("branchId") ?? "");
  const [station, setStation] = useState<KitchenStationResponse | null>(null);
  const [tickets, setTickets] = useState<KitchenTicketResponse[]>([]);
  const [liveState, setLiveState] = useState<"connected" | "fallback">("fallback");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);

  useEffect(() => {
    const id = window.setInterval(() => setTick((t) => t + 1), 10000);
    return () => window.clearInterval(id);
  }, []);

  const loadTickets = useCallback(
    async (oId: string, bId: string, signal?: AbortSignal) => {
      const [sts, tks] = await Promise.all([
        listStations(oId, bId, signal),
        listKdsTickets(oId, bId, { station_id: stationId }, signal),
      ]);
      setStation(sts.find((s) => s.id === stationId) ?? null);
      setTickets(tks);
    },
    [stationId],
  );

  useEffect(() => {
    let active = true;
    const controller = new AbortController();

    async function boot() {
      try {
        let oId = orgId;
        let bId = branchId;
        if (!oId) {
          const meRes = await fetchMe(controller.signal);
          oId = meRes.memberships[0]?.organization_id ?? "";
          if (!active) return;
          setOrgId(oId);
        }
        if (oId && !bId) {
          const brRes = await apiRequest<{ items: BranchSummary[] }>(
            `/organizations/${oId}/branches?limit=100`,
            { method: "GET", signal: controller.signal },
          );
          bId = brRes.data.items[0]?.id ?? "";
          if (!active) return;
          setBranchId(bId);
        }
        if (oId && bId) {
          await loadTickets(oId, bId, controller.signal);
        }
      } catch (err) {
        if (!active || controller.signal.aborted) return;
        if (err instanceof ApiClientError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiClientError ? err.message : "Could not load KDS tickets.");
      } finally {
        if (active) setLoading(false);
      }
    }

    boot();
    return () => {
      active = false;
      controller.abort();
    };
  }, [orgId, branchId, loadTickets, router]);

  useEffect(() => {
    if (!orgId || !branchId || typeof EventSource === "undefined") return;
    const url = buildApiV1Url(
      `/organizations/${orgId}/branches/${branchId}/events/stream?station_id=${encodeURIComponent(stationId)}`,
    );
    const es = new EventSource(url, { withCredentials: true });
    es.addEventListener("connected", () => setLiveState("connected"));
    es.addEventListener("update", () => {
      loadTickets(orgId, branchId).catch(() => {});
    });
    es.onerror = () => setLiveState("fallback");
    return () => {
      es.close();
      setLiveState("fallback");
    };
  }, [orgId, branchId, stationId, loadTickets]);

  async function runAction(
    ticketId: string,
    ticketItemId: string,
    action: "start" | "ready" | "recall" | "complete" | "delay" | "note",
    qty?: number,
  ) {
    let reason: string | undefined;
    let note: string | undefined;
    if (action === "recall") {
      const r = window.prompt("Reason for recalling ready item:");
      if (!r || r.trim().length < 3) return;
      reason = r.trim();
    } else if (action === "delay" || action === "note") {
      const n = window.prompt(action === "delay" ? "Delay note:" : "Operational note:");
      if (n === null) return;
      note = n.trim();
    }

    setBusy(true);
    setError(null);
    try {
      const updated = await performKdsAction(orgId, branchId, ticketId, ticketItemId, {
        action,
        quantity: qty,
        reason,
        note,
      });
      setTickets((prev) => prev.map((t) => (t.id === updated.id ? updated : t)));
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Action failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div className={styles.headerInner}>
          <div className={styles.brandGroup}>
            <Link href="/app/kitchen" className={styles.wordmark}>
              KDS
            </Link>
            <span className={styles.divider} aria-hidden="true" />
            <span className={styles.scopeLabel}>{station?.name ?? "Kitchen Station"}</span>
          </div>
          <div className={styles.headerActions}>
            <StatusBadge
              tone={liveState === "connected" ? "ok" : "warn"}
              label={liveState === "connected" ? "Live SSE" : "Polling/Manual"}
            />
            <button
              type="button"
              className={styles.secondaryBtn}
              onClick={() => orgId && branchId && loadTickets(orgId, branchId)}
            >
              Refresh
            </button>
            <Link href="/app/kitchen" className={styles.secondaryBtn}>
              All stations
            </Link>
          </div>
        </div>
      </header>

      <main className={styles.main} data-tick={tick}>
        {error ? (
          <div className={styles.alertError} role="alert">
            {error}
          </div>
        ) : null}

        {loading ? (
          <Card>
            <p className={styles.muted}>Loading dispatched station tickets…</p>
          </Card>
        ) : tickets.length === 0 ? (
          <div className={styles.emptyState}>
            <h1 className={styles.sectionTitle}>No dispatched tickets</h1>
            <p className={styles.muted}>
              Only explicitly dispatched items assigned to this station appear here.
            </p>
          </div>
        ) : (
          <div className={styles.menuGrid} style={{ gridTemplateColumns: "repeat(auto-fill, minmax(22rem, 1fr))" }}>
            {tickets.map((t) => (
              <Card key={t.id}>
                <div className={styles.spaceBetween}>
                  <div>
                    <p className={styles.eyebrow}>
                      {t.table_label_snapshot ?? "Venue"} · {t.station_code_snapshot}
                    </p>
                    <h2 className={styles.sectionTitle} style={{ marginBottom: "0.25rem" }}>
                      {t.order_number_snapshot}
                    </h2>
                  </div>
                  <div className={styles.stack} style={{ alignItems: "flex-end", gap: "0.25rem" }}>
                    <StatusBadge tone={tone(t.status)} label={formatLabel(t.status)} />
                    <span className={styles.muted}>{elapsedMinutes(t.dispatched_at)}</span>
                  </div>
                </div>
                {t.customer_note_snapshot ? (
                  <p className={styles.muted} style={{ marginBottom: "0.5rem" }}>
                    Guest note: {t.customer_note_snapshot}
                  </p>
                ) : null}

                <div className={styles.stack}>
                  {t.items.map((ti) => (
                    <div key={ti.id} className={styles.itemRow} style={{ flexDirection: "column", alignItems: "stretch" }}>
                      <div className={styles.spaceBetween}>
                        <strong style={{ fontSize: "1.1rem" }}>
                          {ti.quantity_dispatched} × {ti.item_name_snapshot}
                          {ti.variant_name_snapshot ? ` (${ti.variant_name_snapshot})` : ""}
                        </strong>
                        <StatusBadge tone={tone(ti.status)} label={formatLabel(ti.status)} />
                      </div>
                      <div className={styles.muted}>
                        Q:{ti.quantity_queued} · Prep:{ti.quantity_preparing} · Ready:
                        {ti.quantity_ready} · Done:{ti.quantity_completed}
                        {ti.post_dispatch_cancelled_qty > 0
                          ? ` · Post-cancel adj: ${ti.post_dispatch_cancelled_qty}`
                          : ""}
                      </div>
                      {ti.allergen_status_snapshot === "declared" ? (
                        <div className={styles.alertWarn} style={{ padding: "0.3rem 0.6rem" }}>
                          Allergens: {ti.allergen_codes_snapshot.map(formatLabel).join(", ")}
                        </div>
                      ) : null}
                      {ti.modifier_snapshots.length > 0 ? (
                        <div className={styles.muted}>
                          {ti.modifier_snapshots.map((m) => m.option_name).join(", ")}
                        </div>
                      ) : null}
                      {ti.item_note_snapshot ? (
                        <div className={styles.muted}>Note: {ti.item_note_snapshot}</div>
                      ) : null}
                      {ti.delay_reported ? (
                        <div className={styles.alertError} style={{ padding: "0.25rem 0.6rem" }}>
                          Delay: {ti.delay_note ?? "Delayed"}
                        </div>
                      ) : null}
                      <div className={styles.row} style={{ marginTop: "0.4rem" }}>
                        {ti.quantity_queued > 0 ? (
                          <button
                            type="button"
                            className={styles.secondaryBtn}
                            disabled={busy}
                            onClick={() => runAction(t.id, ti.id, "start", ti.quantity_queued)}
                          >
                            Start
                          </button>
                        ) : null}
                        {ti.quantity_preparing + ti.quantity_queued > 0 ? (
                          <button
                            type="button"
                            className={styles.primaryBtn}
                            disabled={busy}
                            onClick={() => runAction(t.id, ti.id, "ready", 1)}
                          >
                            Ready 1
                          </button>
                        ) : null}
                        {ti.quantity_ready > 0 ? (
                          <>
                            <button
                              type="button"
                              className={styles.secondaryBtn}
                              disabled={busy}
                              onClick={() => runAction(t.id, ti.id, "recall", 1)}
                            >
                              Recall 1
                            </button>
                            <button
                              type="button"
                              className={styles.primaryBtn}
                              disabled={busy}
                              onClick={() => runAction(t.id, ti.id, "complete", ti.quantity_ready)}
                            >
                              Hand over
                            </button>
                          </>
                        ) : null}
                        <button
                          type="button"
                          className={styles.iconBtn}
                          disabled={busy}
                          onClick={() => runAction(t.id, ti.id, "delay")}
                        >
                          Delay
                        </button>
                        <button
                          type="button"
                          className={styles.iconBtn}
                          disabled={busy}
                          onClick={() => runAction(t.id, ti.id, "note")}
                        >
                          Note
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </Card>
            ))}
          </div>
        )}
      </main>
    </div>
  );
}

export default function KdsStationPage() {
  return (
    <Suspense
      fallback={
        <div className={styles.page}>
          <main className={styles.main}>
            <Card>
              <p className={styles.muted}>Loading KDS display…</p>
            </Card>
          </main>
        </div>
      }
    >
      <KdsStationInner />
    </Suspense>
  );
}
