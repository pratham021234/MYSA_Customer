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

function cleanupKdsE2E(email: string, slug: string): void {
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
      "            'DELETE FROM kitchen_ticket_events WHERE organization_id=:oid',",
      "            'DELETE FROM kitchen_ticket_items WHERE organization_id=:oid',",
      "            'DELETE FROM kitchen_tickets WHERE organization_id=:oid',",
      "            'DELETE FROM kitchen_station_assignments WHERE organization_id=:oid',",
      "            'DELETE FROM kitchen_stations WHERE organization_id=:oid',",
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

test.describe("WHITE Staff Dispatch, Multi-Station KDS & Live Guest Status (Real Stack)", () => {
  const tag = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
  const email = `e2e-kds-${tag}@mysa.test`;
  const password = `MysaKds!${tag}9Z`;
  const orgSlug = `e2e-kds-org-${tag}`;
  const brandSlug = `e2e-kds-brand-${tag}`;
  const branchCode = `e2e-kds-br-${tag}`;

  test.afterAll(() => {
    cleanupKdsE2E(email, orgSlug);
  });

  test("owner configures stations, 2 guests order, staff dispatches 1 order, KDS prepares partial qty", async ({
    page,
    browser,
  }) => {
    await page.goto("/register");
    await page.fill("#fullName", "KDS E2E Owner");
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
            legal_name: "KDS Bistro Ltd",
            display_name: "KDS Bistro",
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
      data: { name: "Atelier KDS", slug: brandSlug },
    });
    const branchId = (
      await (
        await page.request.post(`${apiBase}/onboarding/branch`, {
          headers,
          data: {
            name: "Main",
            branch_code: branchCode,
            address_line_1: "1 MG Rd",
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
          cuisine_categories: ["Italian"],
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
        data: { name: "All-Day", menu_type: "all_day", timezone: "Asia/Kolkata", currency_code: "INR" },
      })
    ).json();
    await page.request.put(`${apiBase}/organizations/${orgId}/menus/${menu.id}/branches`, {
      headers,
      data: { assignments: [{ branch_id: branchId, is_active: true }] },
    });
    const catPizza = await (
      await page.request.post(`${apiBase}/organizations/${orgId}/menus/${menu.id}/categories`, {
        headers,
        data: { name: "Pizza" },
      })
    ).json();
    const pizzaItem = await (
      await page.request.post(`${apiBase}/organizations/${orgId}/menus/${menu.id}/items`, {
        headers,
        data: { category_id: catPizza.id, name: "Margherita", has_variants: false, base_price: "480.00" },
      })
    ).json();
    const mCur = await (await page.request.get(`${apiBase}/organizations/${orgId}/menus/${menu.id}`)).json();
    await page.request.post(`${apiBase}/organizations/${orgId}/menus/${menu.id}/publish`, {
      headers,
      data: { expected_version: mCur.version, notes: "v1" },
    });

    // Configure Pizza station & route Margherita to it
    await page.goto("/app/kitchen");
    await page.fill("#stCodeInput", "PIZZA");
    await page.fill("#stNameInput", "Pizza Station");
    await page.click('button:has-text("Create station")');
    await expect(page.getByText('Station "Pizza Station" created.')).toBeVisible();

    const stations = await (
      await page.request.get(`${apiBase}/organizations/${orgId}/branches/${branchId}/kitchen/stations`)
    ).json();
    const pizzaStationId = stations[0].id as string;
    await page.request.post(
      `${apiBase}/organizations/${orgId}/branches/${branchId}/kitchen/assignments`,
      { headers, data: { station_id: pizzaStationId, menu_item_id: pizzaItem.id } },
    );

    const tbl = await (
      await page.request.post(`${apiBase}/organizations/${orgId}/branches/${branchId}/tables`, {
        headers,
        data: { table_code: "T-03", label: "Table 3" },
      })
    ).json();
    const qr = await (
      await page.request.post(`${apiBase}/organizations/${orgId}/branches/${branchId}/qr-codes`, {
        headers,
        data: { target_type: "table", table_id: tbl.id },
      })
    ).json();

    // Two independent anonymous customers confirm orders
    const ctx1 = await browser.newContext();
    const ctx2 = await browser.newContext();
    const g1 = await ctx1.newPage();
    const g2 = await ctx2.newPage();
    try {
      await g1.goto(qr.public_url);
      await g1.getByRole("button", { name: "Add to cart" }).click();
      await g1.getByRole("dialog").getByRole("button", { name: "+" }).click();
      await g1.getByRole("dialog").getByRole("button", { name: "Add to cart" }).click();
      await g1.getByRole("button", { name: "View cart" }).click();
      await g1.getByRole("button", { name: "Submit order for confirmation" }).click();
      await g1.getByRole("button", { name: "Confirm order" }).click();
      await expect(g1.getByText("ORD-000001")).toBeVisible();

      await g2.goto(qr.public_url);
      await g2.getByRole("button", { name: "Add to cart" }).click();
      await g2.getByRole("dialog").getByRole("button", { name: "Add to cart" }).click();
      await g2.getByRole("button", { name: "View cart" }).click();
      await g2.getByRole("button", { name: "Submit order for confirmation" }).click();
      await g2.getByRole("button", { name: "Confirm order" }).click();
      await expect(g2.getByText("ORD-000002")).toBeVisible();

      // Staff sees both in inbox, dispatches ONLY ORD-000001
      await page.goto("/app/orders");
      await expect(page.getByText("ORD-000001")).toBeVisible();
      await expect(page.getByText("ORD-000002")).toBeVisible();
      await page.getByText("ORD-000001").click();
      await page.getByRole("button", { name: "Dispatch all eligible items to kitchen" }).click();
      await expect(page.getByText("Dispatched ORD-000001 to 1 kitchen station(s).")).toBeVisible();

      // KDS shows ONLY ORD-000001 (ORD-000002 must NOT appear!)
      await page.goto(`/app/kitchen/${pizzaStationId}?orgId=${orgId}&branchId=${branchId}`);
      await expect(page.getByRole("heading", { name: "ORD-000001" })).toBeVisible();
      await expect(page.getByText("ORD-000002")).toHaveCount(0);

      // Kitchen starts & marks 1 of 2 ready
      await page.getByRole("button", { name: "Start" }).click();
      await page.getByRole("button", { name: "Ready 1" }).click();
      await expect(page.getByText("Ready:1")).toBeVisible();

      // Customer 1 sees updated status; Customer 2 stays isolated
      await g1.getByRole("button", { name: "Refresh" }).click();
      await expect(g1.getByText(/Status: Partially Ready · 2 dispatched/i)).toBeVisible();
      await expect(g1.getByText("ORD-000002")).toHaveCount(0);
    } finally {
      await ctx1.close();
      await ctx2.close();
    }
  });
});
