"""Add WHITE onboarding lifecycle, storage metadata, venue configuration, and permissions.

Extends organizations, brands, and branches with minimal business-setup columns.
Adds normalized RLS-protected tables:
  - storage_assets
  - onboarding_sessions
  - venue_profiles
  - venue_operating_hours
  - venue_service_modes
  - venue_policies

Adds SECURITY DEFINER function `public.mysa_provision_org_with_owner` so an
authenticated user can atomically create a new organization and receive ONLY the
built-in `org_owner` role inside one transaction without granting broad INSERT
privileges on organizations or memberships to `mysa_app`.

Revision ID: 0004_white_onboarding_venue
Revises: 0003_identity_auth_rbac
Create Date: 2026-12-21
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import get_settings

revision: str = "0004_white_onboarding_venue"
down_revision: str | None = "0003_identity_auth_rbac"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAMESPACE = uuid.UUID("7f9d3b8a-4e2c-41a6-9c1d-2b5e8f0a3c4d")

_NEW_PERMISSIONS: tuple[tuple[str, str, str], ...] = (
    ("onboarding.manage", "Manage restaurant onboarding flow", "organization"),
    ("brand.logo.upload", "Upload brand logo asset metadata", "organization"),
    ("venue.read", "Read venue profile, hours, services, and policies", "branch"),
    ("venue.write", "Update venue profile and preferences", "branch"),
    ("venue.hours.write", "Configure venue operating hours", "branch"),
    ("venue.services.write", "Configure venue service modes", "branch"),
    ("venue.policies.write", "Update versioned venue policies", "branch"),
)

_ROLE_GRANTS: dict[str, tuple[str, ...]] = {
    "platform_admin": tuple(code for code, _, _ in _NEW_PERMISSIONS),
    "org_owner": tuple(code for code, _, _ in _NEW_PERMISSIONS),
    "org_admin": (
        "onboarding.manage",
        "brand.logo.upload",
        "venue.read",
        "venue.write",
        "venue.hours.write",
        "venue.services.write",
        "venue.policies.write",
    ),
    "brand_manager": (
        "brand.logo.upload",
        "venue.read",
        "venue.write",
        "venue.hours.write",
        "venue.services.write",
    ),
    "branch_manager": (
        "venue.read",
        "venue.write",
        "venue.hours.write",
        "venue.services.write",
        "venue.policies.write",
    ),
    "staff": ("venue.read",),
}


def _det_uuid(label: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, label)


def upgrade() -> None:
    # Minimal business-setup column additions on existing tenancy tables.
    op.add_column(
        "organizations",
        sa.Column(
            "default_language",
            sa.String(length=16),
            server_default=sa.text("'en'"),
            nullable=False,
        ),
    )
    op.add_column(
        "organizations",
        sa.Column(
            "default_currency",
            sa.String(length=3),
            server_default=sa.text("'INR'"),
            nullable=False,
        ),
    )

    op.add_column(
        "brands",
        sa.Column("public_display_name", sa.String(length=160), nullable=True),
    )
    op.add_column(
        "brands",
        sa.Column("website_url", sa.String(length=255), nullable=True),
    )
    op.add_column(
        "brands",
        sa.Column(
            "social_links",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.add_column(
        "brands",
        sa.Column("logo_asset_id", postgresql.UUID(as_uuid=True), nullable=True),
    )

    op.add_column("branches", sa.Column("locality", sa.String(length=120), nullable=True))
    op.add_column("branches", sa.Column("latitude", sa.Float(), nullable=True))
    op.add_column("branches", sa.Column("longitude", sa.Float(), nullable=True))

    # 1. Tenant-scoped storage asset metadata table.
    op.create_table(
        "storage_assets",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("brand_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("purpose", sa.String(length=48), nullable=False),
        sa.Column("storage_backend", sa.String(length=24), nullable=False),
        sa.Column("object_key", sa.String(length=255), nullable=False),
        sa.Column("original_filename", sa.String(length=160), nullable=False),
        sa.Column("content_type", sa.String(length=64), nullable=False),
        sa.Column("byte_size", sa.Integer(), nullable=False),
        sa.Column("sha256_checksum", sa.String(length=64), nullable=False),
        sa.Column(
            "visibility",
            sa.String(length=16),
            server_default=sa.text("'private'"),
            nullable=False,
        ),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_storage_assets"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_storage_assets_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_storage_assets_created_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("object_key", name="uq_storage_assets_object_key"),
        sa.CheckConstraint("byte_size > 0", name="byte_size_pos"),
        sa.CheckConstraint("visibility IN ('private', 'public')", name="visibility_valid"),
    )
    op.create_index(
        "ix_storage_assets_org_purpose",
        "storage_assets",
        ["organization_id", "purpose"],
    )

    op.create_foreign_key(
        "fk_brands_logo_asset_id_storage_assets",
        "brands",
        "storage_assets",
        ["logo_asset_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # 2. Server-authoritative onboarding lifecycle state machine.
    op.create_table(
        "onboarding_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("brand_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "vertical",
            sa.String(length=16),
            server_default=sa.text("'WHITE'"),
            nullable=False,
        ),
        sa.Column(
            "current_step",
            sa.String(length=32),
            server_default=sa.text("'not_started'"),
            nullable=False,
        ),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_onboarding_sessions"),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="fk_onboarding_sessions_user_id_users",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_onboarding_sessions_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("user_id", "idempotency_key", name="uq_onboarding_user_idemp"),
        sa.CheckConstraint(
            "current_step IN ('not_started', 'organization_created', 'brand_configured', "
            "'branch_created', 'venue_configured', 'completed')",
            name="step_valid",
        ),
    )
    op.create_index("ix_onboarding_user_step", "onboarding_sessions", ["user_id", "current_step"])
    op.create_index("ix_onboarding_org", "onboarding_sessions", ["organization_id"])

    # 3. Normalized venue profile & preferences.
    op.create_table(
        "venue_profiles",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("restaurant_category", sa.String(length=80), nullable=False),
        sa.Column(
            "cuisine_categories",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("public_contact_email", sa.String(length=254), nullable=True),
        sa.Column("public_contact_phone", sa.String(length=32), nullable=True),
        sa.Column("website_url", sa.String(length=255), nullable=True),
        sa.Column(
            "branding_preferences",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "locale",
            sa.String(length=16),
            server_default=sa.text("'en-IN'"),
            nullable=False,
        ),
        sa.Column(
            "date_format",
            sa.String(length=24),
            server_default=sa.text("'DD MMM YYYY'"),
            nullable=False,
        ),
        sa.Column(
            "time_format",
            sa.String(length=8),
            server_default=sa.text("'24h'"),
            nullable=False,
        ),
        sa.Column(
            "unit_system",
            sa.String(length=16),
            server_default=sa.text("'metric'"),
            nullable=False,
        ),
        sa.Column(
            "default_settings",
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
        sa.PrimaryKeyConstraint("id", name="pk_venue_profiles"),
        sa.UniqueConstraint("branch_id", name="uq_venue_profiles_branch"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_venue_profiles_branch_org",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("unit_system IN ('metric', 'imperial')", name="unit_system_valid"),
        sa.CheckConstraint("time_format IN ('12h', '24h')", name="time_format_valid"),
    )
    op.create_index("ix_venue_profiles_org", "venue_profiles", ["organization_id"])

    # 4. Normalized weekly operating hours.
    op.create_table(
        "venue_operating_hours",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("day_of_week", sa.Integer(), nullable=False),
        sa.Column(
            "is_closed",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("open_time", sa.Time(), nullable=True),
        sa.Column("close_time", sa.Time(), nullable=True),
        sa.Column(
            "spans_overnight",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "interval_order",
            sa.Integer(),
            server_default=sa.text("0"),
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
        sa.PrimaryKeyConstraint("id", name="pk_venue_operating_hours"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_venue_hours_branch_org",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("day_of_week >= 0 AND day_of_week <= 6", name="day_range"),
        sa.CheckConstraint("interval_order >= 0", name="interval_order_nonneg"),
        sa.CheckConstraint(
            "(is_closed = true AND open_time IS NULL AND close_time IS NULL) "
            "OR (is_closed = false AND open_time IS NOT NULL AND close_time IS NOT NULL)",
            name="closed_times_consistent",
        ),
    )
    op.create_index(
        "ix_venue_hours_branch_day", "venue_operating_hours", ["branch_id", "day_of_week"]
    )

    # 5. Normalized service mode configuration.
    op.create_table(
        "venue_service_modes",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("service_mode", sa.String(length=32), nullable=False),
        sa.Column(
            "enabled",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "availability_status",
            sa.String(length=24),
            server_default=sa.text("'unconfigured'"),
            nullable=False,
        ),
        sa.Column(
            "config",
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
        sa.PrimaryKeyConstraint("id", name="pk_venue_service_modes"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_venue_services_branch_org",
            ondelete="CASCADE",
        ),
        sa.UniqueConstraint("branch_id", "service_mode", name="uq_venue_services_branch_mode"),
        sa.CheckConstraint(
            "service_mode IN ('dine_in', 'takeaway', 'pickup', "
            "'counter_ordering', 'table_service')",
            name="service_mode_valid",
        ),
        sa.CheckConstraint(
            "availability_status IN ('unconfigured', 'configured', 'paused')",
            name="availability_valid",
        ),
    )
    op.create_index(
        "ix_venue_services_org_branch",
        "venue_service_modes",
        ["organization_id", "branch_id"],
    )

    # 6. Versioned auditable venue policies.
    op.create_table(
        "venue_policies",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("policy_type", sa.String(length=32), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "settings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("updated_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_venue_policies"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_venue_policies_branch_org",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by_user_id"],
            ["users.id"],
            name="fk_venue_policies_updated_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("branch_id", "policy_type", "version", name="uq_venue_policy_version"),
        sa.CheckConstraint(
            "policy_type IN ('cancellation', 'service_request', 'guest_access', "
            "'table_sharing', 'tax_reference')",
            name="policy_type_valid",
        ),
        sa.CheckConstraint("version >= 1", name="version_pos"),
    )
    op.create_index(
        "ix_venue_policies_active",
        "venue_policies",
        ["branch_id", "policy_type", "is_active"],
    )

    # Seed new Step 4 permissions and map them to existing system roles.
    permissions_tbl = sa.table(
        "permissions",
        sa.column("id", postgresql.UUID(as_uuid=True)),
        sa.column("code", sa.String),
        sa.column("description", sa.String),
        sa.column("scope_level", sa.String),
    )
    role_perms_tbl = sa.table(
        "role_permissions",
        sa.column("role_id", postgresql.UUID(as_uuid=True)),
        sa.column("permission_id", postgresql.UUID(as_uuid=True)),
    )

    perm_rows = []
    perm_ids: dict[str, uuid.UUID] = {}
    for code, desc, scope in _NEW_PERMISSIONS:
        pid = _det_uuid(f"perm:{code}")
        perm_ids[code] = pid
        perm_rows.append({"id": pid, "code": code, "description": desc, "scope_level": scope})
    op.bulk_insert(permissions_tbl, perm_rows)

    rp_rows = []
    for role_key, codes in _ROLE_GRANTS.items():
        rid = _det_uuid(f"role:{role_key}")
        for code in codes:
            rp_rows.append({"role_id": rid, "permission_id": perm_ids[code]})
    op.bulk_insert(role_perms_tbl, rp_rows)

    # Enable & force RLS on all 6 new tables.
    for tbl in (
        "storage_assets",
        "onboarding_sessions",
        "venue_profiles",
        "venue_operating_hours",
        "venue_service_modes",
        "venue_policies",
    ):
        op.execute(f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE public.{tbl} FORCE ROW LEVEL SECURITY;")

    # onboarding_sessions: strictly owned by current user (or platform admin).
    op.execute(
        """
        CREATE POLICY onboarding_sessions_all_policy ON public.onboarding_sessions
            FOR ALL
            USING (
                public.mysa_current_scope() = 'platform'
                OR user_id = public.mysa_current_user_id()
            )
            WITH CHECK (
                public.mysa_current_scope() = 'platform'
                OR user_id = public.mysa_current_user_id()
            );

        CREATE POLICY storage_assets_select_policy ON public.storage_assets
            FOR SELECT
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() IN ('organization', 'branch')
                    AND organization_id = public.mysa_current_org_id()
                )
            );
        CREATE POLICY storage_assets_modify_policy ON public.storage_assets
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

    for tbl in (
        "venue_profiles",
        "venue_operating_hours",
        "venue_service_modes",
        "venue_policies",
    ):
        op.execute(
            f"""
            CREATE POLICY {tbl}_select_policy ON public.{tbl}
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
            CREATE POLICY {tbl}_modify_policy ON public.{tbl}
                FOR ALL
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
                )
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

    # Atomic self-serve organization + org_owner provisioning function.
    # Caller CANNOT pick a role or target user; always grants ONLY built-in `org_owner`
    # to `public.mysa_current_user_id()` inside one transaction.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.mysa_provision_org_with_owner(
            p_legal_name text,
            p_display_name text,
            p_slug text,
            p_country_code text,
            p_timezone text,
            p_contact_email text,
            p_contact_phone text,
            p_default_language text,
            p_default_currency text
        ) RETURNS uuid
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_catalog
        AS $$
        DECLARE
            v_user_id uuid;
            v_prev_scope text;
            v_org_id uuid;
            v_membership_id uuid;
            v_owner_role_id uuid;
        BEGIN
            v_user_id := public.mysa_current_user_id();
            v_prev_scope := public.mysa_current_scope();
            IF v_user_id IS NULL OR v_prev_scope NOT IN ('auth', 'platform') THEN
                RAISE EXCEPTION 'Authenticated context required for org provisioning.'
                    USING ERRCODE = '42501';
            END IF;

            SELECT id INTO v_owner_role_id
            FROM public.roles
            WHERE key = 'org_owner' AND is_system = true AND organization_id IS NULL
            LIMIT 1;
            IF v_owner_role_id IS NULL THEN
                RAISE EXCEPTION 'Built-in org_owner role is missing.' USING ERRCODE = 'P0001';
            END IF;

            PERFORM set_config('app.scope', 'platform', true);

            INSERT INTO public.organizations (
                id, legal_name, display_name, slug, status,
                country_code, timezone, contact_email, contact_phone,
                default_language, default_currency
            ) VALUES (
                gen_random_uuid(), p_legal_name, p_display_name, p_slug, 'active',
                p_country_code, p_timezone, p_contact_email, p_contact_phone,
                p_default_language, p_default_currency
            ) RETURNING id INTO v_org_id;

            INSERT INTO public.organization_memberships (
                id, user_id, organization_id, status, all_branches, accepted_at
            ) VALUES (
                gen_random_uuid(), v_user_id, v_org_id, 'active', true, now()
            ) RETURNING id INTO v_membership_id;

            INSERT INTO public.membership_roles (
                id, membership_id, organization_id, role_id
            ) VALUES (
                gen_random_uuid(), v_membership_id, v_org_id, v_owner_role_id
            );

            PERFORM set_config('app.scope', v_prev_scope, true);
            RETURN v_org_id;
        EXCEPTION WHEN OTHERS THEN
            PERFORM set_config('app.scope', v_prev_scope, true);
            RAISE;
        END;
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.mysa_provision_org_with_owner("
        "text,text,text,text,text,text,text,text,text) FROM PUBLIC"
    )

    app_role = get_settings().APP_DB_ROLE
    grant_sql = """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '__APP_ROLE__') THEN
                EXECUTE format(
                    'GRANT EXECUTE ON FUNCTION public.mysa_provision_org_with_owner('
                    || 'text,text,text,text,text,text,text,text,text) TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.storage_assets TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.onboarding_sessions TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.venue_profiles TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.venue_operating_hours TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.venue_service_modes TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.venue_policies TO %I',
                    '__APP_ROLE__'
                );
            END IF;
        END
        $$
    """.replace("__APP_ROLE__", app_role)
    op.execute(grant_sql)


def downgrade() -> None:
    op.execute(
        "DROP FUNCTION IF EXISTS public.mysa_provision_org_with_owner("
        "text,text,text,text,text,text,text,text,text)"
    )

    perm_ids = [_det_uuid(f"perm:{code}") for code, _, _ in _NEW_PERMISSIONS]
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "DELETE FROM public.role_permissions WHERE permission_id = ANY(:ids)"
        ),
        {"ids": perm_ids},
    )
    bind.execute(
        sa.text("DELETE FROM public.permissions WHERE id = ANY(:ids)"),
        {"ids": perm_ids},
    )

    op.drop_table("venue_policies")
    op.drop_table("venue_service_modes")
    op.drop_table("venue_operating_hours")
    op.drop_table("venue_profiles")
    op.drop_table("onboarding_sessions")
    op.drop_constraint("fk_brands_logo_asset_id_storage_assets", "brands", type_="foreignkey")
    op.drop_table("storage_assets")

    op.drop_column("branches", "longitude")
    op.drop_column("branches", "latitude")
    op.drop_column("branches", "locality")
    op.drop_column("brands", "logo_asset_id")
    op.drop_column("brands", "social_links")
    op.drop_column("brands", "website_url")
    op.drop_column("brands", "public_display_name")
    op.drop_column("organizations", "default_currency")
    op.drop_column("organizations", "default_language")
