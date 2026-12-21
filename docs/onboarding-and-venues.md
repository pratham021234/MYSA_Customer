# MYSA WHITE Onboarding, Venue Configuration & Storage

## Onboarding State Machine

Persisted server-authoritatively in `onboarding_sessions` (RLS-enforced per `user_id` / `platform`):

```text
not_started
  └── organization_created   (POST /api/v1/onboarding/organization — atomic org + org_owner)
        └── brand_configured (PUT  /api/v1/onboarding/brand — optional logo upload)
              └── branch_created (POST /api/v1/onboarding/branch — composite FK enforced)
                    └── venue_configured (PUT /api/v1/onboarding/venue — profile/hours/services/policies)
                          └── completed  (POST /api/v1/onboarding/complete — activates branch)
```

Invalid step skips return `409 invalid_onboarding_transition`. Retrying organization creation returns the existing organization idempotently rather than creating duplicates.

## Atomic Organization + Owner Provisioning

`public.mysa_provision_org_with_owner(...)` (`SECURITY DEFINER`, `SET search_path = public, pg_catalog`) creates the new `organizations` row, active `all_branches=true` `organization_memberships` row, and `membership_roles` row for built-in `org_owner` inside a **single PostgreSQL transaction**. Callers cannot supply a role or target user ID; `mysa_app` retains zero broad `INSERT` privileges on `organizations` or `organization_memberships`.

## Normalized Venue Configuration Tables (Migration `0004_white_onboarding_venue`)

All tables enforce composite FK `(branch_id, organization_id) -> branches(id, organization_id)` and `ENABLE` + `FORCE ROW LEVEL SECURITY`:

- **`venue_profiles`**: category, cuisines, description, public contact info, website, branding preferences, locale, date/time format, unit system, default settings.
- **`venue_operating_hours`**: day of week (`0=Mon..6=Sun`), closed flag, open/close times, overnight flag, multiple intervals per day. Service-layer linear week-minute validation rejects closed/open conflicts and overlapping intervals including overnight wrap-around.
- **`venue_service_modes`**: `dine_in`, `takeaway`, `pickup`, `counter_ordering`, `table_service` with `enabled`, `availability_status` (`unconfigured|configured|paused`), and `config`. No order processing yet.
- **`venue_policies`**: versioned (`version`, `is_active`) policies for `cancellation`, `service_request`, `guest_access`, `table_sharing`, and `tax_reference`. Statutory tax rates are never hardcoded.
- **`storage_assets`**: tenant-scoped file metadata (`object_key`, sanitized `original_filename`, `content_type`, `byte_size`, `sha256_checksum`, `visibility='private'`).

## Step 4 Permissions Added & Seeded

| Code | Scope | Roles |
| --- | --- | --- |
| `onboarding.manage` | organization | `platform_admin`, `org_owner`, `org_admin` |
| `brand.logo.upload` | organization | `platform_admin`, `org_owner`, `org_admin`, `brand_manager` |
| `venue.read` | branch | `platform_admin`, `org_owner`, `org_admin`, `brand_manager`, `branch_manager`, `staff` |
| `venue.write` | branch | `platform_admin`, `org_owner`, `org_admin`, `brand_manager`, `branch_manager` |
| `venue.hours.write` | branch | `platform_admin`, `org_owner`, `org_admin`, `brand_manager`, `branch_manager` |
| `venue.services.write` | branch | `platform_admin`, `org_owner`, `org_admin`, `brand_manager`, `branch_manager` |
| `venue.policies.write` | branch | `platform_admin`, `org_owner`, `org_admin`, `branch_manager` |

## File Storage Abstraction

Configured via `STORAGE_PROVIDER` in `backend/.env`:
- `none` (default): `NullStorageProvider` — honestly returns `503` when uploading logos while allowing all other brand setup steps to complete.
- `local` (development/test ONLY; rejected in `staging`/`production`): `LocalDiskStorageProvider` — validates root containment (no path traversal), `image/png`, `image/jpeg`, `image/webp` MIME allowlist, **binary magic-byte signatures**, `MAX_UPLOAD_BYTES` (default 2 MB), sanitized filenames, UUID object keys, and tenant-scoped private downloads via `GET /api/v1/organizations/{organization_id}/assets/{asset_id}`.

Cloud object storage (S3/R2/GCS) is **not configured** in this environment; implement `StorageProvider` in `backend/app/services/storage.py` before production uploads.

## Known Limitations
- Transactional email (`EMAIL_PROVIDER=none`) and cloud object storage (`STORAGE_PROVIDER=none`) remain unconfigured in this environment.
- Menu/catalog management, QR ordering, kitchen display, payments, inventory, reservations, BLACK, and GREY are intentionally out of scope for Step 4.
