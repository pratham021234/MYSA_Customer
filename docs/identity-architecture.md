# Future Identity & Access Architecture (Design Boundary — Not Yet Implemented)

Step 2 deliberately does **not** implement fake authentication, mock JWTs, or placeholder users. This document defines the target model that Step 3 will implement on top of Step 2's `TenantContext` and PostgreSQL RLS policies.

## Core Principle: Multi-Organization, Multi-Role Memberships

A single person **must** be able to belong to multiple organizations and hold different roles at different scopes (e.g., Owner of Organization A, Branch Manager at one branch of Organization B). A single global `users.role` column is insufficient and will not be used.

## Target Personas & Scope Mapping

| Persona | Typical Scope | `TenantContext.scope` | Notes |
| --- | --- | --- | --- |
| Platform Administrator | MYSA Platform | `platform` | Internal MYSA staff; MFA required; all actions audited. |
| Organization Owner | Organization | `organization` | Full ownership of one org, its brands, branches, and billing. |
| Organization Administrator | Organization | `organization` | Manages org settings, brands, branches, and staff memberships. |
| Brand Manager | Brand (within Org) | `organization` (with `brand_id` claim) | Manages assigned brand(s) and their branches; enforced via RBAC + RLS. |
| Branch Manager | Branch | `branch` | Manages one operational branch (`organization_id` + `branch_id`). |
| Restaurant Staff | Branch | `branch` | Role-scoped permissions (server, cashier, kitchen, host). |
| Customer (registered) | Platform / Branch visit | scoped per session | Global customer identity with explicit visit/order access only. |
| Guest Customer | Single dining session | scoped per session | Ephemeral signed session bound to a single branch/table visit; no PII required to browse/order. |

## Target Data Model (Planned for Step 3)
- `users`: global identity (UUID, normalized email/phone, Argon2id password hash, status, MFA metadata).
- `roles` & `permissions`: explicit permission catalog (e.g., `brand.read`, `branch.write`, `order.create`).
- `memberships`: `(user_id, organization_id, brand_id NULL, branch_id NULL, role_id, status)` tying a user to concrete org/brand/branch scopes.
- `sessions` / `refresh_tokens`: revocable server-side session records.

## Integration with Step 2
1. Step 3 authenticates the caller and verifies membership + permission for the requested resource.
2. Only **after** verification does FastAPI dependency injection construct an immutable `TenantContext`.
3. Services call `apply_tenant_context(session, context)` inside the transaction so PostgreSQL RLS independently enforces the exact same scope.
4. `require_dev_admin_context` (`ENABLE_DEV_ADMIN_API`) is removed or restricted strictly to automated bootstrap tests once real auth is live.
