# Environment Variables Reference

Copy the `.env.example` templates into local `.env` files (ignored by Git). Never commit real credentials or secrets.

## Backend (`backend/.env`)

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `APP_NAME` | No | `MYSA API` | Service display name reported by health/readiness endpoints. |
| `APP_VERSION` | No | `0.1.0` | Application version reported by health/readiness endpoints. |
| `APP_ENV` | No | `development` | One of `development`, `staging`, `production`, `test`. Enables strict guards in `staging`/`production`. |
| `API_V1_PREFIX` | No | `/api/v1` | Prefix for version 1 API routes. |
| `LOG_LEVEL` | No | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`. |
| `LOG_FORMAT` | No | `text` | `text` (local readability) or `json` (recommended for production). |
| `SECRET_KEY` | **Yes** | — | Minimum 16 chars in dev/test; minimum 32 chars and no placeholder markers in `staging`/`production`. |
| `DATABASE_URL` | **Yes** | — | PostgreSQL SQLAlchemy URL (`postgresql://`, `postgresql+psycopg://`, or `postgresql+psycopg2://`). SQLite is rejected. |
| `DB_ECHO` | No | `false` | SQLAlchemy SQL logging. Forced `false` in `staging`/`production`. |
| `DB_POOL_SIZE` | No | `5` | SQLAlchemy connection pool size (1–100). |
| `DB_MAX_OVERFLOW` | No | `10` | Max overflow connections beyond `DB_POOL_SIZE` (0–100). |
| `DB_POOL_TIMEOUT_SECONDS` | No | `30` | Seconds to wait for a pooled connection. |
| `DB_POOL_RECYCLE_SECONDS` | No | `1800` | Seconds before recycling idle pooled connections. |
| `REDIS_URL` | No | unset | Optional `redis://` or `rediss://` URL. When set, `/api/v1/ready` checks connectivity with `PING`. |
| `REDIS_CONNECT_TIMEOUT_SECONDS` | No | `2.0` | Redis socket connect and read timeout. |
| `CORS_ALLOWED_ORIGINS` | No* | `["http://localhost:3000"]` | Comma-separated origins or JSON array. Required and cannot contain `*` in `staging`/`production`. |
| `TRUSTED_HOSTS` | No* | `[]` | Comma-separated allowed Host headers or JSON array. Required and cannot contain `*` in `staging`/`production`. |

## Infrastructure (`infrastructure/.env`)

Used by `infrastructure/docker-compose.yml`:

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `POSTGRES_DB` | No | `mysa` | PostgreSQL database name created on first initialization. |
| `POSTGRES_USER` | No | `mysa` | PostgreSQL superuser role name created on first initialization. |
| `POSTGRES_PASSWORD` | **Yes** | — | Required by Docker Compose (`:?` guard prevents starting without a password). |
| `POSTGRES_PORT` | No | `5432` | Host port mapped to container port `5432` (bound to `127.0.0.1` only). |
| `REDIS_PORT` | No | `6379` | Host port mapped to container port `6379` (bound to `127.0.0.1` only). |

## Frontend (`frontend/.env.local`)

All `NEXT_PUBLIC_*` variables are bundled into browser JavaScript. **Never store secrets here.**

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `NEXT_PUBLIC_API_BASE_URL` | No | `http://localhost:8000` | Origin URL of the FastAPI backend API. |
| `NEXT_PUBLIC_API_V1_PREFIX` | No | `/api/v1` | Versioned API prefix matching the backend `API_V1_PREFIX`. |
| `NEXT_PUBLIC_APP_ENV` | No | `development` | Environment label rendered in the application header. |
