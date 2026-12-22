import { execFileSync } from "node:child_process";
import path from "node:path";

import { expect, test } from "@playwright/test";

const BACKEND_DIR = path.resolve(__dirname, "..", "..", "backend");
const PYTHON = path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe");

function runPy(script: string): void {
  execFileSync(PYTHON, ["-c", script], {
    cwd: BACKEND_DIR,
    stdio: "pipe",
  });
}

function activateTestUser(email: string): void {
  runPy(
    [
      "import pathlib",
      "from sqlalchemy import create_engine, text",
      "env = dict(l.split('=',1) for l in pathlib.Path('.env').read_text().splitlines() if '=' in l and not l.startswith('#'))",
      "eng = create_engine(env['MIGRATION_DATABASE_URL'])",
      "with eng.begin() as c:",
      `    c.execute(text("UPDATE users SET status='active', email_verified_at=now() WHERE email=:e"), {'e': ${JSON.stringify(email)}})`,
      "eng.dispose()",
    ].join("\n"),
  );
}

function cleanupQrE2E(email: string, slug: string): void {
  runPy(
    [
      "import pathlib",
      "from sqlalchemy import create_engine, text",
      "env = dict(l.split('=',1) for l in pathlib.Path('.env').read_text().splitlines() if '=' in l and not l.startswith('#'))",
      "eng = create_engine(env['MIGRATION_DATABASE_URL'])",
      "with eng.begin() as c:",
      "    c.execute(text(\"SELECT set_config('app.scope', 'platform', true)\"))",
      `    oid = c.execute(text("SELECT id FROM organizations WHERE slug=:s"), {'s': ${JSON.stringify(slug)}}).scalar_one_or_none()`,
      "    if oid:",
      "        for stmt in (",
      "            'DELETE FROM guest_sessions WHERE organization_id=:oid',",
      "            'UPDATE qr_identities SET rotated_from_qr_id = NULL WHERE organization_id=:oid',",
      "            'DELETE FROM qr_identities WHERE organization_id=:oid',",
      "            'DELETE FROM dining_tables WHERE organization_id=:oid',",
      "            'UPDATE menus SET current_published_version_id = NULL WHERE organization_id=:oid',",
      "            'DELETE FROM menu_versions WHERE organization_id=:oid',",
      "            'DELETE FROM menu_item_branch_overrides WHERE organization_id=:oid',",
      "            'DELETE FROM menu_item_modifier_groups WHERE organization_id=:oid',",
      "            'DELETE FROM menu_item_variants WHERE organization_id=:oid',",
      "            'DELETE FROM menu_items WHERE organization_id=:oid',",
      "            'DELETE FROM menu_categories WHERE organization_id=:oid',",
      "            'DELETE FROM menu_branch_assignments WHERE organization_id=:oid',",
      "            'DELETE FROM menus WHERE organization_id=:oid',",
      "            'DELETE FROM modifier_options WHERE organization_id=:oid',",
      "            'DELETE FROM modifier_groups WHERE organization_id=:oid',",
      "            'DELETE FROM audit_events WHERE organization_id=:oid',",
      "            'DELETE FROM venue_policies WHERE organization_id=:oid',",
      "            'DELETE FROM venue_service_modes WHERE organization_id=:oid',",
      "            'DELETE FROM venue_operating_hours WHERE organization_id=:oid',",
      "            'DELETE FROM venue_profiles WHERE organization_id=:oid',",
      "            'DELETE FROM onboarding_sessions WHERE organization_id=:oid',",
      "            'DELETE FROM membership_branch_access WHERE organization_id=:oid',",
      "            'DELETE FROM membership_roles WHERE organization_id=:oid',",
      "            'DELETE FROM organization_memberships WHERE organization_id=:oid',",
      "            'UPDATE brands SET logo_asset_id = NULL WHERE organization_id=:oid',",
      "            'DELETE FROM storage_assets WHERE organization_id=:oid',",
      "            'DELETE FROM branches WHERE organization_id=:oid',",
      "            'DELETE FROM brands WHERE organization_id=:oid',",
      "            'DELETE FROM organizations WHERE id=:oid',",
      "        ):",
      "            c.execute(text(stmt), {'oid': oid})",
      `    uid = c.execute(text("SELECT id FROM users WHERE email=:e"), {'e': ${JSON.stringify(email)}}).scalar_one_or_none()`,
      "    if uid:",
      "        c.execute(text('DELETE FROM onboarding_sessions WHERE user_id=:u'), {'u': uid})",
      "        c.execute(text('DELETE FROM audit_events WHERE entity_id=:u'), {'u': uid})",
      "        c.execute(text(\"DELETE FROM audit_events WHERE organization_id IS NULL AND actor_id=:s\"), {'s': str(uid)})",
      "        c.execute(text('DELETE FROM users WHERE id=:u'), {'u': uid})",
      "eng.dispose()",
    ].join("\n"),
  );
}

