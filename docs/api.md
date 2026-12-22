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

## WHITE Tables, QR Credentials & Public Digital Menu — Step 6

### Admin Routes (`/api/v1/organizations/{organization_id}/branches/{branch_id}`)

| Method | Path | Required Permission | Notes |
| --- | --- | --- | --- |
| `GET` / `POST` | `/tables` | `table.read` / `table.create` | List / create table (`UNIQUE(branch_id, table_code)`). |
| `PATCH` | `/tables/{table_id}` | `table.update` | Edit label, section, capacity, active/inactive status. |
| `POST` | `/tables/{table_id}/deactivate` | `table.deactivate` | Deactivates table (`410 table_inactive` on new QR scans). |
| `GET` / `POST` | `/qr-codes` | `qr.read` / `qr.create` | List non-secret metadata / issue one-time token + printable SVG. |
| `GET` | `/qr-codes/{qr_id}` | `qr.read` | Non-secret QR metadata only. |
| `PATCH` | `/qr-codes/{qr_id}/status` | `qr.revoke` | Pause/resume non-revoked QR (`active`/`inactive`). |
| `POST` | `/qr-codes/{qr_id}/revoke` | `qr.revoke` | Permanently revokes QR credential. |
| `POST` | `/qr-codes/{qr_id}/rotate` | `qr.rotate` | Atomically revokes old QR and issues replacement token + SVG. |

### Public Anonymous Customer Routes (`/api/v1/public`)

| Method | Path | Auth | Rate Limit | Notes |
| --- | --- | --- | --- | --- |
| `POST` | `/public/qr/{qr_token}/resolve` | None | Redis (`30/60s`) | Resolves SHA-256 hash; sets HttpOnly `mysa_guest_session` + `mysa_guest_csrf` cookies. |
| `GET` | `/public/menu/{public_reference}` | Guest cookie matching `public_reference` | Redis (`60/60s`) | Returns frozen published menu snapshot with branch overrides; zero internal IDs. |
| `POST` | `/public/session/end` | Guest cookie + guest CSRF | Redis (`20/60s`) | Revokes guest session & clears cookies. |

See [QR & Customer Menu Documentation](qr-and-customer-menu.md) for threat model and resolution rules.

## WHITE Cart, Ordering Engine & Order Lifecycle — Step 7

### Public Guest Session Ordering Routes (`/api/v1/public/orders`)

All routes require an active HttpOnly `mysa_guest_session` cookie; mutating routes additionally enforce `mysa_guest_csrf` + `X-CSRF-Token` double-submit and Redis rate limits.

| Method | Path | Rate Limit | Notes |
| --- | --- | --- | --- |
| `POST` | `/public/orders/cart/validate` | `60/60s` | Validates lines, variants, modifiers, branch overrides & menu version; returns authoritative Decimal pricing. |
| `POST` | `/public/orders` | `20/60s` | Idempotent (`idempotency_key`); creates order in `awaiting_confirmation` (never dispatched). |
| `POST` | `/public/orders/{order_ref}/confirm` | `20/60s` | Explicit customer confirmation; sets server-UTC 2-minute cancellation deadline. |
| `GET` | `/public/orders` | `60/60s` | Lists ONLY the caller guest session's own orders. |
| `GET` | `/public/orders/{order_ref}` | `60/60s` | Returns caller's own order only (`404` for other sessions). |
| `POST` | `/public/orders/{order_ref}/items/{item_ref}/cancel` | `20/60s` | Direct full/partial cancellation within 2-min pre-dispatch window (idempotent). |
| `POST` | `/public/orders/{order_ref}/items/{item_ref}/cancellation-request` | `20/60s` | Creates `pending_review` staff request without mutating live quantities. |

### Staff Backend Transition Foundations (`/api/v1/organizations/{organization_id}/branches/{branch_id}/orders`)

| Method | Path | Permission | Notes |
| --- | --- | --- | --- |
| `GET` | `/orders` | `order.read` | Lists branch orders (Step 8 UI deferred). |
| `POST` | `/orders/{order_id}/items/{order_item_id}/dispatch` | `order.dispatch` | Dispatches confirmed qty (`409` before confirmation). |
| `POST` | `/orders/{order_id}/cancellations/{cancellation_id}/review` | `order.cancellation.review` | Approves or rejects a `pending_review` cancellation request with audit log. |

See [Orders & Lifecycle Documentation](orders-and-lifecycle.md) for state machine and invariants.

## WHITE Staff Order Inbox, Kitchen Stations, KDS & Real-Time SSE — Step 8

### Staff Inbox & Dispatch (`/api/v1/organizations/{organization_id}/branches/{branch_id}`)

| Method | Path | Permission | Notes |
| --- | --- | --- | --- |
| `GET` | `/orders` | `order.read` | Supports `status_filter`, `search`, `sort=newest\|oldest\|priority`. |
| `GET` | `/orders/detail/{order_id}` | `order.read` | Full detail with allergens, modifiers, events & cancellation records. |
| `POST` | `/orders/{order_id}/dispatch` | `order.dispatch` | Explicit idempotent multi-station dispatch (`409` if unconfirmed; `422` if no station). |
| `GET` / `POST` | `/kitchen/stations` | `kds.view` / `kitchen.station.manage` | List / create branch kitchen stations. |
| `PATCH` | `/kitchen/stations/{station_id}` | `kitchen.station.manage` | Edit station metadata or fallback flag. |
| `POST` | `/kitchen/stations/{station_id}/deactivate` | `kitchen.station.manage` | Deactivates station without altering past tickets. |
| `GET` / `POST` | `/kitchen/assignments` | `kds.view` / `kitchen.station.manage` | Category-OR-item routing rules. |
| `DELETE` | `/kitchen/assignments/{assignment_id}` | `kitchen.station.manage` | Removes routing rule. |
| `GET` | `/kds/tickets` | `kds.view` | Dispatched tickets only (filters: `station_id`, `status`). |
| `POST` | `/kds/tickets/{ticket_id}/items/{ticket_item_id}/action` | `kds.prepare` / `kds.recall` / `kds.complete` | Actions: `start`, `ready`, `recall` (reason required), `complete`, `delay`, `note`. |
| `GET` | `/events/stream` | `order.read` (or `kds.view` with `?station_id=`) | Authenticated branch/station SSE stream. |

