# MYSA Architecture Overview

## Architectural Style

MYSA is a **modular monolith** with explicit domain boundaries, versioned HTTP APIs, PostgreSQL Row-Level Security (RLS) multi-tenancy, and strict separation between:

- `frontend/`: Next.js App Router web application (strict TypeScript, unified design tokens, typed API contracts).
- `backend/`: FastAPI HTTP layer, tenant context infrastructure, audit service, business services, repositories, SQLAlchemy 2.x PostgreSQL persistence, Alembic migrations, and optional Redis.
- `infrastructure/`: Reproducible local backing services via Docker Compose (PostgreSQL 16 on host port `5433`, Redis 7 on `6379`).

## Organizational Hierarchy (Implemented in Step 2)

```text
MYSA Platform
  └── Organization
        └── Brand
              └── Branch
                    └── [Future: Operational Areas -> Tables / Stations]
```

Supporting independent restaurants, restaurant groups, chains, and franchises. See [Database Schema](database.md) and [Tenant Isolation & RLS](tenancy-and-rls.md).

## Backend Layering

```text
HTTP Request
   │
   ▼
Middleware (TrustedHost, CORS, X-Request-ID, Security Headers)
   │
   ▼
API Layer (api/v1/endpoints/*) + Dependency Injection (api/deps.py)
   │  └─ Step 2: Organization endpoints gated by fail-closed dev-admin boundary
   ▼
Service Layer (services/*) — Binds TenantContext + records transactional AuditEvents
   │
   ▼
Repository Layer (repositories/*) — Session-bound queries (defense in depth)
   │
   ▼
ORM Models (models/*) + SQLAlchemy 2.x Engine (non-owner mysa_app role)
   │
   ▼
PostgreSQL (ENABLE + FORCE ROW LEVEL SECURITY)   |   Redis (optional)
```

## Domain Boundaries & Multi-Vertical Strategy

Domain boundaries live in `backend/app/domains/__init__.py`:

| Key | Domain | Scope | Vertical | Implemented |
| --- | --- | --- | --- | --- |
| `identity` | Identity & Access Management | platform | shared | **Yes (Step 3)** |
| `organizations` | Organizations & Tenancy | organization | shared | **Yes (Step 2)** |
| `brands_branches` | Brands & Branches | branch | shared | **Yes (Step 2)** |
| `venues` | Venues & Operational Areas | venue | shared | **Yes (Step 4)** |
| `customers` | Customers & Guest Sessions | branch | shared | No |
| `menus` | Menu Management | branch | WHITE | **Yes (Step 5)** |
| `orders` | Orders | branch | WHITE | No |
| `tables` | Tables & Sessions | venue | WHITE | **Yes (Step 6)** |
| `staff` | Staff Operations | branch | shared | No |
| `kitchen` | Kitchen Operations | branch | WHITE | **Yes (Step 8)** |
| `billing` | Billing & Payments | branch | shared | No |
| `inventory` | Inventory | branch | shared | No |
| `analytics` | Analytics | organization | shared | No |
| `notifications` | Notifications | platform | shared | No |
| `platform_admin` | Platform Administration | platform | shared | No |

Shared domains stay decoupled from WHITE dining operations so BLACK (nightlife/lounges) and GREY (events/experiences) can reuse them later.

## Security Baseline & Remaining Gaps

### Implemented (Steps 1 & 2)
- Strict environment validation (rejects SQLite, weak/placeholder secrets, wildcard CORS/hosts, and `ENABLE_DEV_ADMIN_API=true` in staging/production).
- Non-owner PostgreSQL runtime role (`mysa_app`) separated from migration owner (`mysa_owner`).
- `ENABLE` + `FORCE ROW LEVEL SECURITY` with fail-closed, transaction-local tenant GUCs (`is_local=true`).
- DB-level composite FK preventing a Branch from referencing another Organization's Brand.
- Append-only transactional `audit_events` table (`SELECT, INSERT` only for `mysa_app`).
- Organization API endpoints disabled by default (`403 endpoint_disabled_pending_auth`); dev-only key boundary requires opt-in in `development`/`test` only.
- Consistent `ErrorResponse` JSON envelopes, `X-Request-ID` correlation, redacted credential logging, and response security headers.

### Not Yet Implemented (Required Before Production / Real Users)
- User authentication (Argon2id password hashing, sessions/JWT, MFA, revocation).
- Multi-organization / multi-role RBAC membership resolution (see [Identity Architecture](identity-architecture.md)).
- Rate limiting and brute-force protection.
- Reverse-proxy TLS termination / HSTS.
- Production secret manager integration.
