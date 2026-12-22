"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useCallback, useEffect, useState } from "react";

import { Card } from "@/components/ui/Card";
import { StatusBadge } from "@/components/ui/StatusBadge";
import {
  confirmMfaEnrollment,
  disableMfa,
  fetchMe,
  fetchSessions,
  logoutAllSessions,
  logoutSession,
  revokeSessionById,
  startMfaEnrollment,
} from "@/lib/api/auth";
import { ApiClientError } from "@/lib/api/client";
import { fetchOnboardingStatus } from "@/lib/api/onboarding";
import type { MeResponse, MfaEnrollResponse, SessionSummary } from "@/types/auth";
import type { OnboardingStatusResponse } from "@/types/venue";

import styles from "./page.module.css";

const FUTURE_MODULES = [
  { name: "Inventory & Procurement", note: "Not yet released" },
  { name: "Reservations", note: "Not yet released" },
] as const;

export default function WorkspacePage() {
  const router = useRouter();
  const [me, setMe] = useState<MeResponse | null>(null);
  const [onboarding, setOnboarding] = useState<OnboardingStatusResponse | null>(null);
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [selectedOrgId, setSelectedOrgId] = useState<string>("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  // MFA enrollment/disable state
  const [enrollData, setEnrollData] = useState<MfaEnrollResponse | null>(null);
  const [confirmCode, setConfirmCode] = useState("");
  const [recoveryCodes, setRecoveryCodes] = useState<string[] | null>(null);
  const [disablePassword, setDisablePassword] = useState("");
  const [disableCode, setDisableCode] = useState("");
  const [busy, setBusy] = useState(false);

  const loadWorkspace = useCallback(async () => {
    try {
      const [meRes, sessRes, obRes] = await Promise.all([
        fetchMe(),
        fetchSessions(),
        fetchOnboardingStatus(),
      ]);
      setMe(meRes);
      setSessions(sessRes);
      setOnboarding(obRes);
      setSelectedOrgId((current) =>
        current || (meRes.memberships[0]?.organization_id ?? ""),
      );
      setError(null);
    } catch (err) {
      if (err instanceof ApiClientError && err.status === 401) {
        router.replace("/login");
        return;
      }
      setError(err instanceof ApiClientError ? err.message : "Unable to load workspace.");
    } finally {
      setLoading(false);
    }
  }, [router]);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();

    Promise.all([
      fetchMe(controller.signal),
      fetchSessions(controller.signal),
      fetchOnboardingStatus(controller.signal),
    ])
      .then(([meRes, sessRes, obRes]) => {
        if (!active) return;
        setMe(meRes);
        setSessions(sessRes);
        setOnboarding(obRes);
        setSelectedOrgId((current) =>
          current || (meRes.memberships[0]?.organization_id ?? ""),
        );
        setError(null);
      })
      .catch((err) => {
        if (!active || controller.signal.aborted) return;
        if (err instanceof ApiClientError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiClientError ? err.message : "Unable to load workspace.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [router]);

  async function handleLogout() {
    setBusy(true);
    try {
      await logoutSession();
      router.replace("/login");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Sign out failed.");
      setBusy(false);
    }
  }

  async function handleLogoutAll() {
    setBusy(true);
    try {
      await logoutAllSessions();
      router.replace("/login");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Sign out all failed.");
      setBusy(false);
    }
  }

  async function handleRevokeSession(sessionId: string) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await revokeSessionById(sessionId);
      setNotice("Session revoked.");
      await loadWorkspace();
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not revoke session.");
    } finally {
      setBusy(false);
    }
  }

  async function handleStartEnroll() {
    setBusy(true);
    setError(null);
    setNotice(null);
    setRecoveryCodes(null);
    try {
      const data = await startMfaEnrollment();
      setEnrollData(data);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not start MFA enrollment.");
    } finally {
      setBusy(false);
    }
  }

  async function handleConfirmEnroll(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const res = await confirmMfaEnrollment(confirmCode);
      setRecoveryCodes(res.recovery_codes);
      setEnrollData(null);
      setConfirmCode("");
      setNotice("MFA enabled. Save your recovery codes in a secure location.");
      await loadWorkspace();
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "MFA verification failed.");
    } finally {
      setBusy(false);
    }
  }

  async function handleDisableMfa(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await disableMfa({ current_password: disablePassword, code: disableCode });
      setDisablePassword("");
      setDisableCode("");
      setRecoveryCodes(null);
      setNotice("MFA disabled.");
      await loadWorkspace();
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not disable MFA.");
    } finally {
      setBusy(false);
    }
  }

  const selectedMembership = me?.memberships.find((m) => m.organization_id === selectedOrgId);
  const needsOnboarding = onboarding !== null && onboarding.current_step !== "completed";

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div className={styles.headerInner}>
          <div className={styles.brandGroup}>
            <Link href="/" className={styles.wordmark}>
              MYSA
            </Link>
            <span className={styles.divider} aria-hidden="true" />
            <span className={styles.scopeLabel}>WHITE · Dining Workspace</span>
          </div>
          <div className={styles.headerActions}>
            {needsOnboarding ? (
              <Link href="/onboarding" className={styles.primaryBtn}>
                Resume setup
              </Link>
            ) : null}
            <button
              type="button"
              className={styles.secondaryBtn}
              onClick={handleLogout}
              disabled={busy || loading}
            >
              Sign out
            </button>
          </div>
        </div>
      </header>

      <main className={styles.main}>
        {loading ? (
          <Card>
            <p className={styles.muted}>Verifying session and loading authorized scope…</p>
          </Card>
        ) : null}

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

        {me ? (
          <>
            {needsOnboarding ? (
              <Card>
                <div className={styles.cardHeader}>
                  <div>
                    <p className={styles.cardEyebrow}>Setup Required</p>
                    <h2 className={styles.cardTitle}>Complete restaurant onboarding</h2>
                    <p className={styles.muted}>
                      Current server-recorded stage: <strong>{onboarding.current_step}</strong>.
                      Complete business, brand, venue, hours, services, and policy setup to
                      activate your WHITE workspace.
                    </p>
                  </div>
                  <Link href="/onboarding" className={styles.primaryBtn}>
                    Continue setup
                  </Link>
                </div>
              </Card>
            ) : null}

            <section className={styles.hero}>
              <p className={styles.eyebrow}>WHITE Hospitality Operating System</p>
              <h1 className={styles.heading}>
                {onboarding?.organization?.display_name ?? me.user.full_name}
              </h1>
              <p className={styles.sub}>
                Signed in as {me.user.full_name} ({me.user.email})
              </p>
              <div className={styles.badges}>
                <StatusBadge tone="ok" label={me.user.status} />
                <StatusBadge
                  tone={me.user.mfa_enabled ? "ok" : "warn"}
                  label={me.user.mfa_enabled ? "MFA enabled" : "MFA not enabled"}
                />
                {onboarding?.current_step === "completed" ? (
                  <StatusBadge tone="ok" label="Venue active" />
                ) : (
                  <StatusBadge tone="warn" label="Onboarding incomplete" />
                )}
              </div>
            </section>

            {onboarding?.branch ? (
              <Card>
                <p className={styles.cardEyebrow}>Active Venue Configuration</p>
                <h2 className={styles.cardTitle}>{String(onboarding.branch.name ?? "")}</h2>
                <div className={styles.metaGrid}>
                  <div>
                    <span className={styles.metaKey}>Location</span>
                    <span className={styles.metaVal}>
                      {String(onboarding.branch.city ?? "")},{" "}
                      {String(onboarding.branch.state_region ?? "")} ·{" "}
                      {String(onboarding.branch.timezone ?? "")}
                    </span>
                  </div>
                  <div>
                    <span className={styles.metaKey}>Category &amp; locale</span>
                    <span className={styles.metaVal}>
                      {onboarding.venue?.profile?.restaurant_category ?? "Not configured"} ·{" "}
                      {onboarding.venue?.profile?.locale ?? "—"}
                    </span>
                  </div>
                  <div>
                    <span className={styles.metaKey}>Operating hours</span>
                    <span className={styles.metaVal}>
                      {onboarding.venue?.operating_hours.length ?? 0} configured interval(s)
                    </span>
                  </div>
                  <div>
                    <span className={styles.metaKey}>Enabled service modes</span>
                    <span className={styles.metaVal}>
                      {onboarding.venue?.service_modes
                        .filter((m) => m.enabled)
                        .map((m) => m.service_mode)
                        .join(", ") || "None enabled"}
                    </span>
                  </div>
                </div>
              </Card>
            ) : null}

            <Card>
              <p className={styles.cardEyebrow}>Operational Modules</p>
              <h2 className={styles.cardTitle}>WHITE Capabilities</h2>
              <p className={styles.muted} style={{ marginBottom: "1rem" }}>
                No mock metrics, orders, or charts are shown. Menu &amp; Catalog is active;
                remaining modules are not yet released.
              </p>
              <div className={styles.moduleGrid}>
                <Link
                  href="/app/menus"
                  className={styles.moduleTile}
                  style={{ borderColor: "var(--color-champagne)", textDecoration: "none" }}
                >
                  <span className={styles.moduleName}>Menu &amp; Catalog</span>
                  <StatusBadge tone="ok" label="Active" />
                </Link>
                <Link
                  href="/app/qr"
                  className={styles.moduleTile}
                  style={{ borderColor: "var(--color-champagne)", textDecoration: "none" }}
                >
                  <span className={styles.moduleName}>Tables &amp; QR</span>
                  <StatusBadge tone="ok" label="Active" />
                </Link>
                <Link
                  href="/app/orders"
                  className={styles.moduleTile}
                  style={{ borderColor: "var(--color-champagne)", textDecoration: "none" }}
                >
                  <span className={styles.moduleName}>Staff Orders</span>
                  <StatusBadge tone="ok" label="Active" />
                </Link>
                <Link
                  href="/app/kitchen"
                  className={styles.moduleTile}
                  style={{ borderColor: "var(--color-champagne)", textDecoration: "none" }}
                >
                  <span className={styles.moduleName}>Kitchen Display (KDS)</span>
                  <StatusBadge tone="ok" label="Active" />
                </Link>
                <Link
                  href="/app/billing"
                  className={styles.moduleTile}
                  style={{ borderColor: "var(--color-champagne)", textDecoration: "none" }}
                >
                  <span className={styles.moduleName}>Billing &amp; Payments</span>
                  <StatusBadge tone="ok" label="Active" />
                </Link>
                {FUTURE_MODULES.map((mod) => (
                  <div key={mod.name} className={styles.moduleTile}>
                    <span className={styles.moduleName}>{mod.name}</span>
                    <StatusBadge tone="neutral" label={mod.note} />
                  </div>
                ))}
              </div>
            </Card>

            <Card>
              <p className={styles.cardEyebrow}>Tenant Scope</p>
              <h2 className={styles.cardTitle}>Organizations &amp; Branch Access</h2>
              {me.memberships.length === 0 ? (
                <p className={styles.muted}>
                  You do not currently belong to any organizations. Start onboarding above or
                  accept an authorized invitation.
                </p>
              ) : (
                <div className={styles.stack}>
                  <label className={styles.label} htmlFor="orgSelect">
                    Active organization view
                  </label>
                  <select
                    id="orgSelect"
                    className={styles.select}
                    value={selectedOrgId}
                    onChange={(e) => setSelectedOrgId(e.target.value)}
                  >
                    {me.memberships.map((m) => (
                      <option key={m.id} value={m.organization_id}>
                        {m.organization_name} ({m.status})
                      </option>
                    ))}
                  </select>

                  {selectedMembership ? (
                    <div className={styles.metaGrid}>
                      <div>
                        <span className={styles.metaKey}>Roles</span>
                        <span className={styles.metaVal}>
                          {selectedMembership.roles.join(", ") || "None"}
                        </span>
                      </div>
                      <div>
                        <span className={styles.metaKey}>Branch access</span>
                        <span className={styles.metaVal}>
                          {selectedMembership.all_branches
                            ? "All branches"
                            : `${selectedMembership.branch_ids.length} assigned branch(es)`}
                        </span>
                      </div>
                    </div>
                  ) : null}
                </div>
              )}
            </Card>

            <div className={styles.twoCol}>
              <Card>
                <div className={styles.cardHeader}>
                  <div>
                    <p className={styles.cardEyebrow}>Session Security</p>
                    <h2 className={styles.cardTitle}>Active Sessions</h2>
                  </div>
                  <button
                    type="button"
                    className={styles.secondaryBtn}
                    onClick={handleLogoutAll}
                    disabled={busy}
                  >
                    Sign out all
                  </button>
                </div>

                <div className={styles.sessionList}>
                  {sessions.map((s) => (
                    <div key={s.id} className={styles.sessionRow}>
                      <div>
                        <div className={styles.sessionTitle}>
                          {s.is_current ? "Current session" : "Active session"}
                          {s.mfa_verified ? " · MFA verified" : ""}
                        </div>
                        <div className={styles.sessionSub}>
                          {s.ip_address ?? "Unknown IP"} · Expires{" "}
                          {new Date(s.expires_at).toLocaleString()}
                        </div>
                      </div>
                      {!s.is_current ? (
                        <button
                          type="button"
                          className={styles.linkBtn}
                          onClick={() => handleRevokeSession(s.id)}
                          disabled={busy}
                        >
                          Revoke
                        </button>
                      ) : null}
                    </div>
                  ))}
                </div>
              </Card>

              <Card>
                <p className={styles.cardEyebrow}>Account Protection</p>
                <h2 className={styles.cardTitle}>Multi-Factor Authentication (TOTP)</h2>

                {recoveryCodes ? (
                  <div className={styles.recoveryBox}>
                    <p className={styles.recoveryHeading}>
                      Save these single-use recovery codes now — they will not be shown again:
                    </p>
                    <div className={styles.codesGrid}>
                      {recoveryCodes.map((c) => (
                        <code key={c}>{c}</code>
                      ))}
                    </div>
                  </div>
                ) : null}

                {!me.user.mfa_enabled ? (
                  !enrollData ? (
                    <button
                      type="button"
                      className={styles.primaryBtn}
                      onClick={handleStartEnroll}
                      disabled={busy}
                    >
                      Begin MFA enrollment
                    </button>
                  ) : (
                    <form className={styles.stack} onSubmit={handleConfirmEnroll}>
                      <p className={styles.muted}>
                        Add this secret key or provisioning URI to your authenticator app:
                      </p>
                      <code className={styles.secretBox}>{enrollData.secret}</code>
                      <code className={styles.uriBox}>{enrollData.provisioning_uri}</code>
                      <label htmlFor="confirmCode" className={styles.label}>
                        6-digit verification code
                      </label>
                      <input
                        id="confirmCode"
                        className={styles.input}
                        value={confirmCode}
                        onChange={(e) => setConfirmCode(e.target.value)}
                        required
                        placeholder="123456"
                      />
                      <button type="submit" className={styles.primaryBtn} disabled={busy}>
                        Confirm &amp; enable MFA
                      </button>
                    </form>
                  )
                ) : (
                  <form className={styles.stack} onSubmit={handleDisableMfa}>
                    <p className={styles.muted}>
                      Disabling MFA requires your current password and a valid TOTP or recovery
                      code.
                    </p>
                    <label htmlFor="disablePw" className={styles.label}>
                      Current password
                    </label>
                    <input
                      id="disablePw"
                      type="password"
                      className={styles.input}
                      value={disablePassword}
                      onChange={(e) => setDisablePassword(e.target.value)}
                      required
                    />
                    <label htmlFor="disableCode" className={styles.label}>
                      TOTP or recovery code
                    </label>
                    <input
                      id="disableCode"
                      className={styles.input}
                      value={disableCode}
                      onChange={(e) => setDisableCode(e.target.value)}
                      required
                    />
                    <button type="submit" className={styles.secondaryBtn} disabled={busy}>
                      Disable MFA
                    </button>
                  </form>
                )}
              </Card>
            </div>
          </>
        ) : null}
      </main>
    </div>
  );
}
