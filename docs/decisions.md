# Implementation Decisions (ADRs)

## ADR-001: Modular Monolith Over Microservices
- **Status:** Accepted
- **Decision:** Keep a single FastAPI backend modular monolith and single Next.js frontend in a monorepo with explicit domain boundaries in `backend/app/domains/__init__.py`.

## ADR-002: PostgreSQL-Only Persistence (psycopg v3 + SQLAlchemy 2.x)
- **Status:** Accepted
- **Decision:** Reject `sqlite` schemes in configuration validation; use SQLAlchemy 2.x with `psycopg[binary]` (v3) and Alembic migrations reading validated `Settings`.

## ADR-003: Honest Readiness Semantics & Zero Fabricated Data
- **Status:** Accepted
- **Decision:** `/api/v1/health` reports liveness only; `/api/v1/ready` checks live PostgreSQL (`503` when down) and optional Redis. Frontend never substitutes fake data on failure.

## ADR-004: Empty Baseline Alembic Revision
- **Status:** Accepted
- **Decision:** Revision `0001_initial_foundation` contains no business tables; Step 2 introduces the tenancy and audit schema in `0002_tenancy_and_rls`.

## ADR-005: CSS Modules + Design Tokens on Next.js App Router
- **Status:** Accepted
- **Decision:** Use `next/font/google` (`Cormorant Garamond` + `Inter`), a single token sheet (`frontend/src/styles/tokens.css`), and scoped CSS Modules.

## ADR-006: TypeScript 5.9 with Next.js 16 & ESLint 9
- **Status:** Accepted
- **Decision:** Pin TypeScript to `^5.9.3` for `eslint-config-next@16.5.x` compatibility; upgrade `vitest` to `^4.1.12` in Step 2 to clear all dev-only audit advisories while retaining ESLint 9.

## ADR-007: Lazy ASGI Factory Entrypoint
- **Status:** Accepted
- **Decision:** Expose `create_app(settings=...)` and `get_asgi_app()` used via `uvicorn app.main:get_asgi_app --factory`.

## ADR-008: Composite FK Invariant for Cross-Organization Brand/Branch Integrity
- **Status:** Accepted
- **Context:** A branch carries both `organization_id` and `brand_id`. Separate single-column FKs would permit a branch in Organization A to reference a brand belonging to Organization B.
- **Decision:** Declare `UNIQUE (id, organization_id)` on `brands` and `FOREIGN KEY (brand_id, organization_id) REFERENCES brands(id, organization_id)` on `branches`.
- **Consequences:** Cross-organization linkage is physically impossible in PostgreSQL even under raw SQL writes.

## ADR-009: Fail-Closed PostgreSQL RLS with Separated Runtime Role
- **Status:** Accepted
- **Context:** Application-level `WHERE` clauses alone can regress and leak tenant data; table owners/superusers bypass standard RLS.
- **Decision:** Separate `mysa_owner` (migrations) from `mysa_app` (`NOSUPERUSER NOBYPASSRLS`, runtime). Enable **and force** RLS on all tenant-bearing tables using transaction-local `set_config(..., true)` GUCs and fail-closed helper functions returning `'none'`/`NULL` when unset or invalid.
- **Consequences:** Pooled connections cannot leak context across transactions, and unset context returns zero rows.

## ADR-010: Append-Only Transactional Audit Trail
- **Status:** Accepted
- **Decision:** Record `audit_events` inside the same database transaction as each organizational mutation. Grant `mysa_app` only `SELECT, INSERT` (explicitly revoking `UPDATE, DELETE, TRUNCATE`) and omit update/delete RLS policies.
- **Consequences:** Failed business mutations never emit orphaned audit records, and the runtime role cannot tamper with historical events.

## ADR-011: Fail-Closed Dev-Admin Gate Pending Real Auth (Step 3)
- **Status:** Accepted
- **Context:** Step 2 implements tenancy APIs before full user authentication/RBAC (Step 3), and must never expose public endpoints or fake JWTs.
- **Decision:** Default `ENABLE_DEV_ADMIN_API=false` (returning `403 endpoint_disabled_pending_auth`). Forbid enabling in `staging`/`production`. When opted into locally in `development`/`test`, require a >= 32-char `DEV_ADMIN_API_KEY` header verified with `hmac.compare_digest`.
- **Consequences:** Zero risk of accidental public write exposure while enabling verified local/test API operation.
