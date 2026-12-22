import { execFileSync } from "node:child_process";
import path from "node:path";

import { expect, test } from "@playwright/test";

const BACKEND_DIR = path.resolve(__dirname, "..", "..", "backend");
const PYTHON = path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe");

function runPy(script: string): void {
  execFileSync(PYTHON, ["-c", script], { cwd: BACKEND_DIR, stdio: "pipe" });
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

function cleanupOrdersE2E(email: string, slug: string): void {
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
      "            'DELETE FROM order_events WHERE organization_id=:oid',",
      "            'DELETE FROM order_cancellations WHERE organization_id=:oid',",
      "            'DELETE FROM order_items WHERE organization_id=:oid',",
      "            'DELETE FROM orders WHERE organization_id=:oid',",
      "            'DELETE FROM order_sequences WHERE organization_id=:oid',",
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

test.describe("WHITE Guest Cart, Independent Orders & Partial Cancellation (Real Stack)", () => {
  const tag = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
  const email = `e2e-ord-${tag}@mysa.test`;
  const password = `MysaOrd!${tag}9Z`;
  const orgSlug = `e2e-ord-org-${tag}`;
  const brandSlug = `e2e-ord-brand-${tag}`;
  const branchCode = `e2e-ord-br-${tag}`;

  test.afterAll(() => {
    cleanupOrdersE2E(email, orgSlug);
  });

  test("two anonymous browsers at same table place independent orders and partially cancel cleanly", async ({
    page,
    browser,
  }) => {
    // 1. Register, activate, sign in as owner, complete venue/menu/table/QR setup
    await page.goto("/register");
    await page.fill("#fullName", "Ord E2E Owner");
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

    const apiBase = "http://localhost:8000/api/v1";
    const cookies = await page.context().cookies("http://localhost:8000");
    const csrf = cookies.find((c) => c.name === "mysa_csrf_token")?.value ?? "";
    const headers = { "X-CSRF-Token": csrf };

    const orgId = (
      await (
        await page.request.post(`${apiBase}/onboarding/organization`, {
          headers,
          data: {
            legal_name: "Order Bistro Ltd",
            display_name: "Order Bistro",
            slug: orgSlug,
            country_code: "IN",
            timezone: "Asia/Kolkata",
            default_language: "en-IN",
            default_currency: "INR",
          },
        })
      ).json()
    ).organization.id as string;

    await page.request.put(`${apiBase}/onboarding/brand`, {
      headers,
      data: { name: "Bistro Order E2E", slug: brandSlug },
    });
    const branchId = (
      await (
        await page.request.post(`${apiBase}/onboarding/branch`, {
          headers,
          data: {
            name: "Main",
            branch_code: branchCode,
            address_line_1: "1 St Marks Rd",
            city: "Bengaluru",
            state_region: "Karnataka",
            postal_code: "560001",
            country_code: "IN",
            timezone: "Asia/Kolkata",
            currency_code: "INR",
          },
        })
      ).json()
    ).branch.id as string;
    await page.request.put(`${apiBase}/onboarding/venue`, {
      headers,
      data: {
        profile: {
          restaurant_category: "Dining",
          cuisine_categories: ["Continental"],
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
              open_time: "11:00:00",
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
    await page.request.post(`${apiBase}/onboarding/complete`, { headers });

    const menu = await (
      await page.request.post(`${apiBase}/organizations/${orgId}/menus`, {
        headers,
        data: {
          name: "Lunch Menu",
          menu_type: "lunch",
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
        data: { name: "Mains" },
      })
    ).json();
    await page.request.post(`${apiBase}/organizations/${orgId}/menus/${menu.id}/items`, {
      headers,
      data: {
        category_id: cat.id,
        name: "Saffron Risotto",
        has_variants: false,
        base_price: "500.00",
      },
    });
    const mCur = await (
      await page.request.get(`${apiBase}/organizations/${orgId}/menus/${menu.id}`)
    ).json();
    await page.request.post(`${apiBase}/organizations/${orgId}/menus/${menu.id}/publish`, {
      headers,
      data: { expected_version: mCur.version, notes: "v1" },
    });

    const tbl = await (
      await page.request.post(`${apiBase}/organizations/${orgId}/branches/${branchId}/tables`, {
        headers,
        data: { table_code: "T-05", label: "Table 5" },
      })
    ).json();
    const qr = await (
      await page.request.post(`${apiBase}/organizations/${orgId}/branches/${branchId}/qr-codes`, {
        headers,
        data: { target_type: "table", table_id: tbl.id },
      })
    ).json();
    const qrUrl = qr.public_url as string;

    // 2. Two independent anonymous browser contexts scan the SAME table QR
    const ctx1 = await browser.newContext();
    const ctx2 = await browser.newContext();
    const g1 = await ctx1.newPage();
    const g2 = await ctx2.newPage();
    try {
      await g1.goto(qrUrl);
      await expect(g1).toHaveURL(/\/menu\//);
      await g2.goto(qrUrl);
      await expect(g2).toHaveURL(/\/menu\//);

      // Guest 1 adds qty 2 of Saffron Risotto -> submits -> explicitly confirms
      await g1.getByRole("button", { name: "Add to cart" }).click();
      await g1.getByRole("dialog").getByRole("button", { name: "+" }).click();
      await g1.getByRole("dialog").getByRole("button", { name: "Add to cart" }).click();
      await g1.getByRole("button", { name: "View cart" }).click();
      await g1.getByRole("button", { name: "Submit order for confirmation" }).click();
      await expect(g1.getByText("Explicit Confirmation Required")).toBeVisible();
      await g1.getByRole("button", { name: "Confirm order" }).click();
      await expect(g1.getByText("ORD-000001")).toBeVisible();

      // Guest 2 adds qty 1 independently -> submits -> confirms
      await g2.getByRole("button", { name: "Add to cart" }).click();
      await g2.getByRole("dialog").getByRole("button", { name: "Add to cart" }).click();
      await g2.getByRole("button", { name: "View cart" }).click();
      await g2.getByRole("button", { name: "Submit order for confirmation" }).click();
      await g2.getByRole("button", { name: "Confirm order" }).click();
      await expect(g2.getByText("ORD-000002")).toBeVisible();
      await expect(g2.getByText("ORD-000001")).toHaveCount(0);

      // Guest 1 sees ONLY ORD-000001 and cancels 1 of 2 within the 2-min window
      await expect(g1.getByText("ORD-000002")).toHaveCount(0);
      await g1.getByRole("button", { name: /Cancel qty \(up to 2\)/i }).click();
      await g1.getByRole("dialog").getByRole("button", { name: "Confirm cancellation" }).click();
      await expect(g1.getByText("Cancelled 1 × Saffron Risotto")).toBeVisible();
      await expect(g1.getByText(/1 cancelled/)).toBeVisible();
      await expect(g1.getByText("INR 500.00")).toHaveCount(2);

      // Guest 2's order remains completely untouched
      await g2.getByRole("button", { name: "Refresh" }).click();
      await expect(g2.getByText(/1 × Saffron Risotto/)).toBeVisible();
      await expect(g2.getByText(/cancelled/)).toHaveCount(0);
    } finally {
      await ctx1.close();
      await ctx2.close();
    }
  });
});
