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

function cleanupBillingE2E(email: string, slug: string): void {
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
      "            'DELETE FROM financial_ledger_entries WHERE organization_id=:oid',",
      "            'DELETE FROM reconciliation_records WHERE organization_id=:oid',",
      "            'DELETE FROM receipts WHERE organization_id=:oid',",
      "            'DELETE FROM refunds WHERE organization_id=:oid',",
      "            'DELETE FROM tips WHERE organization_id=:oid',",
      "            'DELETE FROM cash_payments WHERE organization_id=:oid',",
      "            'DELETE FROM payment_allocations WHERE organization_id=:oid',",
      "            'DELETE FROM payment_transactions WHERE organization_id=:oid',",
      "            'DELETE FROM payment_intents WHERE organization_id=:oid',",
      "            'DELETE FROM bill_splits WHERE organization_id=:oid',",
      "            'DELETE FROM bill_adjustments WHERE organization_id=:oid',",
      "            'DELETE FROM bill_line_items WHERE organization_id=:oid',",
      "            'DELETE FROM bill_orders WHERE organization_id=:oid',",
      "            'DELETE FROM bills WHERE organization_id=:oid',",
      "            'DELETE FROM payment_provider_configurations WHERE organization_id=:oid',",
      "            'DELETE FROM tax_policy_versions WHERE organization_id=:oid',",
      "            'DELETE FROM tax_policies WHERE organization_id=:oid',",
      "            'DELETE FROM tax_categories WHERE organization_id=:oid',",
      "            'DELETE FROM bill_sequences WHERE organization_id=:oid',",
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

test.describe("WHITE Billing, Tax Policy, Sandbox Payment, Cash & Owner Overview (Real Stack)", () => {
  const tag = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
  const email = `e2e-bill-${tag}@mysa.test`;
  const password = `MysaBill!${tag}9Z`;
  const orgSlug = `e2e-bill-org-${tag}`;
  const brandSlug = `e2e-bill-brand-${tag}`;
  const branchCode = `e2e-bill-br-${tag}`;

  test.afterAll(() => {
    cleanupBillingE2E(email, orgSlug);
  });

  test("tax policy, 2 guests order, bill/split/sandbox webhook/cash/receipt/overview", async ({
    page,
    browser,
  }) => {
    // 1. Owner registers & signs in
    await page.goto("/register");
    await page.fill("#fullName", "Billing E2E Owner");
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

    const orgRes = await page.request.post(`${apiBase}/onboarding/organization`, {
      headers,
      data: {
        legal_name: "Atelier Billing Ltd",
        display_name: "Atelier Billing",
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
      data: { name: "Atelier Billing Brand", slug: brandSlug },
    });
    expect(brandRes.ok(), await brandRes.text()).toBe(true);

    const brRes = await page.request.post(`${apiBase}/onboarding/branch`, {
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
    expect(brRes.ok(), await brRes.text()).toBe(true);
    const branchId = (await brRes.json()).branch.id as string;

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
              open_time: "10:00:00",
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

    // 2. Owner configures tax policy through real /app/billing UI
    await page.goto("/app/billing");
    await page.getByRole("button", { name: "Tax Policies" }).click();
    await page.getByRole("button", { name: "Save & Activate Tax Policy" }).click();
    await expect(
      page.getByText("Tax policy created and activated for new draft bills."),
    ).toBeVisible();

    // 3. Publish menu & create table + QR
    const menuId = (
      await (
        await page.request.post(`${apiBase}/organizations/${orgId}/menus`, {
          headers,
          data: {
            name: "Billing Menu",
            menu_type: "all_day",
            timezone: "Asia/Kolkata",
            currency_code: "INR",
          },
        })
      ).json()
    ).id as string;
    await page.request.put(`${apiBase}/organizations/${orgId}/menus/${menuId}/branches`, {
      headers,
      data: { assignments: [{ branch_id: branchId, is_active: true }] },
    });
    const catId = (
      await (
        await page.request.post(`${apiBase}/organizations/${orgId}/menus/${menuId}/categories`, {
          headers,
          data: { name: "Signatures" },
        })
      ).json()
    ).id as string;
    await page.request.post(`${apiBase}/organizations/${orgId}/menus/${menuId}/items`, {
      headers,
      data: {
        category_id: catId,
        name: "Saffron Risotto",
        has_variants: false,
        base_price: "500.00",
      },
    });
    const mv = (
      await (await page.request.get(`${apiBase}/organizations/${orgId}/menus/${menuId}`)).json()
    ).version as number;
    await page.request.post(`${apiBase}/organizations/${orgId}/menus/${menuId}/publish`, {
      headers,
      data: { expected_version: mv, notes: "v1" },
    });
    const tblId = (
      await (
        await page.request.post(
          `${apiBase}/organizations/${orgId}/branches/${branchId}/tables`,
          { headers, data: { table_code: "B7", label: "Table B7" } },
        )
      ).json()
    ).id as string;
    const qrToken = (
      await (
        await page.request.post(
          `${apiBase}/organizations/${orgId}/branches/${branchId}/qr-codes`,
          { headers, data: { target_type: "table", table_id: tblId } },
        )
      ).json()
    ).raw_token as string;

    // 4. Two anonymous guests scan same QR & place independent orders
    const ctx1 = await browser.newContext();
    const ctx2 = await browser.newContext();
    try {
      const g1 = await ctx1.newPage();
      const g2 = await ctx2.newPage();

      await g1.goto(`/m/${qrToken}`);
      await expect(g1).toHaveURL(/\/menu\//);
      await g1.getByRole("button", { name: "Add to cart" }).click();
      await g1.getByRole("dialog").getByRole("button", { name: "Add to cart" }).click();
      await g1.getByRole("button", { name: "View cart" }).click();
      await g1.getByRole("button", { name: "Submit order for confirmation" }).click();
      await g1.getByRole("button", { name: "Confirm order" }).click();
      await expect(g1.getByText("ORD-000001")).toBeVisible();

      await g2.goto(`/m/${qrToken}`);
      await expect(g2).toHaveURL(/\/menu\//);
      await g2.getByRole("button", { name: "Add to cart" }).click();
      await g2.getByRole("dialog").getByRole("button", { name: "Add to cart" }).click();
      await g2.getByRole("button", { name: "View cart" }).click();
      await g2.getByRole("button", { name: "Submit order for confirmation" }).click();
      await g2.getByRole("button", { name: "Confirm order" }).click();
      await expect(g2.getByText("ORD-000002")).toBeVisible();

      // 5. Staff generates bill for ORD-000001, finalizes it & splits equally (2 x 262.50)
      await page.goto("/app/billing");
      await expect(page.getByText(/ORD-000001/)).toBeVisible();
      await page.getByLabel(/ORD-000001/).check();
      await page.getByRole("button", { name: /Generate Draft Bill/i }).click();
      await expect(page.getByText(/Generated draft bill BILL-000001/)).toBeVisible();
      await page.getByRole("button", { name: "Finalize Bill & Post Ledger" }).click();
      await expect(page.getByText(/Finalized BILL-000001/)).toBeVisible();
      await page.getByRole("button", { name: "Split Equally" }).click();
      await expect(page.getByText(/Bill split equally into 2 shares/)).toBeVisible();

      // 6. Guest 1 views finalized bill, adds tip, tests failed sandbox webhook, then verifies success
      await g1.getByRole("button", { name: "My Bill" }).click();
      await expect(g1.getByRole("heading", { name: "BILL-000001" })).toBeVisible();
      await expect(g1.getByText(/CGST \(2\.5%\)/)).toBeVisible();
      await g1.getByLabel(/Share 1/i).check();
      await g1.getByRole("button", { name: "10%" }).click();
      await g1.getByRole("button", { name: /Pay via UPI \(sandbox\)/i }).click();
      await expect(g1.getByText(/bill is NOT paid until verified/i)).toBeVisible();

      // Failed webhook leaves bill unpaid
      await g1.getByRole("button", { name: "Simulate Failure" }).click();
      await expect(g1.getByText(/Bill remains unpaid/i)).toBeVisible();

      // Retry & verify signed success webhook -> partial settlement & receipt issued
      await g1.getByRole("button", { name: /Pay via UPI \(sandbox\)/i }).click();
      await g1.getByRole("button", { name: "Verify Sandbox Payment" }).first().click();
      await expect(g1.getByText(/Signed webhook verified/i)).toBeVisible();
      await expect(g1.getByText("RCPT-000001", { exact: true })).toBeVisible();

      // 7. Guest 2 remains strictly isolated from Guest 1's bill/payment/receipts
      await g2.getByRole("button", { name: "My Bill" }).click();
      await expect(g2.getByText("No bill generated yet")).toBeVisible();
      await expect(g2.getByText("RCPT-000001")).toHaveCount(0);

      // 8. Staff confirms cash payment for remaining balance (262.50)
      await page.goto("/app/billing");
      await page.getByRole("button", { name: "Confirm Cash Payment" }).click();
      await expect(page.getByText(/Cash payment confirmed\. Issued receipt RCPT-000002/)).toBeVisible();

      // 9. Owner Financial Overview reflects verified totals + balanced double-entry ledger
      await page.getByRole("button", { name: "Owner Financial Overview" }).click();
      await expect(page.getByText("INR 525.00").first()).toBeVisible();
      await expect(page.getByText("YES", { exact: true })).toBeVisible();
    } finally {
      await ctx1.close();
      await ctx2.close();
    }
  });
});
