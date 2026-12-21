"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useCallback, useEffect, useState } from "react";

import { Card } from "@/components/ui/Card";
import { StatusBadge } from "@/components/ui/StatusBadge";
import { fetchMe } from "@/lib/api/auth";
import { ApiClientError } from "@/lib/api/client";
import { createMenu, listMenus } from "@/lib/api/menus";
import { fetchOnboardingStatus } from "@/lib/api/onboarding";
import type { MeResponse } from "@/types/auth";
import { MENU_TYPES, type MenuResponse, type MenuType } from "@/types/menu";
import { formatLabel } from "@/features/menus/validation";

import styles from "./menus.module.css";

function statusTone(status: string): "ok" | "warn" | "neutral" {
  if (status === "published") return "ok";
  if (status === "draft") return "warn";
  return "neutral";
}

export default function MenusOverviewPage() {
  const router = useRouter();
  const [me, setMe] = useState<MeResponse | null>(null);
  const [orgId, setOrgId] = useState("");
  const [menus, setMenus] = useState<MenuResponse[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [creating, setCreating] = useState(false);

  // Create form state
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [menuType, setMenuType] = useState<MenuType>("all_day");
  const [locale, setLocale] = useState("en-IN");
  const [timezone, setTimezone] = useState("Asia/Kolkata");
  const [currencyCode, setCurrencyCode] = useState("INR");

  const loadMenus = useCallback(async (targetOrgId: string) => {
    const res = await listMenus(targetOrgId);
    setMenus(res.items);
  }, []);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();

    Promise.all([
      fetchMe(controller.signal),
      fetchOnboardingStatus(controller.signal).catch(() => null),
    ])
      .then(async ([meRes, obRes]) => {
        if (!active) return;
        setMe(meRes);
        const firstOrg = meRes.memberships[0]?.organization_id ?? "";
        setOrgId(firstOrg);
        if (obRes?.branch) {
          const tz = String(obRes.branch.timezone ?? "");
          const cur = String(obRes.branch.currency_code ?? "");
          if (tz) setTimezone(tz);
          if (cur) setCurrencyCode(cur);
        }
        if (obRes?.venue?.profile?.locale) {
          setLocale(obRes.venue.profile.locale);
        }
        if (firstOrg) {
          const menuRes = await listMenus(firstOrg, controller.signal);
          if (!active) return;
          setMenus(menuRes.items);
        }
      })
      .catch((err) => {
        if (!active || controller.signal.aborted) return;
        if (err instanceof ApiClientError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiClientError ? err.message : "Unable to load menus.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [router]);

  async function handleOrgChange(nextOrgId: string) {
    setOrgId(nextOrgId);
    setError(null);
    setNotice(null);
    if (!nextOrgId) {
      setMenus([]);
      return;
    }
    setLoading(true);
    try {
      await loadMenus(nextOrgId);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Unable to load menus.");
    } finally {
      setLoading(false);
    }
  }

  async function handleCreateMenu(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!orgId) return;
    if (!name.trim()) {
      setError("Menu name is required.");
      return;
    }
    setCreating(true);
    setError(null);
    setNotice(null);
    try {
      const created = await createMenu(orgId, {
        name: name.trim(),
        description: description.trim() || null,
        menu_type: menuType,
        locale: locale.trim(),
        timezone: timezone.trim(),
        currency_code: currencyCode.trim().toUpperCase(),
      });
      setNotice(`Created draft menu "${created.name}".`);
      setName("");
      setDescription("");
      setShowCreate(false);
      router.push(`/app/menus/${created.id}?orgId=${encodeURIComponent(orgId)}`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not create menu.");
    } finally {
      setCreating(false);
    }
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
            <span className={styles.scopeLabel}>WHITE · Menu &amp; Catalog</span>
          </div>
          <div className={styles.headerActions}>
            <Link href="/app" className={styles.secondaryBtn}>
              Workspace
            </Link>
            {orgId ? (
              <button
                type="button"
                className={styles.primaryBtn}
                onClick={() => setShowCreate((v) => !v)}
              >
                {showCreate ? "Close form" : "Create menu"}
              </button>
            ) : null}
          </div>
        </div>
      </header>

      <main className={styles.main}>
        <div className={styles.topBar}>
          <div>
            <p className={styles.eyebrow}>Catalog Management</p>
            <h1 className={styles.heading}>Menus</h1>
            <p className={styles.sub}>
              Draft, validate, assign branches, and publish immutable menu versions.
            </p>
          </div>
          {me && me.memberships.length > 1 ? (
            <div className={styles.field} style={{ minWidth: "16rem" }}>
              <label className={styles.label} htmlFor="menuOrgSelect">
                Organization
              </label>
              <select
                id="menuOrgSelect"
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
            </div>
          ) : null}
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

        {showCreate ? (
          <Card>
            <p className={styles.eyebrow}>New Draft Menu</p>
            <h2 className={styles.sectionTitle}>Create menu collection</h2>
            <form className={styles.stack} onSubmit={handleCreateMenu}>
              <div className={styles.grid2}>
                <div className={styles.field}>
                  <label className={styles.label} htmlFor="newMenuName">
                    Menu name
                  </label>
                  <input
                    id="newMenuName"
                    className={styles.input}
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    placeholder="e.g. All-Day Dining"
                    required
                  />
                </div>
                <div className={styles.field}>
                  <label className={styles.label} htmlFor="newMenuType">
                    Menu type
                  </label>
                  <select
                    id="newMenuType"
                    className={styles.select}
                    value={menuType}
                    onChange={(e) => setMenuType(e.target.value as MenuType)}
                  >
                    {MENU_TYPES.map((t) => (
                      <option key={t} value={t}>
                        {formatLabel(t)}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <div className={styles.field}>
                <label className={styles.label} htmlFor="newMenuDesc">
                  Description
                </label>
                <textarea
                  id="newMenuDesc"
                  className={styles.textarea}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  placeholder="Optional description of this menu collection"
                />
              </div>
              <div className={styles.grid3}>
                <div className={styles.field}>
                  <label className={styles.label} htmlFor="newMenuLocale">
                    Locale
                  </label>
                  <input
                    id="newMenuLocale"
                    className={styles.input}
                    value={locale}
                    onChange={(e) => setLocale(e.target.value)}
                    required
                  />
                </div>
                <div className={styles.field}>
                  <label className={styles.label} htmlFor="newMenuTimezone">
                    Timezone (IANA)
                  </label>
                  <input
                    id="newMenuTimezone"
                    className={styles.input}
                    value={timezone}
                    onChange={(e) => setTimezone(e.target.value)}
                    required
                  />
                </div>
                <div className={styles.field}>
                  <label className={styles.label} htmlFor="newMenuCurrency">
                    Currency (ISO 4217)
                  </label>
                  <input
                    id="newMenuCurrency"
                    className={styles.input}
                    value={currencyCode}
                    onChange={(e) => setCurrencyCode(e.target.value.toUpperCase())}
                    maxLength={3}
                    required
                  />
                </div>
              </div>
              <div className={styles.row}>
                <button type="submit" className={styles.primaryBtn} disabled={creating}>
                  {creating ? "Creating…" : "Create draft menu"}
                </button>
                <button
                  type="button"
                  className={styles.secondaryBtn}
                  onClick={() => setShowCreate(false)}
                >
                  Cancel
                </button>
              </div>
            </form>
          </Card>
        ) : null}

        {loading ? (
          <Card>
            <p className={styles.muted}>Loading organization menus…</p>
          </Card>
        ) : !orgId ? (
          <Card>
            <div className={styles.emptyState}>
              <h2 className={styles.sectionTitle}>No organization found</h2>
              <p className={styles.muted}>
                Complete restaurant onboarding to create an organization before building menus.
              </p>
              <Link href="/onboarding" className={styles.primaryBtn}>
                Go to onboarding
              </Link>
            </div>
          </Card>
        ) : menus.length === 0 ? (
          <div className={styles.emptyState}>
            <p className={styles.eyebrow}>Ready to build</p>
            <h2 className={styles.sectionTitle}>No menus yet</h2>
            <p className={styles.muted}>
              Create your first draft menu to organize categories, items, variants, modifiers,
              dietary labels, and allergen declarations.
            </p>
            <button
              type="button"
              className={styles.primaryBtn}
              onClick={() => setShowCreate(true)}
            >
              Create first menu
            </button>
          </div>
        ) : (
          <div className={styles.menuGrid}>
            {menus.map((m) => (
              <Link
                key={m.id}
                href={`/app/menus/${m.id}?orgId=${encodeURIComponent(orgId)}`}
                className={styles.menuCard}
              >
                <div className={styles.spaceBetween}>
                  <StatusBadge tone={statusTone(m.status)} label={m.status} />
                  <span className={styles.menuCardMeta}>
                    {formatLabel(m.menu_type)}
                  </span>
                </div>
                <h2 className={styles.menuCardTitle}>{m.name}</h2>
                {m.description ? <p className={styles.muted}>{m.description}</p> : null}
                <div className={styles.menuCardMeta}>
                  <span>{m.currency_code}</span>
                  <span>·</span>
                  <span>{m.assigned_branch_ids.length} branch(es)</span>
                  <span>·</span>
                  <span>
                    {m.current_published_version_number
                      ? `Live v${m.current_published_version_number}`
                      : "Unpublished"}
                  </span>
                </div>
                <div className={styles.menuCardMeta}>
                  <span>Updated {new Date(m.updated_at).toLocaleString()}</span>
                </div>
              </Link>
            ))}
          </div>
        )}
      </main>
    </div>
  );
}
