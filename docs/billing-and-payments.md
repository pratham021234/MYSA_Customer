# MYSA WHITE — Billing & Payments

Step 9 adds the commercial financial foundation for MYSA WHITE while keeping PostgreSQL as the sole source of truth and preserving all Steps 1–8 invariants.

## Billing Lifecycle

1. **Draft (`draft`):** Staff generates a bill from eligible confirmed/dispatched/ready orders (`single_order`, `guest_session`, or `table_consolidated`). Pre-dispatch and approved post-dispatch cancelled quantities are excluded from `quantity_billed` without rewriting historical dispatch records. Drafts may be recalculated or receive permission-checked adjustments (`item_discount`, `bill_discount`, `manual_adjustment`, `service_charge_override`).
2. **Finalized (`finalized`):** Locks venue identity, line-item snapshots, discount amounts, tax policy version, and tax breakdown; posts balanced double-entry ledger entries (`bill_finalized`). Later menu or tax changes never alter a finalized bill.
3. **Partially Paid (`partially_paid`):** Verified settlement(s) cover less than `grand_total_amount`. Issues `partial_payment` receipt(s) only.
4. **Paid (`paid`):** Verified bill-principal payments equal `grand_total_amount` (`outstanding_amount = 0.00`). Issues immutable `paid_final` receipt.
5. **Voided (`voided`):** Permitted only when `paid_amount = 0.00`; releases `bill_orders.is_active` and posts reversing ledger entries when voiding a finalized bill.

## Split Bills

Supported modes (`POST .../billing/bills/{bill_id}/splits`):
- `equal`: Deterministic rounding remainder assigned to the last share.
- `custom`: Explicit positive amounts summing exactly to `grand_total_amount`.
- `item` / `quantity`: Every billable unit must be assigned exactly once; remainder assigned deterministically to the last group.

## Payment Provider Abstraction & Webhooks

- Default environment setting: `PAYMENT_PROVIDER=none` (`UnavailablePaymentProvider`). Initiating digital payments returns honest HTTP `503`.
- Development/test adapter: `PAYMENT_PROVIDER=sandbox` (`SandboxPaymentProvider`), **strictly forbidden** in `staging`/`production`.
- Creating a `payment_intent` never marks a bill paid. Only a valid HMAC-SHA256 signed webhook (`X-MYSA-Payment-Signature`) posted to `/api/v1/payments/webhooks/{provider_code}` with exact amount & currency match and non-duplicate `(provider_code, provider_event_id)` settles a digital payment.
- Delayed failure webhooks never regress an already succeeded payment intent.
- No raw card numbers, CVVs, PINs, or UPI credentials are collected or stored.

## Cash Payments, Tips & Refunds

- **Cash:** Confirmed exclusively by authorized staff (`billing.cash.record`) with `amount_tendered`, `amount_applied`, `tip_amount`, and computed `change_returned`. Recorded in `cash_payments` and distinguished from gateway settlements (`verified_by_type = 'staff_cash'`).
- **Tips:** Optional, never compulsory, tracked separately in `tips` and `liability:tips_payable` — never mixed into food revenue or statutory tax.
- **Refunds:** Two-step `requested` (`billing.refund.initiate`) → `approved`/`rejected` (`billing.refund.approve`). Never deletes or rewrites original transactions; appends compensating ledger entries and issues an immutable `refund_note` receipt.

## Guest Privacy & Tenant Isolation

- Guest endpoints (`/api/v1/public/billing/*`) require the HttpOnly `mysa_guest_session` cookie (plus `mysa_guest_csrf` on unsafe methods).
- A second guest at the same table cannot view another guest's bills, payment attempts, transactions, or receipts.
- All tenant-owned billing tables enforce PostgreSQL `FORCE ROW LEVEL SECURITY` with composite `(organization_id, branch_id)` foreign keys.
