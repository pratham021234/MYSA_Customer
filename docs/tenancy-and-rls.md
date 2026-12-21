# Tenant Isolation & PostgreSQL Row-Level Security (RLS)

MYSA enforces multi-tenant isolation in **PostgreSQL itself**, not only in application `WHERE` clauses or frontend filters.

## Database Role Separation

| Role | Env Var | Privileges | Purpose |
| --- | --- | --- | --- |
| `mysa_owner` | `MIGRATION_DATABASE_URL` | Table owner, DDL | Runs Alembic schema migrations only. Never used by the running API. |
| `mysa_app` | `DATABASE_URL` | `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOREPLICATION NOBYPASSRLS`; no `CREATE` on `public` | Runtime FastAPI application role. Least-privilege DML only; `audit_events` is `SELECT, INSERT` only. |

In Docker Compose, `infrastructure/postgres/init/01-init-app-role.sh` creates `mysa_app` on first container initialization. When migration `0002_tenancy_and_rls` runs as `mysa_owner`, it grants exact least-privilege permissions to `APP_DB_ROLE` (default `mysa_app`).

## Fail-Closed Transaction-Local Context

Context is stored strictly in **transaction-local** PostgreSQL GUCs using `set_config(..., is_local=true)` via `apply_tenant_context()` in `backend/app/core/tenant.py`:

- `app.scope`: `platform` | `organization` | `branch` (unset/empty defaults to `'none'`)
- `app.organization_id`: UUID string (unset/invalid yields `NULL`)
- `app.branch_id`: UUID string (unset/invalid yields `NULL`)
- `app.brand_id`: optional UUID string

Helper functions installed by migration `0002`:
- `public.mysa_current_scope() RETURNS text`
- `public.mysa_current_org_id() RETURNS uuid` (returns `NULL` on empty or malformed UUID text instead of raising)
- `public.mysa_current_branch_id() RETURNS uuid` (returns `NULL` on empty or malformed UUID text instead of raising)

### Why Connection Pooling Cannot Leak Tenant Context
Because `is_local=true` binds settings strictly to the **current transaction**, PostgreSQL automatically reverts them when the transaction commits, rolls back, or disconnects. Reusing a pooled connection for a subsequent request without setting context yields `'none'` / `NULL` and **returns zero rows**.

## RLS Policy Matrix (`ENABLE` + `FORCE ROW LEVEL SECURITY`)

`FORCE ROW LEVEL SECURITY` ensures even table owners must set explicit context during queries unless running as a superuser.

| Table | `SELECT` | `INSERT` | `UPDATE` | `DELETE` |
| --- | --- | --- | --- | --- |
| `organizations` | `platform`, or `org`/`branch` matching `id` | `platform` only | `platform`, or `org` matching `id` | `platform` only |
| `brands` | `platform`, or `org`/`branch` matching `organization_id` | `platform`, or `org` matching `organization_id` | `platform`, or `org` matching `organization_id` | `platform`, or `org` matching `organization_id` |
| `branches` | `platform`, `org` matching `organization_id`, or `branch` matching both `organization_id` and `id` | `platform`, or `org` matching `organization_id` | `platform`, `org` matching `organization_id`, or `branch` matching both | `platform`, or `org` matching `organization_id` |
| `audit_events` | `platform`, `org` matching `organization_id`, or `branch` matching both | Same as `SELECT` | **Denied** (no policy, no grant) | **Denied** (no policy, no grant) |

Every `INSERT` and `UPDATE` policy includes a matching `WITH CHECK` clause preventing an actor from reassigning `organization_id` or `id` to escape its tenant scope.

## Privileged Operations Requiring `platform` Scope
- Provisioning a new organization (`POST /api/v1/organizations`).
- Listing all organizations across tenants (`GET /api/v1/organizations`).
- Platform-level maintenance/cleanup or cross-tenant support workflows (must be audited).

Notice that even when a platform caller invokes org-scoped endpoints (e.g., `GET /organizations/{org_id}/brands/{brand_id}`), `OrganizationService._resolve_org_scope()` narrows the DB transaction to `TenantContext.for_organization(org_id)` so RLS enforces isolation against mismatched IDs (e.g., returning `404` if `brand_id` belongs to another organization).

## What Still Must Never Be Trusted
- Never construct `TenantContext` from arbitrary browser-supplied `X-Organization-ID` or `X-Branch-ID` headers.
- In Step 3, `TenantContext` must be populated **only** after verifying real user identity, active membership, and role permissions against the database.
