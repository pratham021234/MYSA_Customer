# Environment Variables Reference

Copy the `.env.example` templates into local `.env` files (ignored by Git). Never commit real credentials or secrets.

## Backend (`backend/.env`)

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `APP_NAME` | No | `MYSA API` | Service display name. |
| `APP_VERSION` | No | `0.1.0` | Application version. |
| `APP_ENV` | No | `development` | `development` \| `staging` \| `production` \| `test`. |
| `API_V1_PREFIX` | No | `/api/v1` | Prefix for version 1 API routes. |
| `LOG_LEVEL` | No | `INFO` | `DEBUG` \| `INFO` \| `WARNING` \| `ERROR` \| `CRITICAL`. |
| `LOG_FORMAT` | No | `text` | `text` or `json` (recommended in production). |
| `SECRET_KEY` | **Yes** | — | Min 16 chars in dev/test; min 32 chars and no placeholders in staging/production. |
| `DATABASE_URL` | **Yes** | — | Non-owner runtime PostgreSQL URL (`mysa_app`). SQLite is rejected. |
| `MIGRATION_DATABASE_URL` | No* | unset | Privileged owner PostgreSQL URL used strictly by Alembic (`mysa_owner`). Falls back to `DATABASE_URL` if unset. |
| `APP_DB_ROLE` | No | `mysa_app` | Validated lowercase PostgreSQL identifier granted least-privilege DML by migration `0002`. |
| `DB_ECHO` | No | `false` | SQL logging. Forced `false` in staging/production. |
| `DB_POOL_SIZE` | No | `5` | SQLAlchemy connection pool size (1–100). |
| `DB_MAX_OVERFLOW` | No | `10` | Max overflow connections (0–100). |
| `DB_POOL_TIMEOUT_SECONDS` | No | `30` | Connection pool wait timeout. |
| `DB_POOL_RECYCLE_SECONDS` | No | `1800` | Recycle interval for idle pooled connections. |
| `ENABLE_DEV_ADMIN_API` | No | `false` | Enables temporary dev/test-only `X-MYSA-Dev-Admin-Key` access to org endpoints. **Forbidden** in staging/production. |
| `DEV_ADMIN_API_KEY` | If enabled | unset | Required when `ENABLE_DEV_ADMIN_API=true` (min 32 chars, no placeholders). |
| `REDIS_URL` | No | unset | Optional `redis://` or `rediss://` URL checked by `/api/v1/ready`. |
| `REDIS_CONNECT_TIMEOUT_SECONDS` | No | `2.0` | Redis socket connect/read timeout. |
| `CORS_ALLOWED_ORIGINS` | No* | `["http://localhost:3000"]` | Explicit origins; wildcard `*` forbidden in staging/production. |
| `TRUSTED_HOSTS` | No* | `[]` | Allowed Host headers; required and no `*` in staging/production. |

## Infrastructure (`infrastructure/.env`)

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `POSTGRES_DB` | No | `mysa` | PostgreSQL database name. |
| `POSTGRES_USER` | No | `mysa_owner` | Owner role used by Alembic migrations. |
| `POSTGRES_PASSWORD` | **Yes** | — | Required owner password. |
| `POSTGRES_PORT` | No | `5433` | Host port mapped to container `5432` (avoids host Postgres on `5432`). |
| `MYSA_APP_DB_USER` | No | `mysa_app` | Non-owner runtime role created by `01-init-app-role.sh`. |
| `MYSA_APP_DB_PASSWORD` | **Yes** | — | Required runtime app role password. |
| `REDIS_PORT` | No | `6379` | Host port mapped to container `6379`. |

## Frontend (`frontend/.env.local`)

All `NEXT_PUBLIC_*` variables are exposed to the browser. Never place secrets here.

| Variable | Required | Default | Description |
| --- | --- | --- | --- |
| `NEXT_PUBLIC_API_BASE_URL` | No | `http://localhost:8000` | FastAPI backend origin. |
| `NEXT_PUBLIC_API_V1_PREFIX` | No | `/api/v1` | API version prefix. |
| `NEXT_PUBLIC_APP_ENV` | No | `development` | Environment label shown in header. |
