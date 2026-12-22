# WHITE — Secure QR Entry, Table Sessions & Customer Digital Menu

Status: **Implemented and verified against live PostgreSQL 16 + Redis 7 + real Chrome Playwright E2E (Step 6).**

Intentionally excluded (future steps): cart, ordering, checkout, cancellation workflow, KDS, staff order dispatch, payments, split billing, tips, service requests, complaints, loyalty, reviews, reservations, BLACK, and GREY.

## 1. Entities & Migration (`0006_white_qr_tables_sessions`)

| Table | Purpose | RLS |
| --- | --- | --- |
| `dining_tables` | Minimum WHITE physical table inventory (`table_code`, `label`, `area_section`, `capacity`, `status`). Unique per `(branch_id, table_code)`. Composite FK to `branches(id, organization_id)`. Uses `inactive`/`archived` states (`ON DELETE RESTRICT` preserves historical references). | `ENABLE` + `FORCE` |
| `qr_identities` | Opaque CSPRNG QR credentials (`target_type`: `branch` or `table`). Stores **only** `token_hash` (SHA-256 hex digest of 256-bit `secrets.token_urlsafe(32)`) and non-secret `token_prefix`. Raw tokens are returned **exactly once** upon creation or rotation. | `ENABLE` + `FORCE` |
| `guest_sessions` | Independent anonymous customer browser sessions bound to `(organization_id, branch_id, table_id, qr_identity_id, resolved_menu_id, resolved_menu_version_id)`. Stores **only** `session_token_hash` and unguessable `public_reference`. Zero personal guest data stored. | `ENABLE` + `FORCE` |

## 2. QR Security & Threat Model

- **Entropy & Hashing**: Tokens use 256 bits of CSPRNG entropy (`secrets.token_urlsafe(32)`). Plaintext tokens are never persisted or returned by list/get endpoints.
- **Rotation & Revocation**: `POST .../qr-codes/{qr_id}/rotate` atomically revokes the old credential (`revoked_at = now()`) and issues a replacement linked via `rotated_from_qr_id`. Revoked QRs cannot be reactivated.
- **QR SVG Generation**: Generated server-side via pure-Python `segno` (`>=1.6.1,<2.0.0`, zero transitive deps). Rendered in admin UI using `<img src="data:image/svg+xml;...">` (no `dangerouslySetInnerHTML`).
- **Narrow `SECURITY DEFINER` Functions**:
  - `public.mysa_resolve_qr_by_hash(text)` — validates `^[0-9a-f]{64}$`, fixed `search_path = pg_catalog, public`, zero dynamic SQL, returns at most 1 row of minimal venue/table/status metadata, restores previous `app.scope` GUC.
  - `public.mysa_lookup_guest_session_by_hash(text)` — same hardening; returns at most 1 session row matching the caller's HttpOnly cookie hash.
- **Rate Limiting**: Redis fixed-window limits on `POST /public/qr/{token}/resolve` (`30/60s`), `GET /public/menu/{ref}` (`60/60s`), and `POST /public/session/end` (`20/60s`).
- **Zero Admin/Internal Leakage**: Public menu responses omit `organization_id`, `branch_id`, `table_id`, `menu_id`, `item_id`, `category_id`, `user_id`, and all staff/audit fields.

## 3. Published Menu Resolution Rule

Only `published`, non-archived menus actively assigned to the resolved branch (`menu_branch_assignments.is_active = true`) with a non-null `current_published_version_id` are eligible.

Deterministic ordering when multiple menus are assigned:
```text
branch_assignment_order ASC > menu.display_order ASC > all_day preferred > menu.updated_at DESC > menu.id ASC
```

Snapshots are read exclusively from the frozen `menu_versions.snapshot` JSONB row and overlaid with branch-specific `menu_item_branch_overrides` (`is_visible_override`, `availability_status`, `availability_reason`, and `price_override` for non-variant items). Draft edits never appear until published.

## 4. Anonymous Guest Session & Privacy Rules

- Scanning a QR sets `HttpOnly`, `SameSite=Lax`, `Secure` (production) cookie `mysa_guest_session` plus `mysa_guest_csrf` (enforced on `POST /public/session/end`).
- Two customers scanning the same table QR receive **separate, isolated** `guest_sessions` rows and distinct `public_reference` URLs. Knowing another guest's `public_reference` without their HttpOnly cookie fails with `401`.
- Future ordering workflows will bind order records to `(guest_session.organization_id, branch_id, table_id, resolved_menu_version_id)` while preserving independent guest privacy and optional shared-table visibility controls.

## 5. Permissions Matrix (Seeded in `0006`)

| Role | Granted Table & QR Permissions |
| --- | --- |
| `platform_admin`, `org_owner`, `org_admin`, `brand_manager` | All 8 (`table.read`, `table.create`, `table.update`, `table.deactivate`, `qr.read`, `qr.create`, `qr.revoke`, `qr.rotate`) |
| `branch_manager` | `table.read`, `qr.read` |
| `staff` | `table.read` |

## 6. Known Limitations

- Ordering, cart, checkout, and shared-table visibility are deferred to subsequent steps.
- `EMAIL_PROVIDER=none` and `STORAGE_PROVIDER=none` remain unconfigured by default.
- Public menu images will render once object storage / public CDN asset delivery is configured.