### Guest Live Stream

| Method | Path | Auth | Notes |
| --- | --- | --- | --- |
| `GET` | `/public/orders/stream` | HttpOnly `mysa_guest_session` cookie | Guest-session-scoped SSE updates (zero kitchen/staff data). |

See [Staff & Kitchen KDS Documentation](staff-kitchen-kds.md) for routing, quantity conservation & Step 7 cancellation fix details.

## WHITE Billing, Tax Engine, Split Bills, Payments, Refunds, Receipts & Ledger — Step 9

### Staff Billing & Owner Reporting (`/api/v1/organizations/{organization_id}/branches/{branch_id}/billing`)

| Method | Path | Permission | Notes |
| --- | --- | --- | --- |
| `GET` / `POST` | `/tax-categories` | `billing.read` / `billing.tax.manage` | Branch item tax categories (`is_exempt`, `is_zero_rated`). |
| `GET` / `POST` | `/tax-policies` | `billing.read` / `billing.tax.manage` | Versioned branch tax policies (`exclusive`/`inclusive`, optional service charge). |
| `POST` | `/tax-policies/{policy_id}/versions` | `billing.tax.manage` | Append immutable policy version with `effective_from`/`effective_until`. |
| `GET` / `PUT` | `/provider` | `billing.read` / `billing.provider.manage` | Branch payment provider config (`none` \| `sandbox` dev/test only). |
| `GET` / `POST` | `/bills` | `billing.read` / `billing.generate` | List/generate draft bill (`single_order`, `guest_session`, `table_consolidated`). |
| `GET` | `/bills/{bill_id}` | `billing.read` | Bill detail with line snapshots, adjustments, and splits. |
| `POST` | `/bills/{bill_id}/recalculate` | `billing.generate` | Refresh draft bill quantities/taxes prior to finalization. |
| `POST` | `/bills/{bill_id}/adjustments` | `billing.discount.manage` | Apply append-only item/bill discount or manual adjustment. |
| `POST` | `/bills/{bill_id}/finalize` | `billing.finalize` | Lock immutable snapshot & post balanced `bill_finalized` ledger entries. |
| `POST` | `/bills/{bill_id}/void` | `billing.finalize` | Void unpaid bill, release orders, and reverse ledger entries. |
| `POST` | `/bills/{bill_id}/splits` | `billing.split.manage` | Configure `equal`, `custom`, `item`, or `quantity` splits. |
| `POST` | `/bills/{bill_id}/cash-payments` | `billing.cash.record` | Staff-confirmed cash collection with tip, change & immutable receipt. |
| `GET` | `/bills/{bill_id}/payments` | `billing.payment.view` | Intents, verified transactions, and refunds for bill. |
| `GET` | `/bills/{bill_id}/receipts` | `billing.read` | Immutable issued receipts (`partial_payment`, `paid_final`, `refund_note`). |
| `POST` | `/bills/{bill_id}/refunds` | `billing.refund.initiate` | Request full/partial refund linked to immutable original transaction. |
| `POST` | `/refunds/{refund_id}/review` | `billing.refund.approve` | Approve/reject refund; posts compensating ledger entries & `refund_note`. |
| `GET` | `/ledger` | `billing.reports.view` | Append-only balanced double-entry ledger entries. |
| `GET` / `POST` | `/reconciliation` | `billing.reports.view` | Record and list drawer/provider/ledger reconciliation checks. |
| `GET` | `/overview` | `billing.reports.view` | Verified owner financial overview (separates ordered/billed/collected/refunds/tips). |

### Public Guest Billing & Signed Webhooks

| Method | Path | Auth | Notes |
| --- | --- | --- | --- |
| `GET` | `/public/billing/bills` | HttpOnly `mysa_guest_session` | Guest's own/participating bills only (strips other guests' private data). |
| `GET` | `/public/billing/bills/{bill_ref}` | HttpOnly `mysa_guest_session` | Single bill summary for authorized guest session. |
| `POST` | `/public/billing/bills/{bill_ref}/payment-intents` | Guest cookie + CSRF | Creates intent; returns honest `503` if `PAYMENT_PROVIDER=none`. |
| `GET` | `/public/billing/payments` | HttpOnly `mysa_guest_session` | Guest's own intents and verified transactions only. |
| `GET` | `/public/billing/receipts` | HttpOnly `mysa_guest_session` | Guest's own immutable receipts only. |
| `POST` | `/payments/webhooks/{provider_code}` | `X-MYSA-Payment-Signature` HMAC | Verifies signature, amount, currency & event idempotency; settles payment. |
| `POST` | `/payments/sandbox/simulate-webhook` | Dev/test sandbox + CSRF | Signs & dispatches callback through real webhook pipeline (disabled in staging/prod). |

See [Billing & Payments](billing-and-payments.md), [Financial Ledger](financial-ledger.md), and [Tax Configuration](tax-configuration.md).
