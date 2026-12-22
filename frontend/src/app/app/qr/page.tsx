"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useCallback, useEffect, useState } from "react";

import styles from "@/app/app/menus/menus.module.css";
import { Card } from "@/components/ui/Card";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { fetchMe } from "@/lib/api/auth";
import { ApiClientError, apiRequest } from "@/lib/api/client";
import {
  createQr,
  createTable,
  deactivateTable,
  listQrs,
  listTables,
  revokeQr,
  rotateQr,
  updateTable,
} from "@/lib/api/qr";
import type { MeResponse } from "@/types/auth";
import type { BranchSummary } from "@/types/menu";
import type {
  DiningTableResponse,
  QrIdentityIssuedResponse,
  QrIdentityResponse,
} from "@/types/qr";

function tone(status: string): "ok" | "warn" | "neutral" {
  if (status === "active") return "ok";
  if (status === "inactive") return "warn";
  return "neutral";
}

export default function QrManagementPage() {
  const router = useRouter();
  const [me, setMe] = useState<MeResponse | null>(null);
  const [orgId, setOrgId] = useState("");
  const [branches, setBranches] = useState<BranchSummary[]>([]);
  const [branchId, setBranchId] = useState("");
  const [tables, setTables] = useState<DiningTableResponse[]>([]);
  const [qrs, setQrs] = useState<QrIdentityResponse[]>([]);
  const [issuedQr, setIssuedQr] = useState<QrIdentityIssuedResponse | null>(null);

  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // Create table form
  const [tableCode, setTableCode] = useState("");
  const [tableLabel, setTableLabel] = useState("");
  const [tableSection, setTableSection] = useState("");
  const [tableCapacity, setTableCapacity] = useState("");

  // Edit table label inline
  const [editingTableId, setEditingTableId] = useState<string | null>(null);
  const [editLabel, setEditLabel] = useState("");
  const [editSection, setEditSection] = useState("");

  const loadBranchData = useCallback(
    async (targetOrg: string, targetBranch: string, signal?: AbortSignal) => {
      const [tRes, qRes] = await Promise.all([
        listTables(targetOrg, targetBranch, signal),
        listQrs(targetOrg, targetBranch, signal),
      ]);
      setTables(tRes);
      setQrs(qRes);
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
          await loadBranchData(firstOrg, firstBranch, controller.signal);
        }
      } catch (err) {
        if (!active || controller.signal.aborted) return;
        if (err instanceof ApiClientError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiClientError ? err.message : "Failed to load QR workspace.");
      } finally {
        if (active) setLoading(false);
      }
    }

    boot();
    return () => {
      active = false;
      controller.abort();
    };
  }, [loadBranchData, router]);

  async function handleOrgChange(nextOrg: string) {
    setOrgId(nextOrg);
    setIssuedQr(null);
    setError(null);
    setLoading(true);
    try {
      const brRes = await apiRequest<{ items: BranchSummary[] }>(
        `/organizations/${nextOrg}/branches?limit=100`,
        { method: "GET" },
      );
      setBranches(brRes.data.items);
      const firstBranch = brRes.data.items[0]?.id ?? "";
      setBranchId(firstBranch);
      if (firstBranch) {
        await loadBranchData(nextOrg, firstBranch);
      } else {
        setTables([]);
        setQrs([]);
      }
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to load branches.");
    } finally {
      setLoading(false);
    }
  }

  async function handleBranchChange(nextBranch: string) {
    setBranchId(nextBranch);
    setIssuedQr(null);
    setError(null);
    if (!nextBranch) return;
    setLoading(true);
    try {
      await loadBranchData(orgId, nextBranch);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to load branch tables.");
    } finally {
      setLoading(false);
    }
  }

  async function handleCreateTable(e: FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if (!orgId || !branchId) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const created = await createTable(orgId, branchId, {
        table_code: tableCode.trim(),
        label: tableLabel.trim(),
        area_section: tableSection.trim() || null,
        capacity: tableCapacity.trim() ? Number.parseInt(tableCapacity, 10) : null,
      });
      setTables((prev) => [...prev, created]);
      setTableCode("");
      setTableLabel("");
      setTableSection("");
      setTableCapacity("");
      setNotice(`Table "${created.label}" created.`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not create table.");
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveTableEdit(tableId: string) {
    setBusy(true);
    setError(null);
    try {
      const updated = await updateTable(orgId, branchId, tableId, {
        label: editLabel.trim(),
        area_section: editSection.trim() || null,
      });
      setTables((prev) => prev.map((t) => (t.id === updated.id ? updated : t)));
      setEditingTableId(null);
      setNotice(`Table "${updated.label}" updated.`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not update table.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDeactivateTable(tbl: DiningTableResponse) {
    if (!window.confirm(`Deactivate table "${tbl.label}"? Its QR codes will stop admitting new guests.`)) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const updated = await deactivateTable(orgId, branchId, tbl.id);
      setTables((prev) => prev.map((t) => (t.id === updated.id ? updated : t)));
      setNotice(`Table "${updated.label}" deactivated.`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not deactivate table.");
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateBranchQr() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const issued = await createQr(orgId, branchId, {
        target_type: "branch",
        label: "Venue Entrance QR",
      });
      setIssuedQr(issued);
      setQrs((prev) => [issued.qr, ...prev]);
      setNotice("Branch QR generated. Save or print it now — raw token is shown once.");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not create branch QR.");
    } finally {
      setBusy(false);
    }
  }

  async function handleCreateTableQr(tbl: DiningTableResponse) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const issued = await createQr(orgId, branchId, {
        target_type: "table",
        table_id: tbl.id,
        label: `${tbl.label} QR`,
      });
      setIssuedQr(issued);
      setQrs((prev) => [issued.qr, ...prev]);
      setNotice(`QR generated for ${tbl.label}. Save or print it now — raw token is shown once.`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not create table QR.");
    } finally {
      setBusy(false);
    }
  }

  async function handleRevokeQr(qr: QrIdentityResponse) {
    if (!window.confirm(`Revoke QR "${qr.label ?? qr.token_prefix}"? This cannot be undone.`)) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const updated = await revokeQr(orgId, branchId, qr.id);
      setQrs((prev) => prev.map((row) => (row.id === updated.id ? updated : row)));
      if (issuedQr?.qr.id === updated.id) setIssuedQr(null);
      setNotice("QR credential revoked.");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not revoke QR.");
    } finally {
      setBusy(false);
    }
  }

  async function handleRotateQr(qr: QrIdentityResponse) {
    if (
      !window.confirm(
        `Rotate QR "${qr.label ?? qr.token_prefix}"? The old code will be revoked immediately and replaced.`,
      )
    ) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const issued = await rotateQr(orgId, branchId, qr.id);
      setIssuedQr(issued);
      await loadBranchData(orgId, branchId);
      setNotice("QR rotated. Save or print the replacement code immediately.");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not rotate QR.");
    } finally {
      setBusy(false);
    }
  }

  const svgDataUri = issuedQr
    ? `data:image/svg+xml;charset=utf-8,${encodeURIComponent(issuedQr.qr_svg)}`
    : null;

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div className={styles.headerInner}>
          <div className={styles.brandGroup}>
            <Link href="/app" className={styles.wordmark}>
              MYSA
            </Link>
            <span className={styles.divider} aria-hidden="true" />
            <span className={styles.scopeLabel}>WHITE · Tables &amp; QR</span>
          </div>
          <div className={styles.headerActions}>
            <Link href="/app/menus" className={styles.secondaryBtn}>
              Menus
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
            <p className={styles.eyebrow}>Secure Customer Entry</p>
            <h1 className={styles.heading}>Tables &amp; QR Codes</h1>
            <p className={styles.sub}>
              Generate cryptographically opaque branch and table QR codes mapped to your published menu.
            </p>
          </div>
          <div className={styles.row}>
            {me && me.memberships.length > 1 ? (
              <select
                aria-label="Organization"
                className={styles.select}
                value={orgId}
                onChange={(e) => handleOrgChange(e.target.value)}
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
                aria-label="Branch"
                className={styles.select}
                value={branchId}
                onChange={(e) => handleBranchChange(e.target.value)}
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

        {issuedQr && svgDataUri ? (
          <Card>
            <div className={styles.spaceBetween}>
              <div>
                <p className={styles.eyebrow}>One-Time QR Credential</p>
                <h2 className={styles.sectionTitle}>
                  {issuedQr.qr.label ?? "Issued QR Code"}
                </h2>
                <p className={styles.muted}>{issuedQr.warning}</p>
                <div style={{ marginTop: "0.75rem" }}>
                  <span className={styles.label}>Customer Entry URL</span>
                  <div
                    style={{
                      marginTop: "0.25rem",
                      padding: "0.5rem 0.75rem",
                      background: "var(--color-linen)",
                      border: "var(--border-subtle)",
                      fontSize: "0.8rem",
                      wordBreak: "break-all",
                    }}
                  >
                    <a href={issuedQr.public_url} target="_blank" rel="noreferrer">
                      {issuedQr.public_url}
                    </a>
                  </div>
                </div>
                <div className={styles.row} style={{ marginTop: "0.75rem" }}>
                  <a
                    href={svgDataUri}
                    download={`mysa-qr-${issuedQr.qr.token_prefix}.svg`}
                    className={styles.primaryBtn}
                  >
                    Download SVG
                  </a>
                  <button
                    type="button"
                    className={styles.secondaryBtn}
                    onClick={() => window.print()}
                  >
                    Print
                  </button>
                  <button
                    type="button"
                    className={styles.secondaryBtn}
                    onClick={() => setIssuedQr(null)}
                  >
                    Dismiss
                  </button>
                </div>
              </div>
              {/* eslint-disable-next-line @next/next/no-img-element */}
              <img
                src={svgDataUri}
                alt={`QR code for ${issuedQr.qr.label ?? issuedQr.qr.token_prefix}`}
                width={180}
                height={180}
                style={{
                  border: "var(--border-subtle)",
                  borderRadius: "var(--radius-sm)",
                  background: "var(--color-ivory)",
                }}
              />
            </div>
          </Card>
        ) : null}

        {loading ? (
          <Card>
            <p className={styles.muted}>Loading tables and QR credentials…</p>
          </Card>
        ) : !branchId ? (
          <Card>
            <p className={styles.muted}>No active branch found. Complete onboarding first.</p>
          </Card>
        ) : (
          <div className={styles.grid2}>
            <Card>
              <div className={styles.spaceBetween}>
                <div>
                  <p className={styles.eyebrow}>Venue Tables</p>
                  <h2 className={styles.sectionTitle}>Tables ({tables.length})</h2>
                </div>
                <button
                  type="button"
                  className={styles.secondaryBtn}
                  disabled={busy}
                  onClick={handleCreateBranchQr}
                >
                  New venue QR
                </button>
              </div>

              <form className={styles.stack} onSubmit={handleCreateTable} style={{ marginBottom: "1rem" }}>
                <div className={styles.grid2}>
                  <input
                    id="tableCodeInput"
                    className={styles.input}
                    placeholder="Code (e.g. T-01)"
                    value={tableCode}
                    onChange={(e) => setTableCode(e.target.value)}
                    required
                  />
                  <input
                    id="tableLabelInput"
                    className={styles.input}
                    placeholder="Label (e.g. Table 1)"
                    value={tableLabel}
                    onChange={(e) => setTableLabel(e.target.value)}
                    required
                  />
                </div>
                <div className={styles.grid2}>
                  <input
                    id="tableSectionInput"
                    className={styles.input}
                    placeholder="Section (optional)"
                    value={tableSection}
                    onChange={(e) => setTableSection(e.target.value)}
                  />
                  <input
                    id="tableCapacityInput"
                    className={styles.input}
                    type="number"
                    min={1}
                    max={100}
                    placeholder="Seats (optional)"
                    value={tableCapacity}
                    onChange={(e) => setTableCapacity(e.target.value)}
                  />
                </div>
                <div>
                  <button type="submit" className={styles.primaryBtn} disabled={busy}>
                    Create table
                  </button>
                </div>
              </form>

              {tables.length === 0 ? (
                <p className={styles.muted}>No tables configured yet.</p>
              ) : (
                <div className={styles.stack}>
                  {tables.map((t) => (
                    <div key={t.id} className={styles.tableRow}>
                      {editingTableId === t.id ? (
                        <div className={styles.stack} style={{ width: "100%" }}>
                          <div className={styles.grid2}>
                            <input
                              className={styles.input}
                              value={editLabel}
                              onChange={(e) => setEditLabel(e.target.value)}
                            />
                            <input
                              className={styles.input}
                              value={editSection}
                              onChange={(e) => setEditSection(e.target.value)}
                              placeholder="Section"
                            />
                          </div>
                          <div className={styles.row}>
                            <button
                              type="button"
                              className={styles.primaryBtn}
                              disabled={busy}
                              onClick={() => handleSaveTableEdit(t.id)}
                            >
                              Save
                            </button>
                            <button
                              type="button"
                              className={styles.secondaryBtn}
                              onClick={() => setEditingTableId(null)}
                            >
                              Cancel
                            </button>
                          </div>
                        </div>
                      ) : (
                        <>
                          <div>
                            <div className={styles.row}>
                              <strong>{t.label}</strong>
                              <span className={styles.muted}>({t.table_code})</span>
                              <StatusBadge tone={tone(t.status)} label={t.status} />
                            </div>
                            <div className={styles.muted}>
                              {t.area_section ?? "Main floor"}
                              {t.capacity ? ` · ${t.capacity} seats` : ""}
                            </div>
                          </div>
                          <div className={styles.row}>
                            {t.status === "active" ? (
                              <button
                                type="button"
                                className={styles.primaryBtn}
                                disabled={busy}
                                onClick={() => handleCreateTableQr(t)}
                              >
                                Generate QR
                              </button>
                            ) : null}
                            <button
                              type="button"
                              className={styles.secondaryBtn}
                              onClick={() => {
                                setEditingTableId(t.id);
                                setEditLabel(t.label);
                                setEditSection(t.area_section ?? "");
                              }}
                            >
                              Edit
                            </button>
                            {t.status === "active" ? (
                              <button
                                type="button"
                                className={styles.dangerBtn}
                                disabled={busy}
                                onClick={() => handleDeactivateTable(t)}
                              >
                                Deactivate
                              </button>
                            ) : null}
                          </div>
                        </>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </Card>

            <Card>
              <p className={styles.eyebrow}>Issued Credentials</p>
              <h2 className={styles.sectionTitle}>QR Registry ({qrs.length})</h2>
              <p className={styles.muted} style={{ marginBottom: "1rem" }}>
                Raw QR tokens are never stored after generation. Rotate a credential to issue a fresh printable QR.
              </p>
              {qrs.length === 0 ? (
                <p className={styles.muted}>No QR credentials generated yet.</p>
              ) : (
                <div className={styles.stack}>
                  {qrs.map((q) => (
                    <div key={q.id} className={styles.tableRow}>
                      <div>
                        <div className={styles.row}>
                          <strong>{q.label ?? `${q.target_type} QR`}</strong>
                          <StatusBadge tone={tone(q.status)} label={q.status} />
                        </div>
                        <div className={styles.muted}>
                          Prefix <code>{q.token_prefix}…</code> · {q.target_type} · {q.scan_count}{" "}
                          scan(s)
                        </div>
                      </div>
                      {q.status !== "revoked" ? (
                        <div className={styles.row}>
                          <button
                            type="button"
                            className={styles.secondaryBtn}
                            disabled={busy}
                            onClick={() => handleRotateQr(q)}
                          >
                            Rotate
                          </button>
                          <button
                            type="button"
                            className={styles.dangerBtn}
                            disabled={busy}
                            onClick={() => handleRevokeQr(q)}
                          >
                            Revoke
                          </button>
                        </div>
                      ) : null}
                    </div>
                  ))}
                </div>
              )}
            </Card>
          </div>
        )}
      </main>
    </div>
  );
}
