# MYSA — Hospitality Operating System

**Step 9: WHITE Billing, Payments, Split Bills, Tax Engine, Tips & Receipts**

Initial product vertical: **WHITE** — Restaurant and Dining Operations.  
Future verticals (not yet implemented): **BLACK** (Nightlife and Lounges), **GREY** (Events and Experiences).

Additional docs: [Menu & Catalog Foundation](docs/menu-catalog.md) · [QR & Customer Digital Menu](docs/qr-and-customer-menu.md) · [Orders & Lifecycle](docs/orders-and-lifecycle.md) · [Staff & Kitchen KDS](docs/staff-kitchen-kds.md) · [Billing & Payments](docs/billing-and-payments.md) · [Financial Ledger](docs/financial-ledger.md) · [Tax Configuration](docs/tax-configuration.md).

---

## Repository Structure

```text
MYSA_Customer/
├── frontend/               # Next.js (App Router) + React + strict TypeScript + MYSA design tokens
├── backend/                # FastAPI + Pydantic + SQLAlchemy 2.x + Alembic + PostgreSQL RLS
├── infrastructure/         # Docker Compose (Postgres 16 on :5433 + init script, Redis 7 on :6379)
├── docs/
│   ├── architecture.md     # Architectural boundaries & multi-vertical design
│   ├── database.md         # Organization/Brand/Branch/Audit schema & constraints
│   ├── tenancy-and-rls.md  # Database roles, FORCE RLS policies & pool safety
│   ├── identity-architecture.md # Planned Step 3 multi-org/multi-role identity model
│   ├── api.md              # /api/v1 endpoint reference & auth boundary notice
│   ├── environment.md      # Environment variable reference
│   └── decisions.md        # Recorded architectural decisions (ADRs)
├── .env.example
├── .gitattributes
└── .gitignore
```

---

## What Is Implemented vs. Not Implemented

### Implemented (Steps 1 & 2)
- FastAPI versioned API foundation (`/api/v1/health`, `/api/v1/ready`).
- Organizational hierarchy models & migration (`0002_tenancy_and_rls`): `Organization`, `Brand`, `Branch`, and append-only `AuditEvent`.
- Database-level composite FK preventing a `Branch` from referencing a `Brand` from another `Organization`.
- Non-owner runtime PostgreSQL role (`mysa_app`) separated from migration owner (`mysa_owner`).
- `ENABLE` + `FORCE ROW LEVEL SECURITY` with fail-closed, transaction-local GUCs (`set_config(..., is_local=true)`).
- Reusable `TenantContext` infrastructure (`backend/app/core/tenant.py`).
- Transactional `AuditService` recording every create/update/status change.
- 12 `/api/v1/organizations` endpoints (strictly **disabled by default** returning `403` until Step 3 auth; optional `development`/`test`-only `DEV_ADMIN_API_KEY` boundary).
- Next.js App Router frontend with MYSA design tokens, live backend status panel, and Step 2 typed organizational contracts (`frontend/src/types/organization.ts`).
- Vitest upgraded to `4.1.12+` (**0 vulnerabilities** across all prod & dev npm packages); ESLint 9 retained.
- Docker Compose configured on host port `5433` for PostgreSQL (avoiding host port `5432` conflicts).

### Not Yet Implemented
- Authentication, password hashing, sessions/JWT, MFA, and RBAC membership lookup (see [Identity Architecture](docs/identity-architecture.md)).
- Rate limiting and brute-force protection.
- WHITE operational modules (operational areas, tables, menus, orders, kitchen, billing, inventory).
- Frontend onboarding/management dashboards (deferred until auth is live).
- BLACK and GREY verticals.

---

## Local Setup & Run Instructions

### 1. Configure Environment Files

```powershell
Copy-Item .env.example infrastructure\.env
Copy-Item backend\.env.example backend\.env
Copy-Item frontend\.env.example frontend\.env.local
```

Generate strong random passwords/keys (never commit real `.env` files):

```powershell
py -3.11 -c "import secrets; print(secrets.token_urlsafe(48))"
```

### 2. Start Local Infrastructure (Docker Compose)

Ensure Docker Desktop is running, then:

```powershell
docker compose --env-file infrastructure\.env -f infrastructure\docker-compose.yml up -d
docker compose --env-file infrastructure\.env -f infrastructure\docker-compose.yml ps
```

PostgreSQL binds to `127.0.0.1:5433` (avoiding collision with any host PostgreSQL on `5432`) and Redis binds to `127.0.0.1:6379`. On first initialization, `infrastructure/postgres/init/01-init-app-role.sh` creates the non-owner `mysa_app` role.

### 3. Run Alembic Migrations (as `mysa_owner`)

```powershell
cd backend
.\.venv\Scripts\alembic.exe upgrade head
```

### 4. Start Backend & Frontend

Backend (`mysa_app` runtime role via `DATABASE_URL`):
```powershell
cd backend
.\.venv\Scripts\uvicorn.exe app.main:get_asgi_app --factory --reload --host 127.0.0.1 --port 8000
```

Frontend:
```powershell
cd frontend
npm.cmd run dev
```

Open `http://localhost:3000`.

---

## Testing & Verification Commands

### Backend Unit & API Tests + Lint
```powershell
cd backend
.\.venv\Scripts\pytest.exe -m "not integration" -v
.\.venv\Scripts\ruff.exe check app tests alembic
```

### Live PostgreSQL & RLS Security Integration Tests
```powershell
cd backend
$env:TEST_DATABASE_URL = "postgresql+psycopg://mysa_app:<app-password>@localhost:5433/mysa"
$env:TEST_MIGRATION_DATABASE_URL = "postgresql+psycopg://mysa_owner:<owner-password>@localhost:5433/mysa"
.\.venv\Scripts\pytest.exe -m integration -v
```

### Frontend
```powershell
cd frontend
npm.cmd run typecheck
npm.cmd run lint
npm.cmd test
npm.cmd run build
npm.cmd audit
```

---

## Documentation Index
- [Architecture Overview](docs/architecture.md)
- [Database Schema & Migrations](docs/database.md)
- [Tenant Isolation & PostgreSQL RLS](docs/tenancy-and-rls.md)
- [Future Identity Architecture](docs/identity-architecture.md)
- [API Reference](docs/api.md)
- [Environment Variables](docs/environment.md)
- [Implementation Decisions (ADRs)](docs/decisions.md)
