import { execFileSync } from "node:child_process";
import path from "node:path";

import { expect, test } from "@playwright/test";

const BACKEND_DIR = path.resolve(__dirname, "..", "..", "backend");
const PYTHON = path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe");

function runDbHelper(args: string[]): void {
  execFileSync(PYTHON, args, {
    cwd: BACKEND_DIR,
    stdio: "pipe",
  });
}

function activateTestUser(email: string): void {
  runDbHelper([
    "-c",
    [
      "import os, pathlib",
      "from sqlalchemy import create_engine, text",
      "env = dict(l.split('=',1) for l in pathlib.Path('.env').read_text().splitlines() if '=' in l and not l.startswith('#'))",
      "eng = create_engine(env['MIGRATION_DATABASE_URL'])",
      "with eng.begin() as c:",
      "    c.execute(text(\"UPDATE users SET status='active', email_verified_at=now() WHERE email=:e\"), {'e': " +
        JSON.stringify(email) +
        "})",
      "eng.dispose()",
    ].join("\n"),
  ]);
}

function cleanupTestRun(email: string, slug: string): void {
  runDbHelper([
    "-c",
    [
      "import pathlib",
      "from sqlalchemy import create_engine, text",
      "env = dict(l.split('=',1) for l in pathlib.Path('.env').read_text().splitlines() if '=' in l and not l.startswith('#'))",
      "eng = create_engine(env['MIGRATION_DATABASE_URL'])",
      "with eng.begin() as c:",
      "    c.execute(text(\"SELECT set_config('app.scope', 'platform', true)\"))",
      `    oid = c.execute(text("SELECT id FROM organizations WHERE slug=:s"), {'s': ${JSON.stringify(slug)}}).scalar_one_or_none()`,
      "    if oid:",
      "        for t in ('audit_events','venue_policies','venue_service_modes','venue_operating_hours','venue_profiles','onboarding_sessions','membership_branch_access','membership_roles','organization_memberships','storage_assets','branches','brands'):",
      "            c.execute(text(f'DELETE FROM {t} WHERE organization_id=:oid'), {'oid': oid})",
      "        c.execute(text('DELETE FROM organizations WHERE id=:oid'), {'oid': oid})",
      `    uid = c.execute(text("SELECT id FROM users WHERE email=:e"), {'e': ${JSON.stringify(email)}}).scalar_one_or_none()`,
      "    if uid:",
      "        c.execute(text('DELETE FROM onboarding_sessions WHERE user_id=:u'), {'u': uid})",
      "        c.execute(text('DELETE FROM audit_events WHERE entity_id=:u'), {'u': uid})",
      "        c.execute(text(\"DELETE FROM audit_events WHERE organization_id IS NULL AND actor_id=:s\"), {'s': str(uid)})",
      "        c.execute(text('DELETE FROM users WHERE id=:u'), {'u': uid})",
      "eng.dispose()",
    ].join("\n"),
  ]);
}

test.describe("WHITE Onboarding & Workspace End-to-End (Real Stack)", () => {
  const tag = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
  const email = `e2e-owner-${tag}@mysa.test`;
  const password = `MysaE2E!${tag}9Z`;
  const orgSlug = `e2e-org-${tag}`;
  const brandSlug = `e2e-brand-${tag}`;
  const branchCode = `e2e-branch-${tag}`;

  test.afterAll(() => {
    cleanupTestRun(email, orgSlug);
  });

  test("redirects unauthenticated visitors and completes full real onboarding flow", async ({
    page,
  }) => {
    // 1. Unauthenticated access redirects to /login
    await page.goto("/app");
    await expect(page).toHaveURL(/\/login$/);

    // 2. Register real account
    await page.goto("/register");
    await page.fill("#fullName", "E2E Owner");
    await page.fill("#email", email);
    await page.fill("#password", password);
    await page.click('button[type="submit"]');
    await expect(page.getByRole("status")).toBeVisible();

    // Activate via test-only DB helper (email provider is intentionally unconfigured)
    activateTestUser(email);

    // 3. Login via real backend cookies + CSRF
    await page.goto("/login");
    await page.fill("#email", email);
    await page.fill("#password", password);
    await page.click('button[type="submit"]');
    await expect(page).toHaveURL(/\/app$/);
    await expect(page.getByText("Complete restaurant onboarding")).toBeVisible();

    // 4. Enter 8-step WHITE onboarding wizard
    await page.click('a[href="/onboarding"]:has-text("Continue setup")');
    await expect(page).toHaveURL(/\/onboarding$/);
    await expect(page.getByText("Welcome to MYSA WHITE")).toBeVisible();
    await page.click('button:has-text("Begin business setup")');

    // Step 2: Organization
    await page.fill("#legalName", "E2E Hospitality Pvt Ltd");
    await page.fill("#displayName", "Maison E2E");
    await page.fill("#orgSlug", orgSlug);
    await page.click('button:has-text("Save & continue")');

    // Step 3: Brand
    await expect(page.getByText("Brand identity")).toBeVisible();
    await page.fill("#brandName", "Lumiere E2E");
    await page.fill("#brandSlug", brandSlug);
    await page.click('button:has-text("Save & continue")');

    // Step 4: Branch / Venue
    await expect(page.getByText("First restaurant venue")).toBeVisible();
    await page.fill("#branchName", "Colaba Flagship");
    await page.fill("#branchCode", branchCode);
    await page.fill("#addr1", "10 Marine Drive");
    await page.fill("#city", "Mumbai");
    await page.fill("#stateRegion", "Maharashtra");
    await page.fill("#postalCode", "400001");
    await page.click('button:has-text("Save & continue")');

    // Step 5: Hours
    await expect(page.getByText("Operating hours")).toBeVisible();
    await page.click('button:has-text("Continue to services")');

    // Step 6: Service configuration
    await expect(page.getByText("Service configuration")).toBeVisible();
    await page.locator('input[type="checkbox"]').first().check();
    await page.click('button:has-text("Continue to policies")');

    // Step 7: Policies & preferences
    await expect(page.getByText("Policies & preferences")).toBeVisible();
    await page.fill("#cuisines", "Modern Indian");
    await page.click('button:has-text("Save venue & review")');

    // Step 8: Review & complete
    await expect(page.getByText("Review & activate venue")).toBeVisible();
    await page.getByText("I confirm these details are accurate").click();
    await page.click('button:has-text("Complete setup & enter workspace")');

    // 5. Land on real WHITE workspace and verify persistence across reload
    await expect(page).toHaveURL(/\/app$/);
    await expect(page.getByRole("heading", { name: "Maison E2E" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Colaba Flagship" })).toBeVisible();
    await expect(page.getByText("Venue active")).toBeVisible();

    await page.reload();
    await expect(page.getByRole("heading", { name: "Maison E2E" })).toBeVisible();
    await expect(page.getByRole("heading", { name: "Colaba Flagship" })).toBeVisible();
    await expect(page.getByText("Venue active")).toBeVisible();
  });
});
