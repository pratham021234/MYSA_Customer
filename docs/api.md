# MYSA API Reference (`/api/v1`)

## System Endpoints (Always Active)

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/api/v1/health` | Process liveness check (`200`). |
| `GET` | `/api/v1/ready` | Live PostgreSQL `SELECT 1` (required) + Redis `PING` (`200`/`503`). |

## Authentication, Sessions, Password Recovery & MFA (`/api/v1/auth`)

| Method | Path | Auth | Rate Limit | Notes |
| --- | --- | --- | --- | --- |
| `POST` | `/auth/register` | Public | Redis (`10/300s`) | Returns `202` generic response; hashes password with Argon2id. |
| `POST` | `/auth/verify-email` | Public | — | Consumes single-use hashed token, activates user. |
| `POST` | `/auth/login` | Public | Redis (`10/60s`) | Sets `HttpOnly` access/refresh + CSRF cookies, or returns `mfa_required=true` + `challenge_token`. |
| `POST` | `/auth/mfa/verify-login` | Public | Redis (`8/300s`) | Verifies TOTP or single-use recovery code, completes session. |
| `POST` | `/auth/refresh` | Cookie + CSRF | Redis (`30/60s`) | Row-locked rotation; replay revokes entire token family. |
| `POST` | `/auth/logout` | Session + CSRF | — | Revokes current session & clears cookies. |
| `POST` | `/auth/logout-all` | Session + CSRF | — | Revokes all active sessions for caller. |
| `GET` | `/auth/me` | Session | — | Caller profile + real org memberships, roles, permissions, branch IDs. |
| `GET` | `/auth/sessions` | Session | — | Lists active sessions for caller. |
| `DELETE` | `/auth/sessions/{session_id}` | Session + CSRF | — | Revokes a specific session owned by caller. |
| `POST` | `/auth/password/forgot` | Public | Redis (`5/900s`) | Generic `202` always (no email enumeration). |
| `POST` | `/auth/password/reset` | Public | Redis (`8/900s`) | Consumes hashed token, updates password, revokes ALL sessions. |
| `POST` | `/auth/mfa/enroll` | Session + CSRF | — | Creates encrypted pending TOTP secret + provisioning URI. |
| `POST` | `/auth/mfa/confirm` | Session + CSRF | Redis (`8/300s`) | Enables MFA; returns 8 one-time recovery codes (shown once). |
| `POST` | `/auth/mfa/disable` | Session + CSRF | Redis (`8/300s`) | Requires current password + valid TOTP/recovery code. |

## Organizations, Brands, Branches, Roles & Memberships (`/api/v1/organizations`)

All endpoints require an active authenticated session (`401` if anonymous) and explicit server-side permission (`403` if denied). Platform operations additionally require `is_platform_admin=true` **and** `mfa_verified=true` (`403 mfa_required` otherwise).

| Method | Path | Required Permission / Scope |
| --- | --- | --- |
| `POST` | `/organizations` | `platform.org.create` (platform admin + MFA) |
| `GET` | `/organizations?limit=20&offset=0` | `platform.org.list` (platform admin + MFA) |
| `GET` | `/organizations/{organization_id}` | `org.read` |
| `PATCH` | `/organizations/{organization_id}` | `org.write` |
| `POST` | `/organizations/{organization_id}/brands` | `brand.write` |
| `GET` | `/organizations/{organization_id}/brands` | `brand.read` |
| `GET` | `/organizations/{organization_id}/brands/{brand_id}` | `brand.read` |
| `PATCH` | `/organizations/{organization_id}/brands/{brand_id}` | `brand.write` |
| `POST` | `/organizations/{organization_id}/brands/{brand_id}/branches` | `branch.write` |
| `GET` | `/organizations/{organization_id}/branches` | `branch.read` |
| `GET` | `/organizations/{organization_id}/branches/{branch_id}` | `branch.read` + branch access |
| `PATCH` | `/organizations/{organization_id}/branches/{branch_id}` | `branch.write` + branch access |
| `GET` | `/organizations/{organization_id}/roles` | `member.read` |
| `GET` | `/organizations/{organization_id}/memberships` | `member.read` |
| `POST` | `/organizations/{organization_id}/memberships` | `member.invite` |
| `POST` | `/organizations/{organization_id}/memberships/{membership_id}/accept` | Authenticated invited user (self only) |
| `PATCH` | `/organizations/{organization_id}/memberships/{membership_id}` | `member.manage` |

*(No fake data, no public admin bypass, no tokens stored in `localStorage`.)*

## WHITE Menu & Catalog (`/api/v1/organizations/{organization_id}`) — Step 5

| Method | Path | Required Permission | Notes |
| --- | --- | --- | --- |
| `GET` | `/menus/metadata` | `menu.read` | Allowlisted dietary labels, allergen codes, enums. |
| `GET` | `/menus` | `menu.read` | Paginated org menu list (`status`, `limit`, `offset`). |
| `POST` | `/menus` | `menu.create` | Creates draft menu (`version=1`). |
| `GET` | `/menus/{menu_id}` | `menu.read` | Single menu with assigned branch IDs. |
| `PATCH` | `/menus/{menu_id}` | `menu.update` | Requires `expected_version` (`409 version_conflict`). |
| `POST` | `/menus/{menu_id}/archive` | `menu.archive` | Requires `expected_version`; locks menu against edits/publish. |
| `GET` | `/menus/{menu_id}/branches` | `menu.read` | Lists branch assignments. |
| `PUT` | `/menus/{menu_id}/branches` | `menu.assign_branch` | Replaces same-org branch assignments. |
| `GET` | `/menus/{menu_id}/preview` | `menu.read` | Draft snapshot + validation issues list. |
| `POST` | `/menus/{menu_id}/publish` | `menu.publish` | Row-locked atomic publish → immutable `menu_versions` row (`422` if invalid, `409` if stale). |
| `GET` | `/menus/{menu_id}/versions` | `menu.read` | Lists immutable published version history. |
| `GET` | `/menus/{menu_id}/versions/{version_id}` | `menu.read` | Returns frozen JSONB snapshot. |
| `GET` / `POST` | `/menus/{menu_id}/categories` | `menu.read` / `menu.category.manage` | List / create category. |
| `PATCH` | `/menus/{menu_id}/categories/{category_id}` | `menu.category.manage` | Update or archive category (cycle-checked). |
| `POST` | `/menus/{menu_id}/categories/reorder` | `menu.category.manage` | Persists category `display_order`. |
| `GET` | `/menus/{menu_id}/items` | `menu.read` | Search, category, availability, dietary filters. |
| `POST` | `/menus/{menu_id}/items` | `menu.item.manage` (+ `menu.pricing.manage` if priced) | Unambiguous Decimal pricing & structured allergen validation. |
| `GET` | `/menus/{menu_id}/items/{item_id}` | `menu.read` | Hydrated item with variants, modifiers, overrides. |
| `PATCH` | `/menus/{menu_id}/items/{item_id}` | `menu.item.manage` (+ `menu.pricing.manage` if pricing/tax fields changed) | Optimistic concurrency via `expected_version`. |
| `POST` | `/menus/{menu_id}/items/{item_id}/archive` | `menu.item.manage` | Requires `expected_version`. |
| `PUT` | `/menus/{menu_id}/items/{item_id}/variants` | `menu.item.manage` + `menu.pricing.manage` | Replaces variants (`has_variants=true`, `base_price=null`). |
| `PUT` | `/menus/{menu_id}/items/{item_id}/modifiers` | `menu.item.manage` | Replaces attached modifier groups. |
| `POST` | `/menus/{menu_id}/items/{item_id}/image` | `menu.item.manage` | Reuses `StorageProvider` (`503` when `STORAGE_PROVIDER=none`). |
| `PUT` | `/menus/{menu_id}/items/{item_id}/branch-overrides/{branch_id}` | `menu.item.manage` (+ `menu.pricing.manage` if `price_override` set) | Upserts branch-specific availability/visibility/price override. |
| `GET` | `/modifier-groups` | `menu.read` | Lists reusable org modifier groups & options. |
| `POST` | `/modifier-groups` | `menu.modifier.manage` (+ `menu.pricing.manage` if non-zero adjustment) | Creates group + options with selection rule checks. |
| `PATCH` | `/modifier-groups/{group_id}` | `menu.modifier.manage` | Updates group metadata/selection rules. |
| `PUT` | `/modifier-groups/{group_id}/options` | `menu.modifier.manage` (+ `menu.pricing.manage` if non-zero adjustment) | Replaces options with Decimal adjustments. |

See [Menu & Catalog Documentation](menu-catalog.md) for invariants and versioning rules.
