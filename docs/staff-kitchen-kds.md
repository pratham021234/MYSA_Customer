# WHITE — Staff Order Operations, Kitchen Display System (KDS) & Real-Time Dispatch

Status: **Implemented (Step 8); live PostgreSQL/Redis/Playwright verification pending Docker Desktop startup.**

## 1. Existing Step 7 Defect Found & Fixed

During pre-implementation inspection of `backend/app/services/orders.py`:
- **Authoritative cancellation deadline:** `cancellation_deadline_at` is stored on both `orders` and `order_items` (computed via PostgreSQL `SELECT now() + interval '120 seconds'` on `confirm_order()`).
- **Defect:** `review_cancellation_request()` previously clamped `item.quantity_dispatched` downward when approving a post-dispatch cancellation to satisfy `quantity_cancelled + quantity_dispatched <= quantity_ordered`. That rewrote historical dispatch records.
- **Backward-compatible fix (`0008_white_staff_kitchen_ops`):** Added `order_items.quantity_post_dispatch_cancelled` (`CHECK >= 0`, `CHECK <= quantity_dispatched`). Approved post-dispatch cancellations now allocate any undispatched portion to `quantity_cancelled` and any dispatched portion to `quantity_post_dispatch_cancelled`, keeping `quantity_dispatched` historically immutable forever. Corresponding `kitchen_ticket_items.post_dispatch_cancelled_qty` alerts the kitchen without altering ticket dispatch counts.

## 2. Models & Migration (`0008_white_staff_kitchen_ops`)

All 5 new tables enforce composite `(organization_id, branch_id)` foreign keys and `ENABLE` + `FORCE ROW LEVEL SECURITY`:

| Table | Purpose | `mysa_app` Grants |
| --- | --- | --- |
| `kitchen_stations` | Branch stations (`main`, `pizza`, `beverage`, `dessert`, `grill`, `bar`, `cold`, `custom`). Partial unique index limits active `is_default_fallback` to at most one per branch. | `SELECT, INSERT, UPDATE, DELETE` |
| `kitchen_station_assignments` | Exclusive category-OR-item routing rules per branch. | `SELECT, INSERT, UPDATE, DELETE` |
| `kitchen_tickets` | Immutable dispatch snapshot (`station_code_snapshot`, `station_name_snapshot`, `order_number_snapshot`, `table_label_snapshot`). Unique `(order_id, station_id, idempotency_key)` prevents duplicate tickets on retry. | `SELECT, INSERT, UPDATE, DELETE` |
| `kitchen_ticket_items` | Per-quantity conservation CHECK: `queued + preparing + ready + completed = quantity_dispatched`. | `SELECT, INSERT, UPDATE, DELETE` |
| `kitchen_ticket_events` | **Immutable append-only** KDS transition log. | **`SELECT, INSERT` ONLY** |

## 3. Deterministic Station Routing & Dispatch

Priority order (strictly server-authoritative):
1. Active item-level `kitchen_station_assignments` rule in the branch.
2. Active category-level rule in the branch.
3. Active branch `is_default_fallback` station.
4. Explicit `422 no_station_configured` error (never silently drops items).

Dispatch requires explicit staff action (`order.dispatch`), refuses unconfirmed (`409 order_not_confirmed`) and cancelled orders, locks rows (`SELECT ... FOR UPDATE`), and is idempotent per `idempotency_key`.

## 4. Real-Time SSE Architecture

- Uses Redis Pub/Sub via authenticated Server-Sent Events (`StreamingResponse`):
  - Staff inbox: `GET /api/v1/organizations/{org_id}/branches/{branch_id}/events/stream` (`order.read`)
  - KDS station: same URL with `?station_id=` (`kds.view`)
  - Guest live status: `GET /api/v1/public/orders/stream` (HttpOnly `mysa_guest_session` cookie only)
- **PostgreSQL remains sole source of truth.** Events carry minimal non-sensitive notifications triggering client REST refetch; Redis failure logs a warning and never corrupts PostgreSQL transactions. Clients fall back cleanly to manual refresh/polling when Redis is unavailable.

## 5. Kitchen Permissions (Seeded in `0008`)

| Role | Permissions |
| --- | --- |
| `platform_admin`, `org_owner`, `org_admin`, `brand_manager` | `kitchen.station.manage`, `kds.view`, `kds.prepare`, `kds.recall`, `kds.complete` |
| `branch_manager` | `kds.view`, `kds.prepare`, `kds.recall`, `kds.complete` |
| `staff` | `kds.view`, `kds.prepare`, `kds.complete` (no `kds.recall`, no `kitchen.station.manage`) |
