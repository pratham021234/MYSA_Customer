# MYSA WHITE — Immutable Financial Ledger & Reconciliation

## Double-Entry Accounting Model

Every finalized financial event appends a balanced `entry_group_id` to `financial_ledger_entries`, enforced in `LedgerService.post_balanced_group(...)`:

`SUM(debit_amount) == SUM(credit_amount)`

Exact `NUMERIC(12, 2)` columns are used everywhere; floating-point arithmetic is forbidden. Each row is single-sided (`CHECK ((debit_amount > 0 AND credit_amount = 0) OR (credit_amount > 0 AND debit_amount = 0))`) and keyed by `(branch_id, idempotency_key)`.

### Accounts

| Account Code | Role |
|---|---|
| `asset:accounts_receivable` | Finalized bill principal awaiting payment |
| `asset:cash_on_hand` | Staff-confirmed cash collections minus cash refunds |
| `asset:gateway_clearing` | Verified digital settlements minus provider refunds |
| `revenue:food_beverage` | Gross food/beverage value net of inclusive tax |
| `revenue:service_charge` | Optional venue service charge (when enabled) |
| `contra:discounts` | Item-level and bill-level discounts |
| `liability:tax_payable` | Statutory tax liabilities snapshotted per policy |
| `liability:tips_payable` | Optional guest tips held separately from revenue |
| `contra:refunds` | Verified refund reversals |
| `adjustment:rounding` / `adjustment:reconciliation` | Explicit adjustment accounts |

### Posting Rules

- **Bill Finalized (`bill_finalized`):** DR `asset:accounts_receivable` (`grand_total`), DR `contra:discounts` (`discount_amount`), CR `revenue:food_beverage`, CR `liability:tax_payable`, CR `revenue:service_charge`.
- **Cash Confirmed (`payment_cash`):** DR `asset:cash_on_hand` (`applied + tip`), CR `asset:accounts_receivable` (`applied`), CR `liability:tips_payable` (`tip`).
- **Digital Settled (`payment_digital`):** DR `asset:gateway_clearing` (`applied + tip`), CR `asset:accounts_receivable` (`applied`), CR `liability:tips_payable` (`tip`).
- **Refund Succeeded (`refund_issued`):** DR `contra:refunds` (`amount`), DR `liability:tips_payable` (`tip_refund`), CR `asset:cash_on_hand` or `asset:gateway_clearing`.
- **Bill Voided (`adjustment`):** Full compensating reversal of `bill_finalized`.

## Immutability & App-Role Privileges

The non-owner `mysa_app` database role holds **`SELECT, INSERT` ONLY** on:
- `financial_ledger_entries`
- `receipts`
- `bill_adjustments`
- `tax_policy_versions`
- `payment_webhook_events`

`UPDATE`, `DELETE`, and `TRUNCATE` are explicitly revoked.

## Reconciliation

`POST .../billing/reconciliation` compares expected totals (from verified transactions or ledger balances over `[period_start, period_end]`) against operator-entered `actual_amount`, storing `matched` or `discrepancy` records in `reconciliation_records`.
