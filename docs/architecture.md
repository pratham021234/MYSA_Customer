# MYSA Architecture Overview

## Architectural Style

MYSA is structured as a **modular monolith** with explicit domain boundaries, versioned HTTP APIs, and strict separation between:

- `frontend/`: Next.js App Router web application (strict TypeScript, centralized CSS design tokens, feature modules, typed API client).
- `backend/`: FastAPI HTTP layer, business services, repository layer, SQLAlchemy 2.x PostgreSQL persistence, Alembic migrations, and optional Redis infrastructure.
- `infrastructure/`: Reproducible local backing services via Docker Compose.

No microservices are introduced prematurely. Clear internal boundaries keep future vertical expansion (BLACK and GREY) and selective service extraction straightforward if operational scale later requires it.

## Backend Layering

```text
HTTP Request
   │
   ▼
Middleware (TrustedHost, CORS, X-Request-ID, Security Headers)
   │
   ▼
API Layer (backend/app/api/v1/endpoints/*) + Dependency Injection (api/deps.py)
   │
   ▼
Service Layer (backend/app/services/*) — Business rules & orchestration
   │
   ▼
Repository Layer (backend/app/repositories/*) — Session-bound data access
   │
   ▼
ORM Models (backend/app/models/*) + SQLAlchemy 2.x Engine (db/session.py)
   │
   ▼
PostgreSQL (primary datastore)   |   Redis (optional cache/queues/realtime)
```

Cross-cutting core modules in `backend/app/core/`:
- `config.py`: Strict `pydantic-settings` validation, SQLite rejection, production safety guards, URL credential redaction.
- `logging.py`: Configurable `text` or `json` structured logging with `ContextVar` request ID propagation.
- `exceptions.py`: `AppError` hierarchy and centralized JSON error handlers (`ErrorResponse` envelope).
- `security.py`: Transport/response header constants only (auth/RBAC not yet implemented).

## Planned Domain Boundaries & Multi-Vertical Strategy

Domain boundaries are registered centrally in `backend/app/domains/__init__.py` without creating empty placeholder packages.

| Key | Domain | Scope | Vertical | Implemented |
| --- | --- | --- | --- | --- |
| `identity` | Identity & Access Management | platform | shared | No |
| `organizations` | Organizations & Tenancy | organization | shared | No |
| `brands_branches` | Brands & Branches | branch | shared | No |
| `venues` | Venues & Operational Areas | venue | shared | No |
| `customers` | Customers & Guest Sessions | branch | shared | No |
| `menus` | Menu Management | branch | WHITE | No |
| `orders` | Orders | branch | WHITE | No |
| `tables` | Tables & Sessions | venue | WHITE | No |
| `staff` | Staff Operations | branch | shared | No |
| `kitchen` | Kitchen Operations | branch | WHITE | No |
| `billing` | Billing & Payments | branch | shared | No |
| `inventory` | Inventory | branch | shared | No |
| `analytics` | Analytics | organization | shared | No |
| `notifications` | Notifications | platform | shared | No |
| `platform_admin` | Platform Administration | platform | shared | No |

### Multi-Vertical Isolation
- **Shared platform domains** (`identity`, `organizations`, `brands_branches`, `venues`, `customers`, `staff`, `billing`, `inventory`, `analytics`, `notifications`, `platform_admin`) must remain free of restaurant-specific assumptions so BLACK (nightlife/lounges) and GREY (events/experiences) can reuse them later.
- **WHITE-specific domains** (`menus`, `orders`, `tables`, `kitchen`) implement restaurant and dining operations without coupling into core tenancy or identity primitives.

## Database Strategy

- **PostgreSQL only.** SQLite URLs are explicitly rejected during configuration validation.
- Deterministic SQLAlchemy constraint naming conventions live in `backend/app/db/base.py` so Alembic autogenerate diffs stay predictable.
- `UUIDPrimaryKeyMixin` and `TimestampMixin` provide native PostgreSQL UUID keys and timezone-aware UTC timestamps for future tables.
- Alembic reads `DATABASE_URL` directly from validated `Settings` (avoiding `configparser` `%`-interpolation bugs with URL-encoded passwords).
- Baseline revision `0001_initial_foundation` intentionally creates no business tables until Step 2 schema design is approved.

## Frontend Architecture

```text
frontend/src/
├── app/                   # App Router routes, root layout (fonts), globals, error boundary
├── styles/tokens.css      # Single source of truth for MYSA design tokens
├── config/env.ts          # Validated public runtime configuration
├── types/system.ts        # API contract types matching backend Pydantic schemas
├── lib/api/               # Typed fetch client (timeout, structured errors, no fake fallbacks)
├── components/
│   ├── ui/                # Reusable primitives (Card, StatusBadge)
│   └── layout/            # Shared chrome (BrandHeader)
└── features/
    └── system-status/     # Live backend & infrastructure verification panel + tests
```

## Security Baseline & Known Remaining Gaps

### Currently Implemented
- No hardcoded secrets or committed `.env` files.
- Staging/production startup guards reject short/placeholder `SECRET_KEY`, wildcard CORS origins, wildcard `TRUSTED_HOSTS`, and `DB_ECHO=true`.
- OpenAPI docs (`/docs`, `/redoc`, `/openapi.json`) disabled when `APP_ENV=production`.
- Response security headers: `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`.
- Request correlation ID (`X-Request-ID`) and safe URL credential masking before logging.
- Error handlers omit tracebacks and internal database credentials from API responses.

### Not Yet Implemented (Required Before Real Data / Users)
- User authentication (password hashing with Argon2/bcrypt, session/JWT verification, refresh/revocation).
- Role-based and scope-based authorization checks on endpoints.
- Organization-level and branch-level tenant isolation (application-layer scoping and/or PostgreSQL Row-Level Security).
- Rate limiting and brute-force protection.
- Persistent audit trail for sensitive mutations.
- TLS termination / HSTS configuration at reverse proxy or edge.
- Secret manager integration for production deployments.
