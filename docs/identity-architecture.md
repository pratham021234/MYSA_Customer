# MYSA Identity, Authentication & Authorization Architecture (Step 3)

## Core Principle: Global Identity ≠ Tenant Membership

A single `users` record represents a person globally across MYSA. Access to organizations, brands, and branches is granted **solely** through tenant-scoped `organization_memberships`, `membership_roles`, and `membership_branch_access`. A user may hold different roles across multiple organizations (e.g., `org_owner` in Organization A, `branch_manager` for one branch in Organization B).

## Entity Relationships

```text
users (global identity, Argon2id password_hash, Fernet-encrypted TOTP secret)
  ├── auth_sessions (server-side revocable sessions, SHA-256 refresh tokens + replay family)
  ├── auth_tokens (SHA-256 single-use tokens: email_verification, password_reset, mfa_challenge)
  ├── mfa_recovery_codes (SHA-256 single-use recovery codes)
  └── organization_memberships (RLS-enforced, composite UK id+organization_id)
        ├── membership_roles -> roles -> role_permissions -> permissions
        └── membership_branch_access -> branches (composite FK enforces same org!)
```

## Authentication Lifecycle

1. **Registration (`POST /api/v1/auth/register`):** Validates password policy (12–128 chars, upper, lower, digit, symbol), hashes with **Argon2id**, creates `pending_verification` user, stores SHA-256 hashed verification token, sends via `EmailProvider`. Duplicate emails run dummy Argon2id verification and return the same generic `202` response.
2. **Email Verification (`POST /api/v1/auth/verify-email`):** Row-locks (`FOR UPDATE`) and consumes single-use hashed token, sets `email_verified_at`, activates account.
3. **Login (`POST /api/v1/auth/login`):** Redis rate-limited; dummy Argon2id verify for unknown/inactive accounts; account lockout after `MAX_FAILED_LOGIN_ATTEMPTS`. If `mfa_enabled=true`, returns short-lived `mfa_challenge` token instead of a session; otherwise creates `auth_sessions` row + `HttpOnly` access JWT (15 min) + `HttpOnly` refresh cookie (7 days, scoped to `/api/v1/auth`) + `mysa_csrf_token` cookie.
4. **MFA Challenge (`POST /api/v1/auth/mfa/verify-login`):** Validates TOTP (`valid_window=1`) OR single-use SHA-256 recovery code (`FOR UPDATE`), then creates `auth_sessions(mfa_verified=true)`.
5. **Refresh Rotation (`POST /api/v1/auth/refresh`):** Acquires PostgreSQL row lock (`FOR UPDATE`) so concurrent refreshes cannot both succeed. Re-presenting `previous_refresh_token_hash` triggers **replay detection**, immediately revoking the entire `token_family_id` and recording `auth.refresh_replay_detected`.
6. **Logout / Logout All:** Marks session(s) revoked and clears cookies immediately.
7. **Password Recovery (`POST /auth/password/forgot`, `/auth/password/reset`):** Generic `202` response always (no email enumeration); single-use hashed reset token; reset revokes **all** active sessions.

## MFA Lifecycle (TOTP RFC 6238)

- Enrollment (`POST /auth/mfa/enroll`): stores encrypted pending secret (`Fernet`, `MFA_ENCRYPTION_KEY`) and returns `otpauth://` provisioning URI.
- Confirmation (`POST /auth/mfa/confirm`): validates 6-digit TOTP, promotes secret, marks session `mfa_verified=true`, generates 8 single-use recovery codes (plaintext returned **once**, stored SHA-256 hashed only).
- Disablement (`POST /auth/mfa/disable`): requires current password re-authentication **and** valid TOTP or recovery code.
- Platform administrative endpoints enforce `REQUIRE_MFA_FOR_PLATFORM_ADMIN=true` (`403 mfa_required` when unverified).

## Authorization Evaluation Order

Every protected endpoint executes server-side in `AuthorizationService`:
1. Verify JWT signature (`HS256`), `iss`, `aud`, `exp`, `iat`, `sub`, `sid`, `typ="access"`.
2. Confirm `auth_sessions` row is not revoked/expired and `users.status == 'active'`.
3. Enforce double-submit CSRF header (`X-CSRF-Token`) on cookie-authenticated unsafe methods.
4. Evaluate platform admin (+ MFA) OR active `organization_memberships` row for target `organization_id`.
5. Compute effective permissions from assigned `roles` → `role_permissions`.
6. For branch-scoped actions, verify `all_branches=true` OR target `branch_id` exists in `membership_branch_access`.
7. Construct immutable `TenantContext` and bind transaction-local PostgreSQL GUCs (`apply_tenant_context`) so **FORCE ROW LEVEL SECURITY** independently enforces isolation.

Unauthenticated → `401 Unauthorized`. Authenticated but unauthorized → `403 Forbidden`.

## Email Delivery Boundary

No external email provider credentials exist in this environment. `NullEmailProvider` (`EMAIL_PROVIDER=none`) logs that delivery was skipped **without logging tokens or URLs** and returns `delivered=False` honestly. To enable real email delivery in production, implement the `EmailProvider` protocol in `backend/app/services/email.py` (e.g., SMTP, SES, Postmark, or Resend) and wire it into `app.state.email_provider`.

## Built-In System Roles (Seeded by Migration `0003`)

- `platform_admin` (platform scope)
- `org_owner`, `org_admin`, `brand_manager` (organization scope)
- `branch_manager`, `staff`, `customer` (branch scope)

Zero fake users, organizations, or memberships are seeded.

## Remaining Production Hardening Notes
- Separate production migration owner role from the PostgreSQL cluster superuser.
- Integrate a real transactional email provider (`EmailProvider`).
- Add reverse-proxy TLS termination / HSTS, edge WAF, and production secret manager integration (including dedicated `MFA_ENCRYPTION_KEY`).
- Consider asymmetric JWT signing (RS256/EdDSA) if future external services must verify tokens independently.
- Admin bootstrap script/CLI for provisioning the initial verified `platform_admin` account safely in production.
