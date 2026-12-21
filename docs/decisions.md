# Implementation Decisions (ADRs)

## ADR-001: Modular Monolith Over Microservices
- **Status:** Accepted
- **Context:** MYSA begins with WHITE (restaurant & dining operations) and will later add BLACK and GREY verticals sharing identity, tenancy, billing, and analytics foundations.
- **Decision:** Keep a single FastAPI backend modular monolith and single Next.js frontend in a monorepo, organized around explicit domain boundaries documented in `backend/app/domains/__init__.py`.
- **Consequences:** Faster development, transactional integrity inside PostgreSQL, simpler operations, and clear seams for future vertical additions without premature distributed-systems overhead.

## ADR-002: PostgreSQL-Only Persistence (psycopg v3 + SQLAlchemy 2.x)
- **Status:** Accepted
- **Context:** Production targets PostgreSQL, and SQLite hides constraint, UUID, timezone, and locking differences.
- **Decision:** Reject `sqlite` schemes in configuration validation; use SQLAlchemy 2.x with `psycopg[binary]` (v3) and Alembic migrations loading `DATABASE_URL` directly from validated `Settings`.
- **Consequences:** Local development and CI mirror production database semantics accurately. Live DB tests require a PostgreSQL connection.

## ADR-003: Honest Readiness Semantics & Zero Fabricated Data
- **Status:** Accepted
- **Context:** Early engineering foundations often mask failed dependencies with mock responses.
- **Decision:** `/api/v1/health` reports process liveness only. `/api/v1/ready` performs live `SELECT 1` against PostgreSQL (required; HTTP 503 when unavailable) and `PING` against Redis when configured (optional in Step 1; `degraded` if unavailable, `not_configured` if unset). Frontend never substitutes mock data on failure.
- **Consequences:** Operators and developers immediately see real service status.

## ADR-004: Empty Baseline Alembic Revision
- **Status:** Accepted
- **Context:** Step 1 asks for database infrastructure without inventing business schemas or fake records.
- **Decision:** Revision `0001_initial_foundation` contains no business tables; Step 2 will introduce identity, organizations, branches, and tenant isolation tables through reviewed migrations.
- **Consequences:** Clean migration history with zero premature schema lock-in.

## ADR-005: CSS Modules + Design Tokens on Next.js App Router
- **Status:** Accepted
- **Context:** MYSA requires a refined luxury hospitality visual system without unnecessary dependency weight or generic SaaS utility defaults.
- **Decision:** Use `next/font/google` (`Cormorant Garamond` + `Inter`), a single CSS custom-property token sheet (`frontend/src/styles/tokens.css`), and scoped CSS Modules.
- **Consequences:** Zero runtime CSS-in-JS overhead, strict adherence to a unified visual identity, and minimal bundle/dependency footprint.

## ADR-006: TypeScript 5.9 with Next.js 16 & ESLint 9
- **Status:** Accepted
- **Context:** At setup time, `typescript@7.1.2` was available on npm, while `eslint-config-next@16.5.x` specifies peer compatibility `typescript >=4.8.4 <6.1.0`.
- **Decision:** Pin TypeScript to `^5.9.3` with `strict: true`, `noUncheckedIndexedAccess: true`, `noImplicitOverride: true`, and `noFallthroughCasesInSwitch: true`.
- **Consequences:** Full ESLint and Next.js tooling compatibility with strict type safety.

## ADR-007: Lazy ASGI Factory Entrypoint
- **Status:** Accepted
- **Context:** Module-level `app = create_app()` eagerly validates environment variables at import time, coupling test discovery and tooling to ambient `.env` files.
- **Decision:** Expose `create_app(settings=...)` and `get_asgi_app()` used via `uvicorn app.main:get_asgi_app --factory`.
- **Consequences:** Isolated deterministic tests and explicit configuration injection.
