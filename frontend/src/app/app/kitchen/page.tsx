"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useCallback, useEffect, useState } from "react";

import styles from "@/app/app/menus/menus.module.css";
import { Card } from "@/components/ui/Card";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { formatLabel } from "@/features/menus/validation";
import { fetchMe } from "@/lib/api/auth";
import { ApiClientError, apiRequest } from "@/lib/api/client";
import {
  createAssignment,
  createStation,
  deactivateStation,
  deleteAssignment,
  listAssignments,
  listKdsTickets,
  listStations,
} from "@/lib/api/kitchen";
import { listCategories, listItems, listMenus } from "@/lib/api/menus";
import type { MeResponse } from "@/types/auth";
import type {
  KitchenAssignmentResponse,
  KitchenStationResponse,
  KitchenTicketResponse,
  StationType,
} from "@/types/kitchen";
import type { BranchSummary, CategoryResponse, MenuItemResponse } from "@/types/menu";

const STATION_TYPES: readonly StationType[] = [
  "main",
  "pizza",
  "beverage",
  "dessert",
  "grill",
  "bar",
  "cold",
  "custom",
];

export default function KitchenHomePage() {
  const router = useRouter();
  const [me, setMe] = useState<MeResponse | null>(null);
  const [orgId, setOrgId] = useState("");
  const [branches, setBranches] = useState<BranchSummary[]>([]);
  const [branchId, setBranchId] = useState("");

  const [stations, setStations] = useState<KitchenStationResponse[]>([]);
  const [assignments, setAssignments] = useState<KitchenAssignmentResponse[]>([]);
  const [tickets, setTickets] = useState<KitchenTicketResponse[]>([]);
  const [categories, setCategories] = useState<CategoryResponse[]>([]);
  const [items, setItems] = useState<MenuItemResponse[]>([]);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Create station form
  const [stCode, setStCode] = useState("");
  const [stName, setStName] = useState("");
  const [stType, setStType] = useState<StationType>("main");
  const [stFallback, setStFallback] = useState(false);

  // Create routing assignment form
  const [assignStationId, setAssignStationId] = useState("");
  const [assignTargetType, setAssignTargetType] = useState<"category" | "item">("category");
  const [assignTargetId, setAssignTargetId] = useState("");

  const loadAll = useCallback(async (oId: string, bId: string, signal?: AbortSignal) => {
    const [stRes, asRes, tkRes, menuList] = await Promise.all([
      listStations(oId, bId, signal),
      listAssignments(oId, bId, signal),
      listKdsTickets(oId, bId, undefined, signal),
      listMenus(oId, signal).catch(() => ({ items: [] })),
    ]);
    setStations(stRes);
    setAssignments(asRes);
    setTickets(tkRes);
    setAssignStationId((cur) => cur || stRes.find((s) => s.is_active)?.id || "");

    const catAcc: CategoryResponse[] = [];
    const itemAcc: MenuItemResponse[] = [];
    for (const m of menuList.items) {
      const [cs, its] = await Promise.all([
        listCategories(oId, m.id, signal).catch(() => []),
        listItems(oId, m.id, undefined, signal).catch(() => ({ items: [] })),
      ]);
      catAcc.push(...cs);
      itemAcc.push(...its.items);
    }
    setCategories(catAcc);
    setItems(itemAcc);
  }, []);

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
        const firstBr = brRes.data.items[0]?.id ?? "";
        setBranchId(firstBr);
        if (firstBr) {
          await loadAll(firstOrg, firstBr, controller.signal);
        }
      } catch (err) {
        if (!active || controller.signal.aborted) return;
        if (err instanceof ApiClientError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiClientError ? err.message : "Failed to load kitchen workspace.");
      } finally {
        if (active) setLoading(false);
      }
    }

    boot();
    return () => {
      active = false;
      controller.abort();
    };
  }, [loadAll, router]);

  async function handleCreateStation(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!orgId || !branchId) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const created = await createStation(orgId, branchId, {
        code: stCode.trim(),
        name: stName.trim(),
        station_type: stType,
        is_default_fallback: stFallback,
        display_order: stations.length,
      });
      setStCode("");
      setStName("");
      setStFallback(false);
      setNotice(`Station "${created.name}" created.`);
      await loadAll(orgId, branchId);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not create station.");
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateAssignment(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!assignStationId || !assignTargetId) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await createAssignment(orgId, branchId, {
        station_id: assignStationId,
        menu_category_id: assignTargetType === "category" ? assignTargetId : null,
        menu_item_id: assignTargetType === "item" ? assignTargetId : null,
      });
      setAssignTargetId("");
      setNotice("Routing assignment saved.");
      await loadAll(orgId, branchId);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not assign routing rule.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDeleteAssignment(id: string) {
    setBusy(true);
    try {
      await deleteAssignment(orgId, branchId, id);
      await loadAll(orgId, branchId);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not delete assignment.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDeactivateStation(st: KitchenStationResponse) {
    if (!window.confirm(`Deactivate station "${st.name}"?`)) return;
    setBusy(true);
    try {
      await deactivateStation(orgId, branchId, st.id);
      await loadAll(orgId, branchId);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not deactivate station.");
    } finally {
      setBusy(false);
    }
  }

  function stationNameById(id: string): string {
    return stations.find((s) => s.id === id)?.name ?? id;
  }

  function targetLabel(a: KitchenAssignmentResponse): string {
    if (a.menu_item_id) {
      return `Item: ${items.find((i) => i.id === a.menu_item_id)?.name ?? a.menu_item_id}`;
    }
    return `Category: ${
      categories.find((c) => c.id === a.menu_category_id)?.name ?? a.menu_category_id
    }`;
  }

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div className={styles.headerInner}>
          <div className={styles.brandGroup}>
            <Link href="/app" className={styles.wordmark}>
              MYSA
            </Link>
            <span className={styles.divider} aria-hidden="true" />
            <span className={styles.scopeLabel}>WHITE · Kitchen &amp; KDS</span>
          </div>
          <div className={styles.headerActions}>
            <Link href="/app/orders" className={styles.secondaryBtn}>
              Order Inbox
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
            <p className={styles.eyebrow}>Kitchen Operations</p>
            <h1 className={styles.heading}>Stations &amp; KDS</h1>
            <p className={styles.sub}>
              Configure stations, route menu categories/items, and open dedicated KDS displays.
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
                  loadAll(orgId, next);
                }}
              >
                {branches.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name} ({b.branch_code})
                  </option>
                ))}
              </select>
            ) : null}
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

        {loading ? (
          <Card>
            <p className={styles.muted}>Loading kitchen stations…</p>
          </Card>
        ) : (
          <>
            <div className={styles.menuGrid}>
              {stations.map((st) => {
                const openCount = tickets.filter(
                  (t) => t.station_id === st.id && t.status !== "completed",
                ).length;
                return (
                  <div key={st.id} className={styles.menuCard}>
                    <div className={styles.spaceBetween}>
                      <StatusBadge
                        tone={st.is_active ? "ok" : "neutral"}
                        label={st.is_active ? "Active" : "Inactive"}
                      />
                      {st.is_default_fallback ? (
                        <StatusBadge tone="warn" label="Fallback" />
                      ) : null}
                    </div>
                    <h2 className={styles.menuCardTitle}>{st.name}</h2>
                    <p className={styles.muted}>
                      Code: <code>{st.code}</code> · {formatLabel(st.station_type)} · {openCount}{" "}
                      open ticket(s)
                    </p>
                    <div className={styles.row}>
                      <Link
                        href={`/app/kitchen/${st.id}?orgId=${encodeURIComponent(orgId)}&branchId=${encodeURIComponent(branchId)}`}
                        className={styles.primaryBtn}
                      >
                        Open KDS
                      </Link>
                      {st.is_active ? (
                        <button
                          type="button"
                          className={styles.dangerBtn}
                          disabled={busy}
                          onClick={() => handleDeactivateStation(st)}
                        >
                          Deactivate
                        </button>
                      ) : null}
                    </div>
                  </div>
                );
              })}
            </div>

            <div className={styles.grid2}>
              <Card>
                <p className={styles.eyebrow}>New Station</p>
                <h2 className={styles.sectionTitle}>Create kitchen station</h2>
                <form className={styles.stack} onSubmit={handleCreateStation}>
                  <div className={styles.grid2}>
                    <input
                      id="stCodeInput"
                      className={styles.input}
                      placeholder="Code (e.g. PIZZA)"
                      value={stCode}
                      onChange={(e) => setStCode(e.target.value)}
                      required
                    />
                    <input
                      id="stNameInput"
                      className={styles.input}
                      placeholder="Name (e.g. Pizza Station)"
                      value={stName}
                      onChange={(e) => setStName(e.target.value)}
                      required
                    />
                  </div>
                  <select
                    className={styles.select}
                    value={stType}
                    onChange={(e) => setStType(e.target.value as StationType)}
                  >
                    {STATION_TYPES.map((t) => (
                      <option key={t} value={t}>
                        {formatLabel(t)}
                      </option>
                    ))}
                  </select>
                  <label className={styles.muted}>
                    <input
                      type="checkbox"
                      checked={stFallback}
                      onChange={(e) => setStFallback(e.target.checked)}
                    />{" "}
                    Set as branch default fallback station
                  </label>
                  <button type="submit" className={styles.primaryBtn} disabled={busy}>
                    Create station
                  </button>
                </form>
              </Card>

              <Card>
                <p className={styles.eyebrow}>Deterministic Routing</p>
                <h2 className={styles.sectionTitle}>Assign categories / items</h2>
                <p className={styles.muted} style={{ marginBottom: "0.75rem" }}>
                  Priority: Item rule &gt; Category rule &gt; Default fallback station.
                </p>
                <form className={styles.stack} onSubmit={handleCreateAssignment}>
                  <select
                    className={styles.select}
                    value={assignStationId}
                    onChange={(e) => setAssignStationId(e.target.value)}
                    required
                  >
                    <option value="">Select station…</option>
                    {stations
                      .filter((s) => s.is_active)
                      .map((s) => (
                        <option key={s.id} value={s.id}>
                          {s.name}
                        </option>
                      ))}
                  </select>
                  <select
                    className={styles.select}
                    value={assignTargetType}
                    onChange={(e) => {
                      setAssignTargetType(e.target.value as "category" | "item");
                      setAssignTargetId("");
                    }}
                  >
                    <option value="category">Route whole category</option>
                    <option value="item">Route specific item</option>
                  </select>
                  <select
                    className={styles.select}
                    value={assignTargetId}
                    onChange={(e) => setAssignTargetId(e.target.value)}
                    required
                  >
                    <option value="">Select {assignTargetType}…</option>
                    {assignTargetType === "category"
                      ? categories.map((c) => (
                          <option key={c.id} value={c.id}>
                            {c.name}
                          </option>
                        ))
                      : items.map((it) => (
                          <option key={it.id} value={it.id}>
                            {it.name}
                          </option>
                        ))}
                  </select>
                  <button type="submit" className={styles.secondaryBtn} disabled={busy}>
                    Save routing rule
                  </button>
                </form>

                {assignments.length > 0 ? (
                  <div className={styles.stack} style={{ marginTop: "1rem" }}>
                    {assignments.map((a) => (
                      <div key={a.id} className={styles.tableRow}>
                        <span className={styles.muted}>
                          <strong>{stationNameById(a.station_id)}</strong> ← {targetLabel(a)}
                        </span>
                        <button
                          type="button"
                          className={styles.iconBtn}
                          onClick={() => handleDeleteAssignment(a.id)}
                        >
                          Remove
                        </button>
                      </div>
                    ))}
                  </div>
                ) : null}
              </Card>
            </div>
          </>
        )}
      </main>
    </div>
  );
}
