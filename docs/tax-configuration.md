# MYSA WHITE — Configurable Tax Engine

MYSA **does not hardcode any statutory GST or VAT rate**. All tax rates, registration numbers, rounding modes, pricing modes, and optional service charges are configured per branch and versioned immutably.

## Models

- **`tax_categories`**: Branch-level classifications linked from `menu_items.tax_reference_code` (supports `is_exempt` and `is_zero_rated`).
- **`tax_policies`**: Named branch policy specifying `jurisdiction_code`, `currency_code`, `tax_registration_number`, `pricing_mode` (`exclusive` | `inclusive`), and `rounding_mode` (`half_up` | `half_even`).
- **`tax_policy_versions`** *(append-only)*: Immutable versions with `effective_from` / `effective_until`, `components_json` (e.g., India `CGST` + `SGST` or `IGST`, zero or more components), `category_overrides_json`, optional `service_charge_*` settings, `tip_suggestions_percent_json`, and `tip_allocation_policy`.

## Pricing & Rounding Semantics

- **Exclusive (`exclusive`):** Tax components are computed on top of net post-discount taxable value.
- **Inclusive (`inclusive`):** Taxable base and component taxes are extracted from tax-inclusive menu prices (`divisor = 1 + sum_rate / 100`), assigning any rounding penny deterministically to the final component.
- **Historical Immutability:** Finalized bills copy the policy version ID, settings snapshot, and component breakdown. Creating a new `tax_policy_version` affects only new/recalculated draft bills.
- **Optional Service Charge:** Disabled by default (`service_charge_enabled = false`). Displayed separately from statutory taxes when explicitly enabled by the venue.

## Pre-Production Notice

Businesses must have their configured tax policies, GST registration details, and HSN/SAC classifications verified by a qualified tax professional before issuing real statutory invoices.