test.describe("WHITE QR Entry & Anonymous Customer Digital Menu (Real Stack)", () => {
  const tag = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
  const email = `e2e-qr-${tag}@mysa.test`;
  const password = `MysaQr!${tag}9Z`;
  const orgSlug = `e2e-qr-org-${tag}`;
  const brandSlug = `e2e-qr-brand-${tag}`;
  const branchCode = `e2e-qr-br-${tag}`;

  test.afterAll(() => {
    cleanupQrE2E(email, orgSlug);
  });

  test("table QR -> anonymous menu -> draft isolation -> republish -> revoke blocks new session", async ({
    page,
    browser,
  }) => {
    // 1. Register, activate, and sign in as org owner
    await page.goto("/register");
    await page.fill("#fullName", "QR E2E Owner");
    await page.fill("#email", email);
    await page.fill("#password", password);
    await page.click('button[type="submit"]');
    await expect(page.getByRole("status")).toBeVisible();
    activateTestUser(email);

    await page.goto("/login");
    await page.fill("#email", email);
    await page.fill("#password", password);
    await page.click('button[type="submit"]');
    await expect(page).toHaveURL(/\/app$/);

    // Complete onboarding through real APIs so branch becomes 'active'
    const apiBase = "http://localhost:8000/api/v1";
    const cookies = await page.context().cookies("http://localhost:8000");
    const csrf = cookies.find((c) => c.name === "mysa_csrf_token")?.value ?? "";
    const headers = { "X-CSRF-Token": csrf };

    const orgRes = await page.request.post(`${apiBase}/onboarding/organization`, {
      headers,
      data: {
        legal_name: "Atelier QR Ltd",
        display_name: "Atelier QR",
        slug: orgSlug,
        country_code: "IN",
        timezone: "Asia/Kolkata",
        default_language: "en-IN",
        default_currency: "INR",
      },
    });
    expect(orgRes.ok()).toBe(true);
    const orgId = (await orgRes.json()).organization.id as string;

    const brandRes = await page.request.put(`${apiBase}/onboarding/brand`, {
      headers,
      data: { name: "Maison Atelier", slug: brandSlug },
    });
    expect(brandRes.ok(), await brandRes.text()).toBe(true);
    const branchRes = await page.request.post(`${apiBase}/onboarding/branch`, {
      headers,
      data: {
        name: "Indiranagar",
        branch_code: branchCode,
        address_line_1: "100 Feet Rd",
        city: "Bengaluru",
        state_region: "Karnataka",
        postal_code: "560038",
        country_code: "IN",
        timezone: "Asia/Kolkata",
        currency_code: "INR",
      },
    });
    expect(branchRes.ok(), await branchRes.text()).toBe(true);
    const branchId = (await branchRes.json()).branch.id as string;

    await page.request.put(`${apiBase}/onboarding/venue`, {
      headers,
      data: {
        profile: {
          restaurant_category: "Bistro",
          cuisine_categories: ["Contemporary"],
          locale: "en-IN",
          date_format: "DD MMM YYYY",
          time_format: "24h",
          unit_system: "metric",
        },
        operating_hours: {
          intervals: [
            {
              day_of_week: 0,
              is_closed: false,
              open_time: "12:00:00",
              close_time: "23:00:00",
              spans_overnight: false,
            },
          ],
        },
        service_modes: {
          modes: [{ service_mode: "dine_in", enabled: true, availability_status: "configured" }],
        },
        policies: { policies: [{ policy_type: "cancellation", settings: {} }] },
      },
    });
    const doneRes = await page.request.post(`${apiBase}/onboarding/complete`, { headers });
    expect(doneRes.ok()).toBe(true);

    // Create, assign, and publish v1 menu
    const menu = await (
      await page.request.post(`${apiBase}/organizations/${orgId}/menus`, {
        headers,
        data: {
          name: "Evening Tasting",
          menu_type: "dinner",
          timezone: "Asia/Kolkata",
          currency_code: "INR",
        },
      })
    ).json();
    await page.request.put(`${apiBase}/organizations/${orgId}/menus/${menu.id}/branches`, {
      headers,
      data: { assignments: [{ branch_id: branchId, is_active: true }] },
    });
    const cat = await (
      await page.request.post(`${apiBase}/organizations/${orgId}/menus/${menu.id}/categories`, {
        headers,
        data: { name: "First Course" },
      })
    ).json();
    const item = await (
      await page.request.post(`${apiBase}/organizations/${orgId}/menus/${menu.id}/items`, {
        headers,
        data: {
          category_id: cat.id,
          name: "Roasted Heirloom Carrot",
          short_description: "Whipped feta and pistachio dukkah",
          has_variants: true,
          base_price: null,
          dietary_labels: ["vegetarian"],
          allergen_status: "declared",
          allergen_codes: ["milk", "tree_nuts"],
          variants: [
            { name: "Half", price: "320.00", is_default: true },
            { name: "Full", price: "510.00" },
          ],
        },
      })
    ).json();
    const curMenu = await (
      await page.request.get(`${apiBase}/organizations/${orgId}/menus/${menu.id}`)
    ).json();
    const pub1 = await page.request.post(
      `${apiBase}/organizations/${orgId}/menus/${menu.id}/publish`,
      { headers, data: { expected_version: curMenu.version, notes: "v1" } },
    );
    expect(pub1.ok()).toBe(true);

    // 2. Owner opens /app -> Tables & QR, creates Table 7, generates QR
    await page.goto("/app");
    await page.getByRole("link", { name: /Tables & QR/i }).click();
    await expect(page).toHaveURL(/\/app\/qr$/);
    await page.fill("#tableCodeInput", "T-07");
    await page.fill("#tableLabelInput", "Table 7");
    await page.fill("#tableSectionInput", "Garden");
    await page.click('button:has-text("Create table")');
    await expect(page.getByText("Table 7", { exact: true })).toBeVisible();

    await page.getByRole("button", { name: "Generate QR" }).click();
    await expect(page.getByText("One-Time QR Credential")).toBeVisible();
    const qrUrl = await page.locator('a[href*="/m/"]').getAttribute("href");
    expect(qrUrl).toBeTruthy();

    // 3. Separate ANONYMOUS browser context opens generated QR URL
    const anonContext = await browser.newContext();
    const anonPage = await anonContext.newPage();
    try {
      await anonPage.goto(qrUrl!);
      await expect(anonPage).toHaveURL(/\/menu\//);
      await expect(anonPage.getByRole("heading", { name: "Maison Atelier" })).toBeVisible();
      await expect(anonPage.getByText(/Table 7 · Garden/)).toBeVisible();
      await expect(anonPage.getByText("Evening Tasting · v1")).toBeVisible();
      await expect(anonPage.getByText("Roasted Heirloom Carrot")).toBeVisible();
      await expect(anonPage.getByText("INR 320.00")).toBeVisible();
      await expect(anonPage.getByText("Contains: Milk, Tree Nuts")).toBeVisible();

      // 4. Owner edits draft menu — customer's published v1 view MUST NOT change!
      const patchRes = await page.request.patch(
        `${apiBase}/organizations/${orgId}/menus/${menu.id}/items/${item.id}`,
        { headers, data: { expected_version: item.version, name: "Draft Renamed Carrot" } },
      );
      expect(patchRes.ok()).toBe(true);
      await anonPage.reload();
      await expect(anonPage.getByText("Roasted Heirloom Carrot")).toBeVisible();
      await expect(anonPage.getByText("Draft Renamed Carrot")).toHaveCount(0);

      // 5. Owner publishes v2 — customer reload now sees v2!
      const curMenu2 = await (
        await page.request.get(`${apiBase}/organizations/${orgId}/menus/${menu.id}`)
      ).json();
      const pub2 = await page.request.post(
        `${apiBase}/organizations/${orgId}/menus/${menu.id}/publish`,
        { headers, data: { expected_version: curMenu2.version, notes: "v2" } },
      );
      expect(pub2.ok()).toBe(true);
      await anonPage.reload();
      await expect(anonPage.getByText("Evening Tasting · v2")).toBeVisible();
      await expect(anonPage.getByText("Draft Renamed Carrot")).toBeVisible();

      // 6. Owner revokes QR — fresh anonymous scan MUST fail!
      page.once("dialog", (d) => d.accept());
      await page.getByRole("button", { name: "Revoke" }).click();
      await expect(page.getByText("QR credential revoked.")).toBeVisible();

      const anonContext2 = await browser.newContext();
      const anonPage2 = await anonContext2.newPage();
      try {
        await anonPage2.goto(qrUrl!);
        await expect(anonPage2.getByRole("heading", { name: "QR code revoked" })).toBeVisible();
      } finally {
        await anonContext2.close();
      }
    } finally {
      await anonContext.close();
    }
  });
});
