"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type ChangeEvent, type FormEvent, useEffect, useState } from "react";

import { Card } from "@/components/ui/Card";
import { ApiClientError } from "@/lib/api/client";
import {
  completeOnboardingFlow,
  fetchOnboardingStatus,
  saveOnboardingBranch,
  saveOnboardingBrand,
  saveOnboardingOrganization,
  saveOnboardingVenue,
  uploadBrandLogo,
} from "@/lib/api/onboarding";
import type {
  OnboardingStatusResponse,
  OperatingHoursInterval,
  ServiceModeItem,
  ServiceModeKey,
} from "@/types/venue";

import styles from "./page.module.css";

const STEP_LABELS = [
  "Welcome",
  "Organization",
  "Brand",
  "Venue",
  "Hours",
  "Services",
  "Policies",
  "Review",
] as const;

const DAY_NAMES = [
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
  "Sunday",
] as const;

const SERVICE_MODE_META: Array<{ key: ServiceModeKey; label: string; desc: string }> = [
  { key: "dine_in", label: "Dine-in", desc: "Guests seated inside the venue." },
  { key: "table_service", label: "Table service", desc: "Staff-assisted table ordering & service." },
  { key: "counter_ordering", label: "Counter ordering", desc: "Walk-up counter order placement." },
  { key: "takeaway", label: "Takeaway", desc: "Packaged orders to go." },
  { key: "pickup", label: "Pickup", desc: "Scheduled guest pickup (future ordering integration)." },
];

function defaultHours(): OperatingHoursInterval[] {
  return DAY_NAMES.map((_, day) => ({
    day_of_week: day,
    is_closed: false,
    open_time: "09:00",
    close_time: "22:00",
    spans_overnight: false,
  }));
}

function defaultServiceModes(): ServiceModeItem[] {
  return SERVICE_MODE_META.map((m) => ({
    service_mode: m.key,
    enabled: false,
    availability_status: "unconfigured",
    config: {},
  }));
}

function mapServerStepToWizardIndex(status: OnboardingStatusResponse): number {
  switch (status.current_step) {
    case "not_started":
      return 0;
    case "organization_created":
      return 2;
    case "brand_configured":
      return 3;
    case "branch_created":
      return 4;
    case "venue_configured":
      return 7;
    case "completed":
      return 7;
    default:
      return 0;
  }
}

