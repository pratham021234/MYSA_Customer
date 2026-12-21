# MYSA — Hospitality Operating System

**Step 1: Production-Grade Engineering Foundation**

Initial product vertical: **WHITE** — Restaurant and Dining Operations.  
Future verticals (not yet implemented): **BLACK** (Nightlife and Lounges), **GREY** (Events and Experiences).

This repository contains the verified engineering foundation only. No fabricated business records, mock dashboards, or simulated workflows exist.

---

## Repository Structure

```text
MYSA_Customer/
├── frontend/               # Next.js (App Router) + React + strict TypeScript + MYSA design tokens
├── backend/                # FastAPI + Pydantic + SQLAlchemy 2.x + Alembic + Pytest
├── infrastructure/         # Docker Compose for local PostgreSQL 16 and Redis 7
├── docs/
│   ├── architecture.md     # Architectural boundaries, multi-vertical design, current gaps
│   ├── environment.md      # Complete environment variable reference
│   └── decisions.md        # Recorded architectural decisions (ADRs)
├── .env.example            # Root environment template (safe placeholders only)
└── .gitignore
```

---

## What Is Implemented vs. Not Implemented

### Implemented in Step 1
- Monorepo layout separating `frontend/`, `backend/`, `infrastructure/`, and `docs/`.
- FastAPI application factory with `/api/v1/health` (liveness) and `/api/v1/ready` (live PostgreSQL + optional Redis readiness).
- Strict `pydantic-settings` environment validation (rejects SQLite, rejects weak/placeholder secrets and wildcard CORS/hosts in staging/production).
- SQLAlchemy 2.x PostgreSQL engine, transaction-safe session dependency, constraint naming conventions, UUID/UTC timestamp mixins, and Alembic migration setup with baseline revision `0001_initial_foundation`.
- Optional Redis connectivity check (`ok`, `unavailable`, or `not_configured`).
- Centralized structured logging (`text` or `json`) with `X-Request-ID` correlation, consistent JSON error envelopes, and baseline HTTP security headers.
- Explicit architectural domain boundary registry in `backend/app/domains/__init__.py`.
- Next.js App Router frontend with strict TypeScript, MYSA design tokens (`frontend/src/styles/tokens.css`), typed API client with zero fake fallbacks, and live backend status entry page.
- Docker Compose definition for PostgreSQL 16 and Redis 7 with health checks and named persistent volumes.
- Automated backend tests (Pytest), frontend tests (Vitest + Testing Library), ESLint, TypeScript type checking, and Ruff linting config.

### Not Yet Implemented
- Authentication, password hashing, JWT/session issuance, and MFA.
- Authorization / RBAC and database-enforced organization/branch tenant isolation.
- Audit log persistence.
- Any WHITE domain tables or endpoints (organizations, branches, menus, orders, tables, staff, kitchen, billing, inventory, analytics, notifications).
- BLACK and GREY vertical modules.

---

## Local Setup & Run Instructions

### Prerequisites
- Python 3.11+ (`py -3.11`)
- Node.js 20+ (verified on Node v24.12.0) and `npm.cmd` (or `pnpm.cmd`)
- Docker Desktop (recommended for PostgreSQL + Redis via Compose), **or** a local PostgreSQL 16+ instance

> **Windows PowerShell Note:** If PowerShell execution policy blocks `npm.ps1` / `pnpm.ps1`, invoke `npm.cmd` and `npx.cmd` instead.

### 1. Configure Environment Files

Copy the templates and replace placeholders with real local values (never commit real `.env` files):

```powershell
Copy-Item .env.example infrastructure\.env
Copy-Item backend\.env.example backend\.env
Copy-Item frontend\.env.example frontend\.env.local
```

Generate a random `SECRET_KEY`:

```powershell
py -3.11 -c "import secrets; print(secrets.token_urlsafe(48))"
```

> **Port 5432 conflict:** If a local Windows PostgreSQL service is already listening on port `5432`, either stop it or set `POSTGRES_PORT=5433` in `infrastructure\.env` and use port `5433` in `backend\.env` `DATABASE_URL`.

### 2. Start Local Infrastructure (Docker Compose)

```powershell
docker compose --env-file infrastructure\.env -f infrastructure\docker-compose.yml up -d
docker compose --env-file infrastructure\.env -f infrastructure\docker-compose.yml ps
```

Both `mysa-postgres` and `mysa-redis` include health checks and named persistent volumes (`mysa_postgres_data`, `mysa_redis_data`).

### 3. Install Backend Dependencies & Run Migrations

```powershell
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements-dev.txt
.\.venv\Scripts\alembic.exe upgrade head
```

### 4. Start the Backend API

```powershell
cd backend
.\.venv\Scripts\uvicorn.exe app.main:get_asgi_app --factory --reload --host 127.0.0.1 --port 8000
```

Verify:
- `GET http://127.0.0.1:8000/api/v1/health` → `200 OK`
- `GET http://127.0.0.1:8000/api/v1/ready` → `200 OK` (when PostgreSQL is reachable) or `503 Service Unavailable` (when PostgreSQL is unreachable)
- OpenAPI docs (non-production only): `http://127.0.0.1:8000/docs`

### 5. Install & Start the Frontend

```powershell
cd frontend
npm.cmd install
npm.cmd run dev
```

Open `http://localhost:3000`. The entry page queries the live backend API and displays actual API, PostgreSQL, and Redis states.

---

## Testing & Verification Commands

### Backend

```powershell
cd backend
.\.venv\Scripts\pytest.exe -m "not integration"
.\.venv\Scripts\ruff.exe check app tests alembic
```

To run the live PostgreSQL integration test:

```powershell
$env:TEST_DATABASE_URL = "postgresql+psycopg://mysa:<password>@localhost:5432/mysa"
.\.venv\Scripts\pytest.exe -m integration
```

### Frontend

```powershell
cd frontend
npm.cmd run typecheck
npm.cmd run lint
npm.cmd test
npm.cmd run build
```

---

## Further Documentation
- [Architecture & Domain Boundaries](docs/architecture.md)
- [Environment Variable Reference](docs/environment.md)
- [Implementation Decisions (ADRs)](docs/decisions.md)
