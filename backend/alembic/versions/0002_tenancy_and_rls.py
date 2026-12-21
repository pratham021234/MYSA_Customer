"""Create organizations, brands, branches, audit_events, and PostgreSQL RLS policies.

Establishes:
1. Organizational hierarchy tables with composite FK invariant preventing a Branch
   from referencing a Brand owned by another Organization.
2. Append-only audit_events table for transactional mutation tracking.
3. Fail-closed PostgreSQL helper functions (mysa_current_scope, mysa_current_org_id,
   mysa_current_branch_id) reading transaction-local GUCs.
4. ENABLE + FORCE ROW LEVEL SECURITY and least-privilege grants to APP_DB_ROLE
   (default: mysa_app) when that role exists.

Revision ID: 0002_tenancy_and_rls
Revises: 0001_initial_foundation
Create Date: 2026-12-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import get_settings

revision: str = "0002_tenancy_and_rls"
down_revision: str | None = "0001_initial_foundation"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "organizations",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("legal_name", sa.String(length=200), nullable=False),
        sa.Column("display_name", sa.String(length=160), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column("country_code", sa.String(length=2), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("contact_email", sa.String(length=254), nullable=True),
        sa.Column("contact_phone", sa.String(length=32), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_organizations"),
        sa.UniqueConstraint("slug", name="uq_organizations_slug"),
        sa.CheckConstraint(
            "slug ~ '^[a-z0-9]+(?:-[a-z0-9]+)*$'",
            name="ck_organizations_slug_format",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'suspended', 'archived')",
            name="ck_organizations_status_valid",
        ),
        sa.CheckConstraint(
            "country_code ~ '^[A-Z]{2}$'",
            name="ck_organizations_country_code_iso2",
        ),
        sa.CheckConstraint(
            "char_length(btrim(legal_name)) > 0",
            name="ck_organizations_legal_name_nonempty",
        ),
        sa.CheckConstraint(
            "char_length(btrim(display_name)) > 0",
            name="ck_organizations_display_name_nonempty",
        ),
        sa.CheckConstraint(
            "char_length(btrim(timezone)) > 0",
            name="ck_organizations_timezone_nonempty",
        ),
        sa.CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="ck_organizations_archived_at_consistent",
        ),
    )
    op.create_index("ix_organizations_status", "organizations", ["status"])

    op.create_table(
        "brands",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column(
            "branding_settings",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_brands"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_brands_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("organization_id", "slug", name="uq_brands_org_slug"),
        sa.UniqueConstraint("id", "organization_id", name="uq_brands_id_org"),
        sa.CheckConstraint(
            "slug ~ '^[a-z0-9]+(?:-[a-z0-9]+)*$'",
            name="ck_brands_slug_format",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'inactive', 'archived')",
            name="ck_brands_status_valid",
        ),
        sa.CheckConstraint(
            "char_length(btrim(name)) > 0",
            name="ck_brands_name_nonempty",
        ),
        sa.CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="ck_brands_archived_at_consistent",
        ),
    )
    op.create_index("ix_brands_org_status", "brands", ["organization_id", "status"])

    op.create_table(
        "branches",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("brand_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.String(length=160), nullable=False),
        sa.Column("branch_code", sa.String(length=64), nullable=False),
        sa.Column("address_line_1", sa.String(length=255), nullable=False),
        sa.Column("address_line_2", sa.String(length=255), nullable=True),
        sa.Column("city", sa.String(length=120), nullable=False),
        sa.Column("state_region", sa.String(length=120), nullable=False),
        sa.Column("postal_code", sa.String(length=24), nullable=False),
        sa.Column("country_code", sa.String(length=2), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("tax_registration_number", sa.String(length=64), nullable=True),
        sa.Column("business_registration_number", sa.String(length=64), nullable=True),
        sa.Column("contact_email", sa.String(length=254), nullable=True),
        sa.Column("contact_phone", sa.String(length=32), nullable=True),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'onboarding'"),
            nullable=False,
        ),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_branches"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_branches_organization_id_organizations",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["brand_id", "organization_id"],
            ["brands.id", "brands.organization_id"],
            name="fk_branches_brand_org_brands_id_org",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("organization_id", "branch_code", name="uq_branches_org_code"),
        sa.CheckConstraint(
            "branch_code ~ '^[a-z0-9]+(?:-[a-z0-9]+)*$'",
            name="ck_branches_branch_code_format",
        ),
        sa.CheckConstraint(
            "status IN ('onboarding', 'active', 'temporarily_closed', 'closed', 'archived')",
            name="ck_branches_status_valid",
        ),
        sa.CheckConstraint(
            "country_code ~ '^[A-Z]{2}$'",
            name="ck_branches_country_code_iso2",
        ),
        sa.CheckConstraint(
            "currency_code ~ '^[A-Z]{3}$'",
            name="ck_branches_currency_code_iso3",
        ),
        sa.CheckConstraint(
            "char_length(btrim(name)) > 0",
            name="ck_branches_name_nonempty",
        ),
        sa.CheckConstraint(
            "char_length(btrim(timezone)) > 0",
            name="ck_branches_timezone_nonempty",
        ),
        sa.CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="ck_branches_archived_at_consistent",
        ),
    )
    op.create_index("ix_branches_org_brand", "branches", ["organization_id", "brand_id"])
    op.create_index("ix_branches_org_status", "branches", ["organization_id", "status"])

    op.create_table(
        "audit_events",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("actor_type", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.String(length=128), nullable=True),
        sa.Column("action", sa.String(length=80), nullable=False),
        sa.Column("entity_type", sa.String(length=64), nullable=False),
        sa.Column("entity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("request_id", sa.String(length=128), nullable=True),
        sa.Column(
            "metadata",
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
        sa.PrimaryKeyConstraint("id", name="pk_audit_events"),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="fk_audit_events_organization_id_organizations",
            ondelete="RESTRICT",
        ),
    )
    op.create_index(
        "ix_audit_events_org_created",
        "audit_events",
        ["organization_id", "created_at"],
    )
    op.create_index("ix_audit_events_entity", "audit_events", ["entity_type", "entity_id"])

    # Fail-closed transaction-local tenant context helper functions
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.mysa_current_scope()
        RETURNS text
        LANGUAGE sql
        STABLE
        AS $$
            SELECT COALESCE(NULLIF(current_setting('app.scope', true), ''), 'none');
        $$;

        CREATE OR REPLACE FUNCTION public.mysa_current_org_id()
        RETURNS uuid
        LANGUAGE plpgsql
        STABLE
        AS $$
        BEGIN
            RETURN NULLIF(current_setting('app.organization_id', true), '')::uuid;
        EXCEPTION WHEN invalid_text_representation THEN
            RETURN NULL;
        END;
        $$;

        CREATE OR REPLACE FUNCTION public.mysa_current_branch_id()
        RETURNS uuid
        LANGUAGE plpgsql
        STABLE
        AS $$
        BEGIN
            RETURN NULLIF(current_setting('app.branch_id', true), '')::uuid;
        EXCEPTION WHEN invalid_text_representation THEN
            RETURN NULL;
        END;
        $$;
        """
    )

    # Enable AND force RLS on all tenant-bearing tables so even table owners
    # must supply explicit transaction-local tenant context during queries.
    for table_name in ("organizations", "brands", "branches", "audit_events"):
        op.execute(f"ALTER TABLE public.{table_name} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE public.{table_name} FORCE ROW LEVEL SECURITY;")

    # organizations policies
    op.execute(
        """
        CREATE POLICY organizations_select_policy ON public.organizations
            FOR SELECT
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() IN ('organization', 'branch')
                    AND id = public.mysa_current_org_id()
                )
            );

        CREATE POLICY organizations_insert_policy ON public.organizations
            FOR INSERT
            WITH CHECK (public.mysa_current_scope() = 'platform');

        CREATE POLICY organizations_update_policy ON public.organizations
            FOR UPDATE
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND id = public.mysa_current_org_id()
                )
            )
            WITH CHECK (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND id = public.mysa_current_org_id()
                )
            );

        CREATE POLICY organizations_delete_policy ON public.organizations
            FOR DELETE
            USING (public.mysa_current_scope() = 'platform');
        """
    )

    # brands policies
    op.execute(
        """
        CREATE POLICY brands_select_policy ON public.brands
            FOR SELECT
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() IN ('organization', 'branch')
                    AND organization_id = public.mysa_current_org_id()
                )
            );

        CREATE POLICY brands_insert_policy ON public.brands
            FOR INSERT
            WITH CHECK (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
            );

        CREATE POLICY brands_update_policy ON public.brands
            FOR UPDATE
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

        CREATE POLICY brands_delete_policy ON public.brands
            FOR DELETE
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
            );
        """
    )

    # branches policies
    op.execute(
        """
        CREATE POLICY branches_select_policy ON public.branches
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
                    AND id = public.mysa_current_branch_id()
                )
            );

        CREATE POLICY branches_insert_policy ON public.branches
            FOR INSERT
            WITH CHECK (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
            );

        CREATE POLICY branches_update_policy ON public.branches
            FOR UPDATE
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
                OR (
                    public.mysa_current_scope() = 'branch'
                    AND organization_id = public.mysa_current_org_id()
                    AND id = public.mysa_current_branch_id()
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
                    AND id = public.mysa_current_branch_id()
                )
            );

        CREATE POLICY branches_delete_policy ON public.branches
            FOR DELETE
            USING (
                public.mysa_current_scope() = 'platform'
                OR (
                    public.mysa_current_scope() = 'organization'
                    AND organization_id = public.mysa_current_org_id()
                )
            );
        """
    )

    # audit_events policies (append-only: SELECT and INSERT only)
    op.execute(
        """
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

    # Grant least-privilege DML access to the non-owner runtime role when present.
    # Settings.APP_DB_ROLE is strictly validated as ^[a-z_][a-z0-9_]{0,62}$.
    app_role = get_settings().APP_DB_ROLE
    grant_sql = """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '__APP_ROLE__') THEN
                EXECUTE format(
                    'GRANT EXECUTE ON FUNCTION public.mysa_current_scope() TO %I', '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT EXECUTE ON FUNCTION public.mysa_current_org_id() TO %I', '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT EXECUTE ON FUNCTION public.mysa_current_branch_id() TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.organizations TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.brands TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.branches TO %I',
                    '__APP_ROLE__'
                );
                -- Audit log is strictly append-only for the application runtime role.
                EXECUTE format(
                    'GRANT SELECT, INSERT ON public.audit_events TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'REVOKE UPDATE, DELETE, TRUNCATE ON public.audit_events FROM %I',
                    '__APP_ROLE__'
                );
            END IF;
        END
        $$
    """.replace("__APP_ROLE__", app_role)
    op.execute(grant_sql)


def downgrade() -> None:
    for policy_sql in (
        "DROP POLICY IF EXISTS audit_events_insert_policy ON public.audit_events;",
        "DROP POLICY IF EXISTS audit_events_select_policy ON public.audit_events;",
        "DROP POLICY IF EXISTS branches_delete_policy ON public.branches;",
        "DROP POLICY IF EXISTS branches_update_policy ON public.branches;",
        "DROP POLICY IF EXISTS branches_insert_policy ON public.branches;",
        "DROP POLICY IF EXISTS branches_select_policy ON public.branches;",
        "DROP POLICY IF EXISTS brands_delete_policy ON public.brands;",
        "DROP POLICY IF EXISTS brands_update_policy ON public.brands;",
        "DROP POLICY IF EXISTS brands_insert_policy ON public.brands;",
        "DROP POLICY IF EXISTS brands_select_policy ON public.brands;",
        "DROP POLICY IF EXISTS organizations_delete_policy ON public.organizations;",
        "DROP POLICY IF EXISTS organizations_update_policy ON public.organizations;",
        "DROP POLICY IF EXISTS organizations_insert_policy ON public.organizations;",
        "DROP POLICY IF EXISTS organizations_select_policy ON public.organizations;",
    ):
        op.execute(policy_sql)

    op.drop_index("ix_audit_events_entity", table_name="audit_events")
    op.drop_index("ix_audit_events_org_created", table_name="audit_events")
    op.drop_table("audit_events")

    op.drop_index("ix_branches_org_status", table_name="branches")
    op.drop_index("ix_branches_org_brand", table_name="branches")
    op.drop_table("branches")

    op.drop_index("ix_brands_org_status", table_name="brands")
    op.drop_table("brands")

    op.drop_index("ix_organizations_status", table_name="organizations")
    op.drop_table("organizations")

    op.execute("DROP FUNCTION IF EXISTS public.mysa_current_branch_id();")
    op.execute("DROP FUNCTION IF EXISTS public.mysa_current_org_id();")
    op.execute("DROP FUNCTION IF EXISTS public.mysa_current_scope();")