export default function OnboardingPage() {
  const router = useRouter();
  const [step, setStep] = useState(0);
  const [serverStatus, setServerStatus] = useState<OnboardingStatusResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [confirmedComplete, setConfirmedComplete] = useState(false);

  // Step 2: Organization
  const [legalName, setLegalName] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [orgSlug, setOrgSlug] = useState("");
  const [orgCountry, setOrgCountry] = useState("IN");
  const [orgTimezone, setOrgTimezone] = useState("Asia/Kolkata");
  const [orgLanguage, setOrgLanguage] = useState("en");
  const [orgCurrency, setOrgCurrency] = useState("INR");
  const [orgEmail, setOrgEmail] = useState("");
  const [orgPhone, setOrgPhone] = useState("");

  // Step 3: Brand
  const [brandName, setBrandName] = useState("");
  const [brandPublicName, setBrandPublicName] = useState("");
  const [brandSlug, setBrandSlug] = useState("");
  const [brandDescription, setBrandDescription] = useState("");
  const [brandWebsite, setBrandWebsite] = useState("");
  const [primaryColor, setPrimaryColor] = useState("#1B1A17");
  const [accentColor, setAccentColor] = useState("#8C6D42");
  const [logoMessage, setLogoMessage] = useState<string | null>(null);

  // Step 4: Branch / Venue
  const [branchName, setBranchName] = useState("");
  const [branchCode, setBranchCode] = useState("");
  const [addr1, setAddr1] = useState("");
  const [addr2, setAddr2] = useState("");
  const [locality, setLocality] = useState("");
  const [city, setCity] = useState("");
  const [stateRegion, setStateRegion] = useState("");
  const [postalCode, setPostalCode] = useState("");
  const [branchCountry, setBranchCountry] = useState("IN");
  const [branchTimezone, setBranchTimezone] = useState("Asia/Kolkata");
  const [branchCurrency, setBranchCurrency] = useState("INR");
  const [branchEmail, setBranchEmail] = useState("");
  const [branchPhone, setBranchPhone] = useState("");
  const [taxNumber, setTaxNumber] = useState("");

  // Step 5: Hours
  const [hours, setHours] = useState<OperatingHoursInterval[]>(defaultHours);

  // Step 6: Services
  const [serviceModes, setServiceModes] = useState<ServiceModeItem[]>(defaultServiceModes);

  // Step 7: Venue Profile, Policies & Preferences
  const [restaurantCategory, setRestaurantCategory] = useState("Fine Dining");
  const [cuisinesRaw, setCuisinesRaw] = useState("");
  const [venueDescription, setVenueDescription] = useState("");
  const [locale, setLocale] = useState("en-IN");
  const [dateFormat, setDateFormat] = useState("DD MMM YYYY");
  const [timeFormat, setTimeFormat] = useState<"12h" | "24h">("24h");
  const [unitSystem, setUnitSystem] = useState<"metric" | "imperial">("metric");
  const [cancellationNote, setCancellationNote] = useState("");
  const [guestAccessMode, setGuestAccessMode] = useState("table_session");
  const [tableSharingAllowed, setTableSharingAllowed] = useState(false);
  const [taxReferenceNote, setTaxReferenceNote] = useState("");

  useEffect(() => {
    let active = true;
    const controller = new AbortController();

    fetchOnboardingStatus(controller.signal)
      .then((data) => {
        if (!active) return;
        setServerStatus(data);
        if (data.current_step === "completed") {
          router.replace("/app");
          return;
        }
        setStep(mapServerStepToWizardIndex(data));

        if (data.organization) {
          setLegalName(data.organization.legal_name ?? "");
          setDisplayName(data.organization.display_name ?? "");
          setOrgSlug(data.organization.slug ?? "");
          setOrgCountry(data.organization.country_code ?? "IN");
          setOrgTimezone(data.organization.timezone ?? "Asia/Kolkata");
          setOrgLanguage(data.organization.default_language ?? "en");
          setOrgCurrency(data.organization.default_currency ?? "INR");
          setOrgEmail(data.organization.contact_email ?? "");
          setOrgPhone(data.organization.contact_phone ?? "");
        }
        if (data.brand) {
          setBrandName(String(data.brand.name ?? ""));
          setBrandPublicName(String(data.brand.public_display_name ?? ""));
          setBrandSlug(String(data.brand.slug ?? ""));
          setBrandDescription(String(data.brand.description ?? ""));
          setBrandWebsite(String(data.brand.website_url ?? ""));
        }
        if (data.branch) {
          setBranchName(String(data.branch.name ?? ""));
          setBranchCode(String(data.branch.branch_code ?? ""));
          setAddr1(String(data.branch.address_line_1 ?? ""));
          setAddr2(String(data.branch.address_line_2 ?? ""));
          setLocality(String(data.branch.locality ?? ""));
          setCity(String(data.branch.city ?? ""));
          setStateRegion(String(data.branch.state_region ?? ""));
          setPostalCode(String(data.branch.postal_code ?? ""));
          setBranchCountry(String(data.branch.country_code ?? "IN"));
          setBranchTimezone(String(data.branch.timezone ?? "Asia/Kolkata"));
          setBranchCurrency(String(data.branch.currency_code ?? "INR"));
          setBranchEmail(String(data.branch.contact_email ?? ""));
          setBranchPhone(String(data.branch.contact_phone ?? ""));
          setTaxNumber(String(data.branch.tax_registration_number ?? ""));
        }
        if (data.venue?.profile) {
          setRestaurantCategory(data.venue.profile.restaurant_category);
          setCuisinesRaw(data.venue.profile.cuisine_categories.join(", "));
          setVenueDescription(data.venue.profile.description ?? "");
          setLocale(data.venue.profile.locale);
          setDateFormat(data.venue.profile.date_format);
          setTimeFormat(data.venue.profile.time_format);
          setUnitSystem(data.venue.profile.unit_system);
        }
        if (data.venue && data.venue.operating_hours.length > 0) {
          setHours(
            data.venue.operating_hours.map((h) => ({
              day_of_week: h.day_of_week,
              is_closed: h.is_closed,
              open_time: h.open_time ? h.open_time.slice(0, 5) : null,
              close_time: h.close_time ? h.close_time.slice(0, 5) : null,
              spans_overnight: h.spans_overnight,
            })),
          );
        }
        if (data.venue && data.venue.service_modes.length > 0) {
          setServiceModes(
            SERVICE_MODE_META.map((meta) => {
              const existing = data.venue?.service_modes.find(
                (m) => m.service_mode === meta.key,
              );
              return (
                existing ?? {
                  service_mode: meta.key,
                  enabled: false,
                  availability_status: "unconfigured",
                  config: {},
                }
              );
            }),
          );
        }
      })
      .catch((err) => {
        if (!active || controller.signal.aborted) return;
        if (err instanceof ApiClientError && err.status === 401) {
          router.replace("/login");
          return;
        }
        setError(err instanceof ApiClientError ? err.message : "Could not load onboarding status.");
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    return () => {
      active = false;
      controller.abort();
    };
  }, [router]);

  async function handleSaveOrganization(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await saveOnboardingOrganization({
        legal_name: legalName,
        display_name: displayName,
        slug: orgSlug,
        country_code: orgCountry,
        timezone: orgTimezone,
        default_language: orgLanguage,
        default_currency: orgCurrency,
        contact_email: orgEmail || null,
        contact_phone: orgPhone || null,
        idempotency_key: serverStatus?.session_id ?? null,
      });
      setServerStatus(updated);
      setStep(2);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to save organization.");
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveBrand(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const updated = await saveOnboardingBrand({
        name: brandName,
        public_display_name: brandPublicName || brandName,
        slug: brandSlug,
        description: brandDescription || null,
        website_url: brandWebsite || null,
        primary_color: primaryColor || null,
        accent_color: accentColor || null,
      });
      setServerStatus(updated);
      setStep(3);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to save brand.");
    } finally {
      setBusy(false);
    }
  }

  async function handleLogoChange(e: ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    setLogoMessage(null);
    setError(null);
    try {
      const asset = await uploadBrandLogo(file);
      setLogoMessage(`Uploaded ${asset.original_filename} (${asset.byte_size} bytes).`);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Logo upload failed.");
    }
  }

  async function handleSaveBranch(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const updated = await saveOnboardingBranch({
        name: branchName,
        branch_code: branchCode,
        address_line_1: addr1,
        address_line_2: addr2 || null,
        locality: locality || null,
        city,
        state_region: stateRegion,
        postal_code: postalCode,
        country_code: branchCountry,
        timezone: branchTimezone,
        currency_code: branchCurrency,
        tax_registration_number: taxNumber || null,
        contact_email: branchEmail || null,
        contact_phone: branchPhone || null,
      });
      setServerStatus(updated);
      setStep(4);
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Failed to save venue.");
    } finally {
      setBusy(false);
    }
  }

  async function handleSaveVenueConfig(e: FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const updated = await saveOnboardingVenue({
        profile: {
          restaurant_category: restaurantCategory,
          cuisine_categories: cuisinesRaw
            .split(",")
            .map((c) => c.trim())
            .filter(Boolean),
          description: venueDescription || null,
          public_contact_email: branchEmail || null,
          public_contact_phone: branchPhone || null,
          website_url: brandWebsite || null,
          branding_preferences: {},
          locale,
          date_format: dateFormat,
          time_format: timeFormat,
          unit_system: unitSystem,
          default_settings: {},
        },
        operating_hours: {
          intervals: hours.map((h) => ({
            day_of_week: h.day_of_week,
            is_closed: h.is_closed,
            open_time: h.is_closed ? null : h.open_time,
            close_time: h.is_closed ? null : h.close_time,
            spans_overnight: h.is_closed ? false : h.spans_overnight,
          })),
        },
        service_modes: {
          modes: serviceModes.map((m) => ({
            service_mode: m.service_mode,
            enabled: m.enabled,
            availability_status: m.enabled ? "configured" : "unconfigured",
            config: m.config,
          })),
        },
        policies: {
          policies: [
            { policy_type: "cancellation", settings: { summary: cancellationNote } },
            { policy_type: "guest_access", settings: { mode: guestAccessMode } },
            { policy_type: "table_sharing", settings: { allowed: tableSharingAllowed } },
            { policy_type: "service_request", settings: { enabled: true } },
            { policy_type: "tax_reference", settings: { reference_note: taxReferenceNote } },
          ],
        },
      });
      setServerStatus(updated);
      setStep(7);
      setNotice("Venue configuration saved. Review details before activating.");
    } catch (err) {
      setError(
        err instanceof ApiClientError ? err.message : "Failed to save venue configuration.",
      );
    } finally {
      setBusy(false);
    }
  }

  async function handleComplete() {
    if (!confirmedComplete) return;
    setBusy(true);
    setError(null);
    try {
      await completeOnboardingFlow();
      router.replace("/app");
    } catch (err) {
      setError(err instanceof ApiClientError ? err.message : "Could not complete onboarding.");
    } finally {
      setBusy(false);
    }
  }

  function updateHour(index: number, patch: Partial<OperatingHoursInterval>) {
    setHours((prev) => prev.map((item, i) => (i === index ? { ...item, ...patch } : item)));
  }

  function toggleMode(key: ServiceModeKey) {
    setServiceModes((prev) =>
      prev.map((m) =>
        m.service_mode === key
          ? {
              ...m,
              enabled: !m.enabled,
              availability_status: !m.enabled ? "configured" : "unconfigured",
            }
          : m,
      ),
    );
  }

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <div className={styles.headerInner}>
          <div className={styles.brandGroup}>
            <Link href="/" className={styles.wordmark}>
              MYSA
            </Link>
            <span className={styles.divider} aria-hidden="true" />
            <span className={styles.vertical}>White · Restaurant Onboarding</span>
          </div>
          <Link href="/app" className={styles.headerLink}>
            Account &amp; Security
          </Link>
        </div>
      </header>

      <main className={styles.main}>
        <nav className={styles.stepper} aria-label="Onboarding steps">
          {STEP_LABELS.map((label, idx) => {
            const cls =
              idx === step
                ? `${styles.stepItem} ${styles.stepActive}`
                : idx < step
                  ? `${styles.stepItem} ${styles.stepDone}`
                  : styles.stepItem;
            return (
              <div key={label} className={cls}>
                <button
                  type="button"
                  className={styles.stepBtn}
                  onClick={() => setStep(idx)}
                  disabled={idx > step || loading}
                >
                  {idx + 1}. {label}
                </button>
              </div>
            );
          })}
        </nav>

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
            <p className={styles.subtitle}>Loading persisted onboarding state…</p>
          </Card>
        ) : (
          <Card>
            {step === 0 ? (
              <>
                <p className={styles.eyebrow}>Step 1 of 8</p>
                <h1 className={styles.title}>Welcome to MYSA WHITE</h1>
                <p className={styles.subtitle}>
                  Establish your restaurant organization, brand identity, first physical venue,
                  operating hours, service modes, and baseline policies. Every step saves directly
                  to PostgreSQL so you can resume anytime.
                </p>
                <div className={styles.actions}>
                  <span />
                  <button
                    type="button"
                    className={styles.primaryBtn}
                    onClick={() => setStep(1)}
                  >
                    Begin business setup
                  </button>
                </div>
              </>
            ) : null}

            {step === 1 ? (
              <form onSubmit={handleSaveOrganization}>
                <p className={styles.eyebrow}>Step 2 of 8</p>
                <h1 className={styles.title}>Organization details</h1>
                <p className={styles.subtitle}>
                  Your account will be provisioned atomically as the Organization Owner.
                </p>
                <div className={styles.grid2}>
                  <div className={styles.field}>
                    <label htmlFor="legalName" className={styles.label}>Legal business name</label>
                    <input id="legalName" className={styles.input} required value={legalName} onChange={(e) => setLegalName(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="displayName" className={styles.label}>Display name</label>
                    <input id="displayName" className={styles.input} required value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="orgSlug" className={styles.label}>Organization slug</label>
                    <input id="orgSlug" className={styles.input} required placeholder="maison-lumiere" value={orgSlug} onChange={(e) => setOrgSlug(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="orgEmail" className={styles.label}>Business email</label>
                    <input id="orgEmail" type="email" className={styles.input} value={orgEmail} onChange={(e) => setOrgEmail(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="orgPhone" className={styles.label}>Business phone</label>
                    <input id="orgPhone" className={styles.input} value={orgPhone} onChange={(e) => setOrgPhone(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="orgCountry" className={styles.label}>Country (ISO-2)</label>
                    <input id="orgCountry" className={styles.input} required maxLength={2} value={orgCountry} onChange={(e) => setOrgCountry(e.target.value.toUpperCase())} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="orgTimezone" className={styles.label}>IANA Timezone</label>
                    <input id="orgTimezone" className={styles.input} required value={orgTimezone} onChange={(e) => setOrgTimezone(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="orgCurrency" className={styles.label}>Default currency (ISO-3)</label>
                    <input id="orgCurrency" className={styles.input} required maxLength={3} value={orgCurrency} onChange={(e) => setOrgCurrency(e.target.value.toUpperCase())} />
                  </div>
                </div>
                <div className={styles.actions}>
                  <button type="button" className={styles.secondaryBtn} onClick={() => setStep(0)}>Back</button>
                  <button type="submit" className={styles.primaryBtn} disabled={busy}>
                    {busy ? "Saving…" : "Save & continue"}
                  </button>
                </div>
              </form>
            ) : null}

            {step === 2 ? (
              <form onSubmit={handleSaveBrand}>
                <p className={styles.eyebrow}>Step 3 of 8</p>
                <h1 className={styles.title}>Brand identity</h1>
                <p className={styles.subtitle}>
                  A brand can later span multiple restaurant branches under this organization.
                </p>
                <div className={styles.grid2}>
                  <div className={styles.field}>
                    <label htmlFor="brandName" className={styles.label}>Brand name</label>
                    <input id="brandName" className={styles.input} required value={brandName} onChange={(e) => setBrandName(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="brandPublicName" className={styles.label}>Public display name</label>
                    <input id="brandPublicName" className={styles.input} value={brandPublicName} onChange={(e) => setBrandPublicName(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="brandSlug" className={styles.label}>Brand slug</label>
                    <input id="brandSlug" className={styles.input} required placeholder="signature-dining" value={brandSlug} onChange={(e) => setBrandSlug(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="brandWebsite" className={styles.label}>Website</label>
                    <input id="brandWebsite" type="url" className={styles.input} placeholder="https://" value={brandWebsite} onChange={(e) => setBrandWebsite(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="primaryColor" className={styles.label}>Primary color (hex)</label>
                    <input id="primaryColor" className={styles.input} value={primaryColor} onChange={(e) => setPrimaryColor(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="accentColor" className={styles.label}>Accent color (hex)</label>
                    <input id="accentColor" className={styles.input} value={accentColor} onChange={(e) => setAccentColor(e.target.value)} />
                  </div>
                </div>
                <div className={styles.field} style={{ marginTop: "1rem" }}>
                  <label htmlFor="brandDesc" className={styles.label}>Description</label>
                  <textarea id="brandDesc" className={styles.textarea} value={brandDescription} onChange={(e) => setBrandDescription(e.target.value)} />
                </div>
                <div className={styles.field} style={{ marginTop: "1rem" }}>
                  <label htmlFor="brandLogo" className={styles.label}>Brand logo (PNG, JPEG, WebP)</label>
                  {serverStatus?.storage_configured ? (
                    <input id="brandLogo" type="file" accept="image/png,image/jpeg,image/webp" onChange={handleLogoChange} />
                  ) : (
                    <div className={styles.alertInfo}>
                      Logo upload is currently unavailable because object storage is not configured
                      in this environment. You may complete brand setup without a logo.
                    </div>
                  )}
                  {logoMessage ? <div className={styles.alertOk}>{logoMessage}</div> : null}
                </div>
                <div className={styles.actions}>
                  <button type="button" className={styles.secondaryBtn} onClick={() => setStep(1)}>Back</button>
                  <button type="submit" className={styles.primaryBtn} disabled={busy}>
                    {busy ? "Saving…" : "Save & continue"}
                  </button>
                </div>
              </form>
            ) : null}

            {step === 3 ? (
              <form onSubmit={handleSaveBranch}>
                <p className={styles.eyebrow}>Step 4 of 8</p>
                <h1 className={styles.title}>First restaurant venue</h1>
                <p className={styles.subtitle}>
                  Register your primary physical dining location. Additional branches can be added
                  later.
                </p>
                <div className={styles.grid2}>
                  <div className={styles.field}>
                    <label htmlFor="branchName" className={styles.label}>Venue name</label>
                    <input id="branchName" className={styles.input} required value={branchName} onChange={(e) => setBranchName(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="branchCode" className={styles.label}>Branch code</label>
                    <input id="branchCode" className={styles.input} required placeholder="flagship-mumbai" value={branchCode} onChange={(e) => setBranchCode(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="addr1" className={styles.label}>Address line 1</label>
                    <input id="addr1" className={styles.input} required value={addr1} onChange={(e) => setAddr1(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="locality" className={styles.label}>Locality</label>
                    <input id="locality" className={styles.input} value={locality} onChange={(e) => setLocality(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="city" className={styles.label}>City</label>
                    <input id="city" className={styles.input} required value={city} onChange={(e) => setCity(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="stateRegion" className={styles.label}>State / Province</label>
                    <input id="stateRegion" className={styles.input} required value={stateRegion} onChange={(e) => setStateRegion(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="postalCode" className={styles.label}>Postal code</label>
                    <input id="postalCode" className={styles.input} required value={postalCode} onChange={(e) => setPostalCode(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="branchCountry" className={styles.label}>Country (ISO-2)</label>
                    <input id="branchCountry" className={styles.input} required maxLength={2} value={branchCountry} onChange={(e) => setBranchCountry(e.target.value.toUpperCase())} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="branchTimezone" className={styles.label}>IANA Timezone</label>
                    <input id="branchTimezone" className={styles.input} required value={branchTimezone} onChange={(e) => setBranchTimezone(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="branchCurrency" className={styles.label}>Currency (ISO-3)</label>
                    <input id="branchCurrency" className={styles.input} required maxLength={3} value={branchCurrency} onChange={(e) => setBranchCurrency(e.target.value.toUpperCase())} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="branchPhone" className={styles.label}>Contact phone</label>
                    <input id="branchPhone" className={styles.input} value={branchPhone} onChange={(e) => setBranchPhone(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="taxNumber" className={styles.label}>Tax registration (optional)</label>
                    <input id="taxNumber" className={styles.input} value={taxNumber} onChange={(e) => setTaxNumber(e.target.value)} />
                  </div>
                </div>
                <div className={styles.actions}>
                  <button type="button" className={styles.secondaryBtn} onClick={() => setStep(2)}>Back</button>
                  <button type="submit" className={styles.primaryBtn} disabled={busy}>
                    {busy ? "Saving…" : "Save & continue"}
                  </button>
                </div>
              </form>
            ) : null}

            {step === 4 ? (
              <>
                <p className={styles.eyebrow}>Step 5 of 8</p>
                <h1 className={styles.title}>Operating hours</h1>
                <p className={styles.subtitle}>
                  Configured in venue timezone ({branchTimezone}). Overnight shifts are supported.
                </p>
                <div>
                  {hours.map((row, idx) => (
                    <div key={row.day_of_week} className={styles.hoursRow}>
                      <strong>{DAY_NAMES[row.day_of_week]}</strong>
                      <label>
                        <input
                          type="checkbox"
                          checked={row.is_closed}
                          onChange={(e) => updateHour(idx, { is_closed: e.target.checked })}
                        />{" "}
                        Closed
                      </label>
                      <input
                        type="time"
                        className={styles.input}
                        disabled={row.is_closed}
                        value={row.open_time ?? "09:00"}
                        onChange={(e) => updateHour(idx, { open_time: e.target.value })}
                      />
                      <input
                        type="time"
                        className={styles.input}
                        disabled={row.is_closed}
                        value={row.close_time ?? "22:00"}
                        onChange={(e) => updateHour(idx, { close_time: e.target.value })}
                      />
                      <label>
                        <input
                          type="checkbox"
                          disabled={row.is_closed}
                          checked={row.spans_overnight}
                          onChange={(e) =>
                            updateHour(idx, { spans_overnight: e.target.checked })
                          }
                        />{" "}
                        Overnight
                      </label>
                    </div>
                  ))}
                </div>
                <div className={styles.actions}>
                  <button type="button" className={styles.secondaryBtn} onClick={() => setStep(3)}>Back</button>
                  <button type="button" className={styles.primaryBtn} onClick={() => setStep(5)}>
                    Continue to services
                  </button>
                </div>
              </>
            ) : null}

            {step === 5 ? (
              <>
                <p className={styles.eyebrow}>Step 6 of 8</p>
                <h1 className={styles.title}>Service configuration</h1>
                <p className={styles.subtitle}>
                  Select the hospitality service modes this venue intends to offer. Order
                  processing and payments are introduced in subsequent steps.
                </p>
                <div>
                  {SERVICE_MODE_META.map((meta) => {
                    const current = serviceModes.find((m) => m.service_mode === meta.key);
                    return (
                      <div key={meta.key} className={styles.modeRow}>
                        <div>
                          <div className={styles.modeTitle}>{meta.label}</div>
                          <div className={styles.modeDesc}>{meta.desc}</div>
                        </div>
                        <label>
                          <input
                            type="checkbox"
                            checked={current?.enabled ?? false}
                            onChange={() => toggleMode(meta.key)}
                          />{" "}
                          {current?.enabled ? "Enabled" : "Disabled"}
                        </label>
                      </div>
                    );
                  })}
                </div>
                <div className={styles.actions}>
                  <button type="button" className={styles.secondaryBtn} onClick={() => setStep(4)}>Back</button>
                  <button type="button" className={styles.primaryBtn} onClick={() => setStep(6)}>
                    Continue to policies
                  </button>
                </div>
              </>
            ) : null}

            {step === 6 ? (
              <form onSubmit={handleSaveVenueConfig}>
                <p className={styles.eyebrow}>Step 7 of 8</p>
                <h1 className={styles.title}>Policies &amp; preferences</h1>
                <p className={styles.subtitle}>
                  Configure restaurant profile, regional formatting, and versioned baseline
                  policies. Statutory tax rates are never hardcoded.
                </p>
                <div className={styles.grid2}>
                  <div className={styles.field}>
                    <label htmlFor="category" className={styles.label}>Restaurant category</label>
                    <input id="category" className={styles.input} required value={restaurantCategory} onChange={(e) => setRestaurantCategory(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="cuisines" className={styles.label}>Cuisines (comma-separated)</label>
                    <input id="cuisines" className={styles.input} placeholder="Modern Indian, Coastal" value={cuisinesRaw} onChange={(e) => setCuisinesRaw(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="locale" className={styles.label}>Locale</label>
                    <input id="locale" className={styles.input} value={locale} onChange={(e) => setLocale(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="dateFormat" className={styles.label}>Date format</label>
                    <input id="dateFormat" className={styles.input} value={dateFormat} onChange={(e) => setDateFormat(e.target.value)} />
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="timeFormat" className={styles.label}>Time format</label>
                    <select id="timeFormat" className={styles.select} value={timeFormat} onChange={(e) => setTimeFormat(e.target.value as "12h" | "24h")}>
                      <option value="24h">24-hour</option>
                      <option value="12h">12-hour</option>
                    </select>
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="unitSystem" className={styles.label}>Unit system</label>
                    <select id="unitSystem" className={styles.select} value={unitSystem} onChange={(e) => setUnitSystem(e.target.value as "metric" | "imperial")}>
                      <option value="metric">Metric</option>
                      <option value="imperial">Imperial</option>
                    </select>
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="guestAccess" className={styles.label}>Guest access mode</label>
                    <select id="guestAccess" className={styles.select} value={guestAccessMode} onChange={(e) => setGuestAccessMode(e.target.value)}>
                      <option value="table_session">Table session</option>
                      <option value="registered_only">Registered guests only</option>
                    </select>
                  </div>
                  <div className={styles.field}>
                    <label htmlFor="taxRef" className={styles.label}>Tax/charge reference note</label>
                    <input id="taxRef" className={styles.input} placeholder="Jurisdiction-specific configuration pending" value={taxReferenceNote} onChange={(e) => setTaxReferenceNote(e.target.value)} />
                  </div>
                </div>
                <div className={styles.field} style={{ marginTop: "1rem" }}>
                  <label htmlFor="cancelNote" className={styles.label}>Cancellation policy summary</label>
                  <textarea id="cancelNote" className={styles.textarea} value={cancellationNote} onChange={(e) => setCancellationNote(e.target.value)} />
                </div>
                <label style={{ display: "block", marginTop: "0.75rem", fontSize: "0.875rem" }}>
                  <input
                    type="checkbox"
                    checked={tableSharingAllowed}
                    onChange={(e) => setTableSharingAllowed(e.target.checked)}
                  />{" "}
                  Allow table sharing where applicable
                </label>
                <div className={styles.actions}>
                  <button type="button" className={styles.secondaryBtn} onClick={() => setStep(5)}>Back</button>
                  <button type="submit" className={styles.primaryBtn} disabled={busy}>
                    {busy ? "Saving venue…" : "Save venue & review"}
                  </button>
                </div>
              </form>
            ) : null}

            {step === 7 ? (
              <>
                <p className={styles.eyebrow}>Step 8 of 8</p>
                <h1 className={styles.title}>Review &amp; activate venue</h1>
                <p className={styles.subtitle}>
                  Confirm your persisted configuration before activating your first WHITE venue.
                </p>
                <div className={styles.reviewList}>
                  <div className={styles.reviewBlock}>
                    <p className={styles.reviewHeading}>Organization</p>
                    <p className={styles.reviewText}>
                      {displayName} ({orgSlug}) · {orgCountry} · {orgCurrency}
                    </p>
                  </div>
                  <div className={styles.reviewBlock}>
                    <p className={styles.reviewHeading}>Brand</p>
                    <p className={styles.reviewText}>
                      {brandName} ({brandSlug})
                    </p>
                  </div>
                  <div className={styles.reviewBlock}>
                    <p className={styles.reviewHeading}>Venue</p>
                    <p className={styles.reviewText}>
                      {branchName} ({branchCode}) — {city}, {stateRegion} · {branchTimezone}
                    </p>
                  </div>
                  <div className={styles.reviewBlock}>
                    <p className={styles.reviewHeading}>Enabled service modes</p>
                    <p className={styles.reviewText}>
                      {serviceModes
                        .filter((m) => m.enabled)
                        .map((m) => m.service_mode)
                        .join(", ") || "None enabled yet"}
                    </p>
                  </div>
                </div>
                <label style={{ display: "block", marginTop: "1.25rem", fontSize: "0.875rem" }}>
                  <input
                    type="checkbox"
                    checked={confirmedComplete}
                    onChange={(e) => setConfirmedComplete(e.target.checked)}
                  />{" "}
                  I confirm these details are accurate and ready to activate this venue.
                </label>
                <div className={styles.actions}>
                  <button type="button" className={styles.secondaryBtn} onClick={() => setStep(6)}>Back</button>
                  <button
                    type="button"
                    className={styles.primaryBtn}
                    disabled={busy || !confirmedComplete}
                    onClick={handleComplete}
                  >
                    {busy ? "Activating…" : "Complete setup & enter workspace"}
                  </button>
                </div>
              </>
            ) : null}
          </Card>
        )}
      </main>
    </div>
  );
}
