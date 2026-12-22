import { execFileSync } from "node:child_process";
import path from "node:path";

import { expect, test } from "@playwright/test";

const BACKEND_DIR = path.resolve(__dirname, "..", "..", "backend");
const PYTHON = path.join(BACKEND_DIR, ".venv", "Scripts", "python.exe");

function runPy(script: string): string {
  return execFileSync(PYTHON, ["-c", script], {
    cwd: BACKEND_DIR,
    encoding: "utf-8",
    stdio: ["ignore", "pipe", "pipe"],
  }).trim();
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

function cleanupMenuE2E(email: string, slug: string): void {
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
      "        c.execute(text('UPDATE menus SET current_published_version_id = NULL WHERE organization_id=:oid'), {'oid': oid})",
      "        for t in ('menu_versions','menu_item_branch_overrides','menu_item_modifier_groups','menu_item_variants','menu_items','menu_categories','menu_branch_assignments','menus','modifier_options','modifier_groups','audit_events','onboarding_sessions','membership_branch_access','membership_roles','organization_memberships','storage_assets','branches','brands'):",
      "            c.execute(text(f'DELETE FROM {t} WHERE organization_id=:oid'), {'oid': oid})",
      "        c.execute(text('DELETE FROM organizations WHERE id=:oid'), {'oid': oid})",
      `    uid = c.execute(text("SELECT id FROM users WHERE email=:e"), {'e': ${JSON.stringify(email)}}).scalar_one_or_none()`,
      "    if uid:",
      "        c.execute(text('DELETE FROM audit_events WHERE entity_id=:u'), {'u': uid})",
      "        c.execute(text(\"DELETE FROM audit_events WHERE organization_id IS NULL AND actor_id=:s\"), {'s': str(uid)})",
      "        c.execute(text('DELETE FROM users WHERE id=:u'), {'u': uid})",
      "eng.dispose()",
    ].join("\n"),
  );
}

