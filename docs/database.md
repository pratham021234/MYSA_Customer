# MYSA Database Schema (Step 2)

PostgreSQL 16+ only. SQLite is rejected by configuration validation.

## Organizational Hierarchy

```text
MYSA Platform
  └── organizations (Organization)
        └── brands (Brand)
              └── branches (Branch)
                    └── [Future: Operational Areas -> Tables / Stations]
```

Supporting an independent restaurant (1 org → 1 brand → 1 branch), restaurant groups/chains (1 org → N brands → N branches), and franchises without forcing multi-brand or multi-branch complexity.

## Tables

### `organizations`
Top-level tenant entity.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | `UUID` PK | Generated UUIDv4 |
| `legal_name` | `VARCHAR(200)` NOT NULL | Non-blank check |
| `display_name` | `VARCHAR(160)` NOT NULL | Non-blank check |
| `slug` | `VARCHAR(80)` NOT NULL UNIQUE | Lowercase kebab-case check (`^[a-z0-9]+(?:-[a-z0-9]+)*$`) |
| `status` | `VARCHAR(24)` NOT NULL | `active` \| `suspended` \| `archived` (default `active`) |
| `country_code` | `VARCHAR(2)` NOT NULL | Uppercase ISO 3166-1 alpha-2 |
| `timezone` | `VARCHAR(64)` NOT NULL | IANA timezone (validated by Pydantic via `zoneinfo`) |
| `contact_email` | `VARCHAR(254)` NULL | Optional organization contact |
| `contact_phone` | `VARCHAR(32)` NULL | Optional organization contact |
| `archived_at` | `TIMESTAMPTZ` NULL | CHECK `(status = 'archived') = (archived_at IS NOT NULL)` |
| `created_at` / `updated_at` | `TIMESTAMPTZ` NOT NULL | UTC server defaults |

Index: `ix_organizations_status`.

### `brands`
Hospitality brand belonging to exactly one organization.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | `UUID` PK | Generated UUIDv4 |
| `organization_id` | `UUID` NOT NULL FK | `organizations.id` (`ON DELETE RESTRICT`) |
| `name` | `VARCHAR(160)` NOT NULL | Non-blank check |
| `slug` | `VARCHAR(80)` NOT NULL | Organization-scoped kebab-case slug |
| `description` | `TEXT` NULL | Optional |
| `status` | `VARCHAR(24)` NOT NULL | `active` \| `inactive` \| `archived` (default `active`) |
| `branding_settings` | `JSONB` NOT NULL | Structured theme/config reference (default `{}`) |
| `archived_at` | `TIMESTAMPTZ` NULL | Consistent with `status = 'archived'` |
| `created_at` / `updated_at` | `TIMESTAMPTZ` NOT NULL | UTC server defaults |

Constraints & Indexes:
- `uq_brands_org_slug`: `UNIQUE (organization_id, slug)`
- **`uq_brands_id_org`: `UNIQUE (id, organization_id)`** — anchor for cross-organization FK integrity on `branches`
- `ix_brands_org_status`: `(organization_id, status)`

### `branches`
Operational restaurant location belonging to a brand within the same organization.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | `UUID` PK | Generated UUIDv4 |
| `organization_id` | `UUID` NOT NULL FK | `organizations.id` (`ON DELETE RESTRICT`) |
| `brand_id` | `UUID` NOT NULL | Part of composite FK `(brand_id, organization_id)` |
| `name` | `VARCHAR(160)` NOT NULL | Non-blank check |
| `branch_code` | `VARCHAR(64)` NOT NULL | Organization-scoped kebab-case identifier |
| `address_line_1` / `address_line_2` | `VARCHAR(255)` | Line 1 NOT NULL; Line 2 nullable |
| `city` / `state_region` | `VARCHAR(120)` NOT NULL | Location |
| `postal_code` | `VARCHAR(24)` NOT NULL | Postal code |
| `country_code` | `VARCHAR(2)` NOT NULL | ISO 3166-1 alpha-2 |
| `timezone` | `VARCHAR(64)` NOT NULL | IANA timezone |
| `currency_code` | `VARCHAR(3)` NOT NULL | ISO 4217 uppercase |
| `tax_registration_number` | `VARCHAR(64)` NULL | e.g., GSTIN / VAT / EIN |
| `business_registration_number` | `VARCHAR(64)` NULL | Optional registration ID |
| `contact_email` / `contact_phone` | `VARCHAR` NULL | Branch contact |
| `status` | `VARCHAR(24)` NOT NULL | `onboarding` \| `active` \| `temporarily_closed` \| `closed` \| `archived` |
| `archived_at` | `TIMESTAMPTZ` NULL | Consistent with `status = 'archived'` |
| `created_at` / `updated_at` | `TIMESTAMPTZ` NOT NULL | UTC server defaults |

Constraints & Indexes:
- **`fk_branches_brand_org_brands_id_org`**: `FOREIGN KEY (brand_id, organization_id) REFERENCES brands (id, organization_id) ON DELETE RESTRICT` — **guarantees at the database engine level that a branch can never reference a brand from another organization.**
- `uq_branches_org_code`: `UNIQUE (organization_id, branch_code)`
- `ix_branches_org_brand`: `(organization_id, brand_id)`
- `ix_branches_org_status`: `(organization_id, status)`

### `audit_events`
Append-only transactional audit trail written in the same database transaction as each organizational mutation.

| Column | Type | Notes |
| --- | --- | --- |
| `id` | `UUID` PK | Generated UUIDv4 |
| `organization_id` | `UUID` NULL FK | `organizations.id` (`ON DELETE RESTRICT`) |
| `branch_id` | `UUID` NULL | Logical scope for branch events |
| `actor_type` | `VARCHAR(32)` NOT NULL | `platform_system`, `dev_admin`, `user`, `service` |
| `actor_id` | `VARCHAR(128)` NULL | Opaque actor ID (no fake users) |
| `action` | `VARCHAR(80)` NOT NULL | e.g., `organization.created`, `branch.status_changed` |
| `entity_type` | `VARCHAR(64)` NOT NULL | `organization`, `brand`, `branch` |
| `entity_id` | `UUID` NOT NULL | Target record ID |
| `request_id` | `VARCHAR(128)` NULL | Correlates with `X-Request-ID` |
| `metadata` | `JSONB` NOT NULL | Changed field names / safe summaries (no secrets or PII) |
| `created_at` | `TIMESTAMPTZ` NOT NULL | UTC server default |

Append-only enforcement: `mysa_app` holds only `SELECT` and `INSERT` privileges (`UPDATE`, `DELETE`, `TRUNCATE` are explicitly revoked).

## Migrations

- `0001_initial_foundation`: empty baseline establishing `alembic_version`.
- `0002_tenancy_and_rls`: creates `organizations`, `brands`, `branches`, `audit_events`, RLS helper functions, `ENABLE` + `FORCE ROW LEVEL SECURITY`, policies, and least-privilege grants for `APP_DB_ROLE`.

Run migrations using the privileged owner role (`MIGRATION_DATABASE_URL`):

```powershell
cd backend
.\.venv\Scripts\alembic.exe upgrade head
```

Rollback the Step 2 migration:

```powershell
cd backend
.\.venv\Scripts\alembic.exe downgrade 0001_initial_foundation
```
