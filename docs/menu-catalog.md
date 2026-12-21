# WHITE — Menu & Catalog Management Foundation

Status: **Implemented and verified against live PostgreSQL 16 + Redis 7 (Step 5).**

This document describes the normalized restaurant catalog foundation for **MYSA WHITE**. It intentionally excludes customer-facing QR ordering, cart/checkout, order processing, kitchen routing (KDS), payments, GST calculation, inventory, reservations, and future BLACK/GREY verticals.

## 1. Data Model (`alembic/versions/0005_white_menu_catalog.py`)

All tables are organization-scoped, enforce composite same-organization foreign keys, and have `ENABLE` + `FORCE ROW LEVEL SECURITY`:

| Table | Purpose | `mysa_app` Grants |
| --- | --- | --- |
| `menus` | Organization-owned menu collections assignable to multiple branches. Tracks `status` (`draft`, `published`, `archived`), optimistic concurrency `version`, and `current_published_version_id`. | `SELECT, INSERT, UPDATE, DELETE` |
| `menu_branch_assignments` | Assigns menus to branches within the exact same organization via composite FKs (`(menu_id, organization_id)` and `(branch_id, organization_id)`). | `SELECT, INSERT, UPDATE, DELETE` |
| `menu_categories` | Menu categories with display ordering, visibility, archival state, and optional parent category nesting (cycle-checked in `MenuService`). | `SELECT, INSERT, UPDATE, DELETE` |
| `menu_items` | Dishes/beverages with unambiguous `NUMERIC(12, 2)` pricing, SKU (unique per org when non-null), structured `dietary_labels` & `allergen_codes`, explicit `allergen_status`, availability metadata, and optimistic concurrency `version`. | `SELECT, INSERT, UPDATE, DELETE` |
| `menu_item_variants` | Priced portion/size variants (`NUMERIC(12, 2)`). | `SELECT, INSERT, UPDATE, DELETE` |
| `modifier_groups` | Reusable org-level modifier groups (`single` or `multiple`, `is_required`, `min_selections`, `max_selections`). | `SELECT, INSERT, UPDATE, DELETE` |
| `modifier_options` | Selectable options with signed `NUMERIC(12, 2)` `price_adjustment`. | `SELECT, INSERT, UPDATE, DELETE` |
| `menu_item_modifier_groups` | Links reusable modifier groups to items within the same organization. | `SELECT, INSERT, UPDATE, DELETE` |
| `menu_item_branch_overrides` | Branch-specific availability, visibility, or `price_override` without duplicating menus. | `SELECT, INSERT, UPDATE, DELETE` |
| `menu_versions` | **Immutable append-only** JSONB snapshots created on publish. Future QR sessions and orders must reference `menu_version.id`. | **`SELECT, INSERT` ONLY** (`UPDATE`, `DELETE`, `TRUNCATE` revoked) |

## 2. Pricing, Dietary & Allergen Rules

- **Exact monetary arithmetic**: All prices and adjustments use PostgreSQL `NUMERIC(12, 2)` and Python `Decimal`. Floating-point types are never used. Snapshots serialize monetary amounts as exact 2-decimal strings (e.g., `"320.50"`).
- **Unambiguous base vs. variant pricing** (enforced by PostgreSQL CHECK `pricing_unambiguous` and Pydantic):
  - `has_variants = false` ⇒ `base_price IS NOT NULL AND base_price >= 0`
  - `has_variants = true` ⇒ `base_price IS NULL` (pricing comes from active variants)
- **Tax references**: Only an optional `tax_reference_code` metadata field is stored. Statutory GST rates and tax calculations are **not** hardcoded.
- **Allergen honesty**: `allergen_status` explicitly distinguishes:
  - `unknown` — unverified/missing information (**never** interpreted as allergen-free)
  - `declared` — requires one or more allowlisted `allergen_codes`
  - `none_declared` — verified none declared (must have empty `allergen_codes`)

## 3. Controlled Publishing & Immutable Versioning

1. Menus start in `draft`. Draft edits never alter any previously published `menu_versions` row.
2. `GET /preview` and `POST /publish` execute full pre-publish validation:
   - Menu must not be archived.
   - At least one active, visible category and at least one active, visible item inside an active, visible category.
   - Variant items must have at least one active variant; base-priced items must have `base_price >= 0`.
   - `allergen_status = 'declared'` requires non-empty `allergen_codes`.
   - `availability_status = 'scheduled'` requires `available_from` or `available_until`.
   - Active attached modifier groups must have at least 1 active option, and required groups must have at least `min_selections` active options.
3. `POST /publish` acquires `SELECT ... FOR UPDATE` on `menus`, checks `expected_version` (`409 version_conflict` on mismatch), inserts a new append-only `menu_versions` snapshot with incremented `version_number`, updates `menus.status = 'published'`, `current_published_version_id`, and `version`, records `menu.published` audit event, and commits atomically.
4. Any failed validation or DB error rolls back completely; partial publishes cannot occur.

## 4. Permissions Matrix (Seeded in `0005_white_menu_catalog`)

| Role | Granted Menu Permissions |
| --- | --- |
| `platform_admin`, `org_owner`, `org_admin` | All 10 (`menu.read`, `menu.create`, `menu.update`, `menu.archive`, `menu.publish`, `menu.assign_branch`, `menu.category.manage`, `menu.item.manage`, `menu.modifier.manage`, `menu.pricing.manage`) |
| `brand_manager` | 8 permissions (`menu.read`, `menu.create`, `menu.update`, `menu.archive`, `menu.assign_branch`, `menu.category.manage`, `menu.item.manage`, `menu.modifier.manage`) — **no** `menu.publish` or `menu.pricing.manage` |
| `branch_manager` | `menu.read` only |
| `staff` | `menu.read` only |

## 5. Multi-Branch & Storage Behavior

- A menu belongs to an organization and is linked to same-org branches via `menu_branch_assignments`.
- Branch-specific availability, visibility, or price overrides are stored in `menu_item_branch_overrides` without duplicating menus or altering draft/published organization-level pricing.
- Item image uploads reuse `StorageProvider` (`POST .../items/{item_id}/image`). When `STORAGE_PROVIDER=none`, the endpoint honestly returns `503 Service Unavailable`.

## 6. Known Limitations

- `STORAGE_PROVIDER=none` by default (object storage is not configured).
- `EMAIL_PROVIDER=none` by default.
- Scheduled availability windows store metadata (`available_from`, `available_until`, venue timezone) but do not run a background scheduling worker yet.
- Future ordering, QR menu rendering, branch-specific published snapshot composition, and KDS routing are intentionally deferred to subsequent steps.