test.describe("WHITE Menu & Catalog End-to-End (Real Stack)", () => {
  const tag = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
  const email = `e2e-menu-${tag}@mysa.test`;
  const password = `MysaMenu!${tag}9Z`;
  const orgSlug = `e2e-menu-org-${tag}`;
  const brandSlug = `e2e-menu-brand-${tag}`;
  const branchCode = `e2e-menu-br-${tag}`;

  test.afterAll(() => {
    cleanupMenuE2E(email, orgSlug);
  });

  test("creates menu, category, modifier group, variant item, previews, publishes, and persists", async ({
    page,
  }) => {
    // 1. Register user via real API UI
    await page.goto("/register");
    await page.fill("#fullName", "Menu E2E Owner");
    await page.fill("#email", email);
    await page.fill("#password", password);
    await page.click('button[type="submit"]');
    await expect(page.getByRole("status")).toBeVisible();

    // Activate account via test-only DB helper (email provider unconfigured)
    activateTestUser(email);

    // 2. Authenticate through real login page
    await page.goto("/login");
    await page.fill("#email", email);
    await page.fill("#password", password);
    await page.click('button[type="submit"]');
    await expect(page).toHaveURL(/\/app$/);

    // Provision org, brand, and branch through the REAL authenticated onboarding APIs
    const apiBase = "http://localhost:8000/api/v1";
    const cookies = await page.context().cookies("http://localhost:8000");
    const csrf = cookies.find((c) => c.name === "mysa_csrf_token")?.value ?? "";
    const headers = { "X-CSRF-Token": csrf };
    const orgRes = await page.request.post(`${apiBase}/onboarding/organization`, {
      headers,
      data: {
        legal_name: "E2E Bistro Ltd",
        display_name: "E2E Bistro",
        slug: orgSlug,
        country_code: "IN",
        timezone: "Asia/Kolkata",
        default_language: "en-IN",
        default_currency: "INR",
      },
    });
    expect(orgRes.ok(), `org failed: ${orgRes.status()} ${await orgRes.text()}`).toBe(true);
    const brandRes = await page.request.put(`${apiBase}/onboarding/brand`, {
      headers,
      data: { name: "E2E Brand", slug: brandSlug },
    });
    expect(brandRes.ok(), `brand failed: ${brandRes.status()} ${await brandRes.text()}`).toBe(true);
    const branchRes = await page.request.post(`${apiBase}/onboarding/branch`, {
      headers,
      data: {
        name: "Main Dining",
        branch_code: branchCode,
        address_line_1: "1 Main St",
        city: "Bengaluru",
        state_region: "Karnataka",
        postal_code: "560001",
        country_code: "IN",
        timezone: "Asia/Kolkata",
        currency_code: "INR",
      },
    });
    expect(branchRes.ok(), `branch failed: ${branchRes.status()} ${await branchRes.text()}`).toBe(
      true,
    );

    // 3. Navigate into active Menu & Catalog module
    await page.getByRole("link", { name: /Menu & Catalog/i }).click();
    await expect(page).toHaveURL(/\/app\/menus$/);
    await expect(page.getByRole("heading", { name: "No menus yet" })).toBeVisible();

    // 4. Create a draft menu
    await page.getByRole("button", { name: "Create first menu" }).click();
    await page.fill("#newMenuName", "Autumn Tasting Menu");
    await page.getByRole("button", { name: "Create draft menu" }).click();
    await expect(page).toHaveURL(/\/app\/menus\/[0-9a-f-]+/);
    await expect(page.getByRole("heading", { name: "Autumn Tasting Menu" })).toBeVisible();

    // 5. Create category
    await page.fill("#newCategoryName", "Small Plates");
    await page.getByRole("button", { name: "Add category" }).click();
    await expect(page.getByText("Small Plates").first()).toBeVisible();

    // 6. Create reusable modifier group
    await page.getByRole("button", { name: /Modifier Groups/i }).click();
    await page.fill("#modGroupName", "Finish");
    await page.getByPlaceholder("Option name").fill("Truffle Oil");
    await page.getByPlaceholder("Price adj (e.g. 40.00)").fill("60.00");
    await page.getByRole("button", { name: "Create group" }).click();
    await expect(page.getByText('Modifier group "Finish" created.')).toBeVisible();

    // 7. Return to Draft Editor and add a variant-priced item with the modifier group
    await page.getByRole("button", { name: "Draft Editor" }).click();
    await page.getByRole("button", { name: "Add item" }).click();
    await page.fill("#itemNameInput", "Wild Mushroom Risotto");
    await page.fill("#itemShortDesc", "Arborio rice finished with aged parmesan");
    await page.getByRole("button", { name: "Multiple variants / sizes" }).click();
    await page.getByPlaceholder("Price (e.g. 420.00)").fill("540.00");
    await page.getByRole("button", { name: /Finish/i }).click();
    await page.getByRole("button", { name: "Save item to draft" }).click();
    await expect(
      page.getByRole("heading", { name: "Wild Mushroom Risotto" }),
    ).toBeVisible();

    // 8. Preview draft
    await page.getByRole("button", { name: "Draft Preview" }).click();
    await expect(
      page.getByText("Draft passes all pre-publish validation checks."),
    ).toBeVisible();
    await expect(page.getByText("INR 540.00")).toBeVisible();

    // 9. Publish immutable v1
    await page.getByRole("button", { name: /Publish & Versions/i }).click();
    await page.getByRole("button", { name: "Prepare publish" }).click();
    await page.fill("#publishNotes", "Initial E2E release");
    await page.getByRole("button", { name: /Confirm & publish v1/i }).click();
    await expect(page.getByText("Published immutable menu version v1.")).toBeVisible();
    await expect(page.getByText("Version v1 (Current)")).toBeVisible();

    // 10. Reload and confirm real DB persistence
    await page.reload();
    await expect(page.getByRole("heading", { name: "Autumn Tasting Menu" })).toBeVisible();
    await expect(page.getByText("Live v1")).toBeVisible();
    await expect(
      page.getByRole("heading", { name: "Wild Mushroom Risotto" }),
    ).toBeVisible();
  });
});
