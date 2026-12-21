"""Create identity, session, MFA, RBAC, and tenant-scoped membership tables with RLS.

Seeds the system permission catalog and 7 built-in roles (NO fake users or orgs).
Enables and forces Row-Level Security on all new sensitive and tenant-scoped tables,
adds `public.mysa_current_user_id()`, extends `audit_events` RLS for auth-scoped
user events (`organization_id IS NULL`), and grants least-privilege access to APP_DB_ROLE.

Revision ID: 0003_identity_auth_rbac
Revises: 0002_tenancy_and_rls
Create Date: 2026-12-21
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import get_settings

revision: str = "0003_identity_auth_rbac"
down_revision: str | None = "0002_tenancy_and_rls"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_PERMISSIONS: tuple[tuple[str, str, str], ...] = (
    ("platform.org.create", "Create new customer organizations", "platform"),
    ("platform.org.list", "List organizations across the platform", "platform"),
    ("platform.admin", "Perform platform administrative actions", "platform"),
    ("org.read", "Read organization profile and status", "organization"),
    ("org.write", "Update organization profile and status", "organization"),
    ("brand.read", "Read brands within an organization", "organization"),
    ("brand.write", "Create and update brands within an organization", "organization"),
    ("branch.read", "Read branches within authorized scope", "branch"),
    ("branch.write", "Create and update branches within authorized scope", "branch"),
    ("member.read", "View organization memberships and branch grants", "organization"),
    ("member.invite", "Invite users to an organization", "organization"),
    ("member.manage", "Activate, suspend, revoke, and scope memberships", "organization"),
    ("role.manage", "Create custom roles and assign role permissions", "organization"),
    ("audit.read", "Read organization audit events", "organization"),
)

_SYSTEM_ROLES: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    (
        "platform_admin",
        "Platform Administrator",
        "platform",
        tuple(code for code, _, _ in _PERMISSIONS),
    ),
    (
        "org_owner",
        "Organization Owner",
        "organization",
        (
            "org.read",
            "org.write",
            "brand.read",
            "brand.write",
            "branch.read",
            "branch.write",
            "member.read",
            "member.invite",
            "member.manage",
            "role.manage",
            "audit.read",
        ),
    ),
    (
        "org_admin",
        "Organization Administrator",
        "organization",
        (
            "org.read",
            "org.write",
            "brand.read",
            "brand.write",
            "branch.read",
            "branch.write",
            "member.read",
            "member.invite",
            "member.manage",
            "audit.read",
        ),
    ),
    (
        "brand_manager",
        "Brand Manager",
        "organization",
        ("org.read", "brand.read", "brand.write", "branch.read", "branch.write", "member.read"),
    ),
    (
        "branch_manager",
        "Branch Manager",
        "branch",
        ("org.read", "brand.read", "branch.read", "branch.write", "member.read"),
    ),
    (
        "staff",
        "Restaurant Staff",
        "branch",
        ("org.read", "brand.read", "branch.read"),
    ),
    (
        "customer",
        "Customer",
        "branch",
        (),
    ),
)

_NAMESPACE = uuid.UUID("7f9d3b8a-4e2c-41a6-9c1d-2b5e8f0a3c4d")


def _det_uuid(label: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, label)


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("full_name", sa.String(length=160), nullable=False),
        sa.Column("email", sa.String(length=254), nullable=False),
        sa.Column(
            "status",
            sa.String(length=32),
            server_default=sa.text("'pending_verification'"),
            nullable=False,
        ),
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column(
            "is_platform_admin",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "mfa_enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("mfa_secret_encrypted", sa.String(length=512), nullable=True),
        sa.Column("mfa_pending_secret_encrypted", sa.String(length=512), nullable=True),
        sa.Column("mfa_verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "failed_login_attempts",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "security_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_users"),
        sa.UniqueConstraint("email", name="uq_users_email"),
        sa.CheckConstraint(
            "status IN ('pending_verification', 'active', 'suspended', 'disabled')",
            name="status_valid",
        ),
        sa.CheckConstraint("email = lower(btrim(email))", name="email_normalized"),
        sa.CheckConstraint("char_length(btrim(full_name)) > 0", name="full_name_nonempty"),
        sa.CheckConstraint("failed_login_attempts >= 0", name="failed_attempts_nonneg"),
    )
    op.create_index("ix_users_status", "users", ["status"])

    op.create_table(
        "auth_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("token_family_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("refresh_token_hash", sa.String(length=64), nullable=False),
        sa.Column("previous_refresh_token_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "rotation_counter",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "mfa_verified",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("user_agent", sa.String(length=255), nullable=True),
        sa.Column("ip_address", sa.String(length=64), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_reason", sa.String(length=64), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_auth_sessions"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_auth_sessions_user_id_users",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("refresh_token_hash", name="uq_auth_sessions_refresh_token_hash"),
        sa.CheckConstraint("rotation_counter >= 0", name="rotation_counter_nonneg"),
    )
    op.create_index("ix_auth_sessions_user_active", "auth_sessions", ["user_id", "revoked_at"])
    op.create_index("ix_auth_sessions_family", "auth_sessions", ["token_family_id"])

    op.create_table(
        "auth_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("purpose", sa.String(length=32), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_auth_tokens"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_auth_tokens_user_id_users",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("token_hash", name="uq_auth_tokens_token_hash"),
        sa.CheckConstraint(
            "purpose IN ('email_verification', 'password_reset', 'mfa_challenge')",
            name="purpose_valid",
        ),
    )
    op.create_index("ix_auth_tokens_user_purpose", "auth_tokens", ["user_id", "purpose"])

    op.create_table(
        "mfa_recovery_codes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_mfa_recovery_codes"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_mfa_recovery_codes_user_id_users",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("user_id", "code_hash", name="uq_mfa_recovery_user_hash"),
    )
    op.create_index("ix_mfa_recovery_user_unused", "mfa_recovery_codes", ["user_id", "used_at"])

    op.create_table(
        "permissions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("code", sa.String(length=80), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("scope_level", sa.String(length=24), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_permissions"),
        sa.UniqueConstraint("code", name="uq_permissions_code"),
        sa.CheckConstraint(
            "scope_level IN ('platform', 'organization', 'branch')",
            name="scope_valid",
        ),
    )

    op.create_table(
        "roles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("key", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("scope_level", sa.String(length=24), nullable=False),
        sa.Column(
            "is_system",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_roles"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_roles_organization_id_organizations",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "scope_level IN ('platform', 'organization', 'branch')",
            name="scope_valid",
        ),
        sa.CheckConstraint(
            "(is_system = true AND organization_id IS NULL) "
            "OR (is_system = false AND organization_id IS NOT NULL)",
            name="system_org_consistent",
        ),
    )
    op.create_index(
        "uq_roles_system_key",
        "roles",
        ["key"],
        unique=True,
        postgresql_where=sa.text("organization_id IS NULL"),
    )
    op.create_index(
        "uq_roles_org_key",
        "roles",
        ["organization_id", "key"],
        unique=True,
        postgresql_where=sa.text("organization_id IS NOT NULL"),
    )

    op.create_table(
        "role_permissions",
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("permission_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.PrimaryKeyConstraint("role_id", "permission_id", name="pk_role_permissions"),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["roles.id"],
            name="fk_role_permissions_role_id_roles",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["permission_id"],
            ["permissions.id"],
            name="fk_role_permissions_permission_id_permissions",
            ondelete="CASCADE",
        ),
    )

    op.create_table(
        "organization_memberships",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'invited'"),
            nullable=False,
        ),
        sa.Column(
            "all_branches",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("invited_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "invited_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_organization_memberships"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_organization_memberships_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_organization_memberships_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by_user_id"],
            ["users.id"],
            name="fk_organization_memberships_invited_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("user_id", "organization_id", name="uq_org_memberships_user_org"),
        sa.UniqueConstraint("id", "organization_id", name="uq_org_memberships_id_org"),
        sa.CheckConstraint(
            "status IN ('invited', 'active', 'suspended', 'revoked')",
            name="status_valid",
        ),
    )
    op.create_index(
        "ix_org_memberships_org_status",
        "organization_memberships",
        ["organization_id", "status"],
    )
    op.create_index(
        "ix_org_memberships_user_status",
        "organization_memberships",
        ["user_id", "status"],
    )

    op.create_table(
        "membership_roles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("role_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_membership_roles"),
        sa.ForeignKeyConstraint(
            ["membership_id", "organization_id"],
            ["organization_memberships.id", "organization_memberships.organization_id"],
            name="fk_membership_roles_member_org",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["role_id"],
            ["roles.id"],
            name="fk_membership_roles_role_id_roles",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("membership_id", "role_id", name="uq_membership_roles_member_role"),
    )
    op.create_index(
        "ix_membership_roles_org_member",
        "membership_roles",
        ["organization_id", "membership_id"],
    )

    # Add composite unique key on branches so membership_branch_access can enforce
    # same-organization integrity at the database level without altering migration 0002.
    op.create_unique_constraint("uq_branches_id_org", "branches", ["id", "organization_id"])

    op.create_table(
        "membership_branch_access",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("membership_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_membership_branch_access"),
        sa.ForeignKeyConstraint(
            ["membership_id", "organization_id"],
            ["organization_memberships.id", "organization_memberships.organization_id"],
            name="fk_membership_branch_member_org",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_membership_branch_branch_org",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint(
            "membership_id", "branch_id", name="uq_membership_branch_member_branch"
        ),
    )
    op.create_index(
        "ix_membership_branch_org_member",
        "membership_branch_access",
        ["organization_id", "membership_id"],
    )

    # Seed immutable system permission catalog and built-in roles (zero fake users/orgs).
    permissions_tbl = sa.table(
        "permissions",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("code", sa.String),
        sa.column("description", sa.String),
        sa.column("scope_level", sa.String),
    )
    roles_tbl = sa.table(
        "roles",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("organization_id", postgresql.UUID(as_uuid=True)),
        sa.column("key", sa.String),
        sa.column("name", sa.String),
        sa.column("scope_level", sa.String),
        sa.column("is_system", sa.Boolean),
    )
    role_perms_tbl = sa.table(
        "role_permissions",
        sa.column("role_id", postgresql.UUID(as_uuid=True)),
        sa.column("permission_id", postgresql.UUID(as_uuid=True)),
    )

    perm_ids: dict[str, uuid.UUID] = {}
    perm_rows = []
    for code, desc, scope in _PERMISSIONS:
        pid = _det_uuid(f"perm:{code}")
        perm_ids[code] = pid
        perm_rows.append({"id": pid, "code": code, "description": desc, "scope_level": scope})
    op.bulk_insert(permissions_tbl, perm_rows)

    role_rows = []
    rp_rows = []
    for key, name, scope, perm_codes in _SYSTEM_ROLES:
        rid = _det_uuid(f"role:{key}")
        role_rows.append(
            {
                "id": rid,
                "organization_id": None,
                "key": key,
                "name": name,
                "scope_level": scope,
                "is_system": True,
            }
        )
        for pcode in perm_codes:
            rp_rows.append({"role_id": rid, "permission_id": perm_ids[pcode]})
    op.bulk_insert(roles_tbl, role_rows)
    op.bulk_insert(role_perms_tbl, rp_rows)

    # Add fail-closed user_id helper function for own-identity / own-membership RLS.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.mysa_current_user_id()
        RETURNS uuid
        LANGUAGE plpgsql
        STABLE
        AS $$
        BEGIN
            RETURN NULLIF(current_setting('app.user_id', true), '')::uuid;
        EXCEPTION WHEN invalid_text_representation THEN
            RETURN NULL;
        END;
        $$
        """
    )

    # Enable AND force RLS on sensitive identity and tenant-scoped membership tables.
    for tbl in (
        "users",
        "auth_sessions",
        "auth_tokens",
        "mfa_recovery_codes",
        "roles",
        "organization_memberships",
        "membership_roles",
        "membership_branch_access",
    ):
        op.execute(f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE public.{tbl} FORCE ROW LEVEL SECURITY;")

    # Global auth tables: denied when scope is unset ('none'); accessible strictly under
    # 'auth' / 'platform' scope (or own row where appropriate for users).
    op.execute(
        """
        CREATE POLICY users_select_policy ON public.users
            FOR SELECT
            USING (
                public.mysa_current_scope() IN ('platform', 'auth')
                OR id = public.mysa_current_user_id()
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND EXISTS (
                        SELECT 1 FROM public.organization_memberships om
                        WHERE om.user_id = users.id
                          AND om.organization_id = public.mysa_current_org_id()
                    )
                )
            );
        CREATE POLICY users_insert_policy ON public.users
            FOR INSERT
            WITH CHECK (public.mysa_current_scope() IN ('platform', 'auth'));
        CREATE POLICY users_update_policy ON public.users
            FOR UPDATE
            USING (
                public.mysa_current_scope() IN ('platform', 'auth')
                OR id = public.mysa_current_user_id()
            )
            WITH CHECK (
                public.mysa_current_scope() IN ('platform', 'auth')
                OR id = public.mysa_current_user_id()
            );
        CREATE POLICY users_delete_policy ON public.users
            FOR DELETE
            USING (public.mysa_current_scope() = 'platform');

        CREATE POLICY auth_sessions_all_policy ON public.auth_sessions
            FOR ALL
            USING (
                public.mysa_current_scope() IN ('platform', 'auth')
                OR user_id = public.mysa_current_user_id()
            )
            WITH CHECK (
                public.mysa_current_scope() IN ('platform', 'auth')
                OR user_id = public.mysa_current_user_id()
            );

        CREATE POLICY auth_tokens_all_policy ON public.auth_tokens
            FOR ALL
            USING (public.mysa_current_scope() IN ('platform', 'auth'))
            WITH CHECK (public.mysa_current_scope() IN ('platform', 'auth'));

        CREATE POLICY mfa_recovery_codes_all_policy ON public.mfa_recovery_codes
            FOR ALL
            USING (
                public.mysa_current_scope() IN ('platform', 'auth')
                OR user_id = public.mysa_current_user_id()
            )
            WITH CHECK (
                public.mysa_current_scope() IN ('platform', 'auth')
                OR user_id = public.mysa_current_user_id()
            );

        CREATE POLICY roles_select_policy ON public.roles
            FOR SELECT
            USING (
                public.mysa_current_scope() IN ('platform', 'auth')
                OR (
                    is_system = true
                    AND public.mysa_current_scope() IN ('organization', 'branch')
                )
                OR (
                    public.mysa_current_scope() IN ('organization', 'branch')
                    AND organization_id = public.mysa_current_org_id()
                )
            );
        CREATE POLICY roles_insert_policy ON public.roles
            FOR INSERT
            WITH CHECK (
                public.mysa_current_scope() = 'platform'
                OR (
                    is_system = false
                    AND public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
            );
        CREATE POLICY roles_update_policy ON public.roles
            FOR UPDATE
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    is_system = false
                    AND public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
            )
            WITH CHECK (
                public.mysa_current_scope() = 'platform'
                OR (
                    is_system = false
                    AND public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
            );
        CREATE POLICY roles_delete_policy ON public.roles
            FOR DELETE
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    is_system = false
                    AND public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
            );

        CREATE POLICY org_memberships_select_policy ON public.organization_memberships
            FOR SELECT
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'auth'
                    AND user_id = public.mysa_current_user_id()
                )
                OR (
                    public.mysa_current_scope() IN ('organization', 'branch')
                    AND organization_id = public.mysa_current_org_id()
                )
            );
        CREATE POLICY org_memberships_insert_policy ON public.organization_memberships
            FOR INSERT
            WITH CHECK (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
            );
        CREATE POLICY org_memberships_update_policy ON public.organization_memberships
            FOR UPDATE
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
                OR (
                    public.mysa_current_scope() = 'auth'
                    AND user_id = public.mysa_current_user_id()
                    AND status = 'invited'
                )
            )
            WITH CHECK (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
                OR (
                    public.mysa_current_scope() = 'auth'
                    AND user_id = public.mysa_current_user_id()
                    AND status = 'active'
                )
            );
        CREATE POLICY org_memberships_delete_policy ON public.organization_memberships
            FOR DELETE
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
            );

        CREATE POLICY membership_roles_select_policy ON public.membership_roles
            FOR SELECT
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() IN ('organization', 'branch')
                    AND organization_id = public.mysa_current_org_id()
                )
                OR (
                    public.mysa_current_scope() = 'auth'
                    AND EXISTS (
                        SELECT 1 FROM public.organization_memberships om
                        WHERE om.id = membership_roles.membership_id
                          AND om.user_id = public.mysa_current_user_id()
                    )
                )
            );
        CREATE POLICY membership_roles_modify_policy ON public.membership_roles
            FOR ALL
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
            )
            WITH CHECK (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
            );

        CREATE POLICY membership_branch_select_policy ON public.membership_branch_access
            FOR SELECT
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() IN ('organization', 'branch')
                    AND organization_id = public.mysa_current_org_id()
                )
                OR (
                    public.mysa_current_scope() = 'auth'
                    AND EXISTS (
                        SELECT 1 FROM public.organization_memberships om
                        WHERE om.id = membership_branch_access.membership_id
                          AND om.user_id = public.mysa_current_user_id()
                    )
                )
            );
        CREATE POLICY membership_branch_modify_policy ON public.membership_branch_access
            FOR ALL
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
            )
            WITH CHECK (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
            );
        """
    )

    # Extend audit_events INSERT and SELECT policies so auth-scoped events (organization_id
    # IS NULL) can be written via SQLAlchemy INSERT...RETURNING strictly for the active user.
    op.execute(
        """
        DROP POLICY IF EXISTS audit_events_insert_policy ON public.audit_events;
        CREATE POLICY audit_events_insert_policy ON public.audit_events
            FOR INSERT
            WITH CHECK (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'auth'
                    AND organization_id IS NULL
                    AND (
                        entity_id = public.mysa_current_user_id()
                        OR actor_id = public.mysa_current_user_id()::text
                    )
                )
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
                OR (
                    public.mysa_current_scope() = 'branch'
                    AND organization_id = public.mysa_current_org_id()
                    AND branch_id = public.mysa_current_branch_id()
                )
            );

        DROP POLICY IF EXISTS audit_events_select_policy ON public.audit_events;
        CREATE POLICY audit_events_select_policy ON public.audit_events
            FOR SELECT
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'auth'
                    AND organization_id IS NULL
                    AND (
                        entity_id = public.mysa_current_user_id()
                        OR actor_id = public.mysa_current_user_id()::text
                    )
                )
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
                OR (
                    public.mysa_current_scope() = 'branch'
                    AND organization_id = public.mysa_current_org_id()
                    AND branch_id = public.mysa_current_branch_id()
                )
            );
        """
    )

    app_role = get_settings().APP_DB_ROLE
    grant_sql = """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '__APP_ROLE__') THEN
                EXECUTE format(
                    'GRANT EXECUTE ON FUNCTION public.mysa_current_user_id() TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.users TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.auth_sessions TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.auth_tokens TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.mfa_recovery_codes TO %I',
                    '__APP_ROLE__'
                );
                -- Permission catalog is strictly read-only for the runtime role.
                EXECUTE format(
                    'GRANT SELECT ON public.permissions TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON public.permissions FROM %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.roles TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, DELETE ON public.role_permissions TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.organization_memberships TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.membership_roles TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.membership_branch_access TO %I',
                    '__APP_ROLE__'
                );
            END IF;
        END
        $$
    """.replace("__APP_ROLE__", app_role)
    op.execute(grant_sql)


def downgrade() -> None:
    op.execute(
        """
        DROP POLICY IF EXISTS audit_events_select_policy ON public.audit_events;
        CREATE POLICY audit_events_select_policy ON public.audit_events
            FOR SELECT
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
                OR (
                    public.mysa_current_scope() = 'branch'
                    AND organization_id = public.mysa_current_org_id()
                    AND branch_id = public.mysa_current_branch_id()
                )
            );
        DROP POLICY IF EXISTS audit_events_insert_policy ON public.audit_events;
        CREATE POLICY audit_events_insert_policy ON public.audit_events
            FOR INSERT
            WITH CHECK (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
                OR (
                    public.mysa_current_scope() = 'branch'
                    AND organization_id = public.mysa_current_org_id()
                    AND branch_id = public.mysa_current_branch_id()
                )
            );
        """
    )

    op.execute("DROP POLICY IF EXISTS users_select_policy ON public.users;")
    op.drop_table("membership_branch_access")
    op.drop_constraint("uq_branches_id_org", "branches", type_="unique")
    op.drop_table("membership_roles")
    op.drop_table("organization_memberships")
    op.drop_table("role_permissions")
    op.drop_table("roles")
    op.drop_table("permissions")
    op.drop_table("mfa_recovery_codes")
    op.drop_table("auth_tokens")
    op.drop_table("auth_sessions")
    op.drop_table("users")
    op.execute("DROP FUNCTION IF EXISTS public.mysa_current_user_id();")
