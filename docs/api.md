# MYSA API Reference (`/api/v1`)

## System Endpoints (Always Active)

| Method | Path | Description | Status Codes |
| --- | --- | --- | --- |
| `GET` | `/api/v1/health` | Process liveness check (no backing-service queries). | `200` |
| `GET` | `/api/v1/ready` | Live PostgreSQL `SELECT 1` (required) and Redis `PING` (optional). | `200` (`ready`/`degraded`), `503` (`not_ready`) |

## Organization, Brand & Branch Endpoints

> **SECURITY NOTICE — NOT PRODUCTION-ACCESSIBLE:**  
> Real user authentication and RBAC are **not yet implemented**. Every endpoint below is gated by `require_dev_admin_context`:
> - Returns `403 Forbidden` (`code: "endpoint_disabled_pending_auth"`) by default in all environments.
> - `ENABLE_DEV_ADMIN_API=true` is rejected by `Settings` validation in `staging` and `production`.
> - In `development`/`test` only, when `ENABLE_DEV_ADMIN_API=true` and `DEV_ADMIN_API_KEY` (>= 32 chars) is set, callers must send header `X-MYSA-Dev-Admin-Key` (validated via `hmac.compare_digest`). Missing/invalid keys return `401 Unauthorized`.

| Method | Path | Description | Success |
| --- | --- | --- | --- |
| `POST` | `/api/v1/organizations` | Create organization (platform scope). | `201` |
| `GET` | `/api/v1/organizations?limit=20&offset=0` | Paginated list of organizations (platform scope). | `200` |
| `GET` | `/api/v1/organizations/{organization_id}` | Retrieve organization. | `200` / `404` |
| `PATCH` | `/api/v1/organizations/{organization_id}` | Update organization fields / status (sets `archived_at` on archive). | `200` / `404` |
| `POST` | `/api/v1/organizations/{organization_id}/brands` | Create brand under organization. | `201` / `404` / `409` |
| `GET` | `/api/v1/organizations/{organization_id}/brands?limit=20&offset=0` | Paginated list of brands under organization. | `200` / `404` |
| `GET` | `/api/v1/organizations/{organization_id}/brands/{brand_id}` | Retrieve brand within organization. | `200` / `404` |
| `PATCH` | `/api/v1/organizations/{organization_id}/brands/{brand_id}` | Update brand within organization. | `200` / `404` |
| `POST` | `/api/v1/organizations/{organization_id}/brands/{brand_id}/branches` | Create branch under org & brand (DB composite FK enforces same-org ownership). | `201` / `404` / `409` |
| `GET` | `/api/v1/organizations/{organization_id}/branches?brand_id=&limit=20&offset=0` | Paginated list of branches (optional `brand_id` filter). | `200` / `404` |
| `GET` | `/api/v1/organizations/{organization_id}/branches/{branch_id}` | Retrieve branch within organization. | `200` / `404` |
| `PATCH` | `/api/v1/organizations/{organization_id}/branches/{branch_id}` | Update branch within organization. | `200` / `404` |

## Standard Responses

- **Pagination:** `{ "items": [...], "total": int, "limit": 1..100, "offset": >=0 }`
- **Errors:** `{ "code": string, "message": string, "details": [{ "field": string | null, "reason": string }], "request_id": string | null }`
- **Validation:** Unknown JSON fields are rejected (`extra="forbid"`). Slugs/branch codes must be lowercase kebab-case; countries ISO 3166-1 alpha-2; currencies ISO 4217; timezones valid IANA identifiers.
