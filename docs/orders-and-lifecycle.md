# WHITE — Customer Cart, Ordering Engine & Order Lifecycle

Status: **Implemented and verified against live PostgreSQL 16 + Redis 7 + real Chrome Playwright E2E (Step 7).**

Intentionally excluded (future steps): payment gateway, UPI/card/wallet/cash settlement, split billing, GST calculation, tips, service-charge collection, KDS, staff dashboard UI, inventory, reservations, loyalty, reviews, BLACK, and GREY.

## 1. Data Model (`alembic/versions/0007_white_orders.py`)

| Table | Purpose | `mysa_app` Grants |
| --- | --- | --- |
| `order_sequences` | Per-branch monotonic counter (`SELECT ... FOR UPDATE`) producing `ORD-000001` unique per branch. | `SELECT, INSERT, UPDATE, DELETE` |
| `orders` | Bound to org, branch, optional table, `guest_session_id`, `menu_version_id`, `idempotency_key` (`UNIQUE(guest_session_id, idempotency_key)`), unguessable `order_ref`, exact `NUMERIC(12,2)` totals, server UTC `confirmed_at` & `cancellation_deadline_at`. | `SELECT, INSERT, UPDATE, DELETE` |
| `order_items` | Immutable historical snapshots (`item_name_snapshot`, `variant_name_snapshot`, `modifier_snapshots`, `dietary_labels_snapshot`, `allergen_status_snapshot`, `allergen_codes_snapshot`, `unit_price`, `branch_override_applied`). DB CHECK enforces `quantity_cancelled + quantity_dispatched <= quantity_ordered`. | `SELECT, INSERT, UPDATE, DELETE` |
| `order_cancellations` | Per-item & partial-quantity direct cancellations and post-dispatch staff-review requests (`UNIQUE(order_id, idempotency_key)`). | `SELECT, INSERT, UPDATE, DELETE` |
| `order_events` | **Immutable append-only** lifecycle ledger (`SELECT, INSERT` only; `UPDATE, DELETE, TRUNCATE` revoked). | **`SELECT, INSERT` ONLY** |

All 5 tables have `ENABLE` + `FORCE ROW LEVEL SECURITY`.

## 2. Lifecycle State Machine

```text
Cart (client sessionStorage, server-validated)
  └── POST /public/orders ──► awaiting_confirmation  (NOT dispatched!)
                                  ├── direct pre-confirm cancel ──► partially_cancelled / cancelled
                                  └── POST /confirm ──► confirmed  (sets DB UTC deadline = now + 120s)
                                                          ├── <= 2m, undispatched ──► direct cancel (full/partial)
                                                          ├── staff POST /dispatch ──► partially_dispatched / dispatched
                                                          └── > 2m OR dispatched ──► customer cancellation-request (pending_review)
                                                                                         └── staff /review (approve / reject)
```

Illegal transitions fail closed (`409 order_not_confirmed`, `409 cancellation_window_expired`, `409 item_already_dispatched`, `409 quantity_not_cancellable`).

## 3. Pricing, Taxes & Two-Minute Cancellation Engine

- Every line is validated and priced **server-side** using Python `Decimal` / PostgreSQL `NUMERIC(12, 2)` from the active published `MenuVersion.snapshot` plus live `MenuItemBranchOverride` rows.
- Client totals, prices, tax amounts, and discounts are never accepted (`extra="forbid"`).
- Opaque deterministic `catalog_ref(version_id, kind, entity_id)` tokens prevent raw internal UUID leakage on public responses.
- Taxes/service charges are **not** hardcoded (`tax_amount = 0.00`, `tax_configured = False`, explicit disclosure text).
- Direct customer cancellation compares PostgreSQL `SELECT now()` UTC against `order_items.cancellation_deadline_at` under row lock (`SELECT ... FOR UPDATE`).
- **Step 8 update (`0008_white_staff_kitchen_ops`):** Approved post-dispatch cancellations are now tracked in `order_items.quantity_post_dispatch_cancelled` so `quantity_dispatched` is never rewritten downward. Effective non-cancelled quantity = `quantity_ordered - quantity_cancelled - quantity_post_dispatch_cancelled`.
- **Step 9 update (`0009_white_billing_payments`):** Historical `orders.subtotal_amount`, `orders.tax_amount`, `orders.tax_configured`, `orders.tax_snapshot`, and `orders.total_amount` remain pre-billing order snapshots and are **never** silently reinterpreted as finalized tax invoices or collected revenue. Finalized billing lives in `bills`, `bill_line_items`, `tax_policy_versions`, `payment_transactions`, `receipts`, and `financial_ledger_entries`. See [Billing & Payments](billing-and-payments.md).

## 4. Permissions & Staff Integration Boundary (Step 8)

| Role | Order Permissions |
| --- | --- |
| `platform_admin`, `org_owner`, `org_admin`, `brand_manager` | `order.read`, `order.dispatch`, `order.cancellation.review`, `order.cancel.staff` |
| `branch_manager` | `order.read`, `order.dispatch`, `order.cancellation.review` |
| `staff` | `order.read` |

Anonymous guests **cannot** access any staff order/dispatch/review route (`401`). Guest orders are strictly isolated by HttpOnly `mysa_guest_session` cookie (two guests at the same table cannot see or cancel each other's orders).

## 5. Known Limitations

- Staff order inbox, KDS display, and kitchen routing UI are intentionally deferred to Step 8.
- Payment collection, GST calculations, and split billing are not implemented.
- `npm audit` shows 2 high dev-only advisories in `jsdom` → `parse5` (`GHSA-wp8c-jm64-5g84`); 0 production vulnerabilities. Not force-upgraded because `jsdom@29` is a breaking major version change.
- Real email and object storage providers remain unconfigured (`none`).
