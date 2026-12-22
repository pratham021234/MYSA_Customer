"""Create WHITE dining_tables, qr_identities, guest_sessions, RLS, perms & QR resolver.

Revision ID: 0006_white_qr_tables_sessions
Revises: 0005_white_menu_catalog
Create Date: 2026-12-22
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op
from app.core.config import get_settings

revision: str = "0006_white_qr_tables_sessions"
down_revision: str | None = "0005_white_menu_catalog"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_NAMESPACE = uuid.UUID("7f9d3b8a-4e2c-41a6-9c1d-2b5e8f0a3c4d")

_QR_PERMISSIONS: tuple[tuple[str, str, str], ...] = (
    ("table.read", "View dining tables within authorized branch scope", "branch"),
    ("table.create", "Create dining tables within a branch", "branch"),
    ("table.update", "Update dining table labels and metadata", "branch"),
    ("table.deactivate", "Deactivate or archive dining tables", "branch"),
    ("qr.read", "View QR identity metadata and scan status", "branch"),
    ("qr.create", "Generate branch and table QR credentials", "branch"),
    ("qr.revoke", "Revoke active QR credentials", "branch"),
    ("qr.rotate", "Rotate QR credentials atomically", "branch"),
)

_ALL_QR_PERMS = tuple(code for code, _, _ in _QR_PERMISSIONS)

_ROLE_GRANTS: dict[str, tuple[str, ...]] = {
    "platform_admin": _ALL_QR_PERMS,
    "org_owner": _ALL_QR_PERMS,
    "org_admin": _ALL_QR_PERMS,
    "brand_manager": _ALL_QR_PERMS,
    "branch_manager": ("table.read", "qr.read"),
    "staff": ("table.read",),
}


def _det_uuid(label: str) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, label)


def upgrade() -> None:
    op.create_table(
        "dining_tables",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("table_code", sa.String(length=32), nullable=False),
        sa.Column("label", sa.String(length=80), nullable=False),
        sa.Column("area_section", sa.String(length=80), nullable=True),
        sa.Column("capacity", sa.Integer(), nullable=True),
        sa.Column(
            "display_order",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'active'"),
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
        sa.PrimaryKeyConstraint("id", name="pk_dining_tables"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_dining_tables_branch_org",
            ondelete="RESTRICT",
        ),
        sa.UniqueConstraint("branch_id", "table_code", name="uq_dining_tables_branch_code"),
        sa.UniqueConstraint(
            "id", "organization_id", "branch_id", name="uq_dining_tables_id_org_br"
        ),
        sa.CheckConstraint("table_code ~ '^[a-zA-Z0-9][a-zA-Z0-9_-]*$'", name="code_format"),
        sa.CheckConstraint("status IN ('active', 'inactive', 'archived')", name="status_valid"),
        sa.CheckConstraint(
            "capacity IS NULL OR (capacity >= 1 AND capacity <= 100)", name="cap_range"
        ),
        sa.CheckConstraint("display_order >= 0", name="display_order_nonneg"),
        sa.CheckConstraint("char_length(btrim(label)) > 0", name="label_nonempty"),
        sa.CheckConstraint(
            "(status = 'archived') = (archived_at IS NOT NULL)",
            name="archived_consistent",
        ),
    )
    op.create_index(
        "ix_dining_tables_org_branch_status",
        "dining_tables",
        ["organization_id", "branch_id", "status"],
    )

    op.create_table(
        "qr_identities",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("table_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("target_type", sa.String(length=16), nullable=False),
        sa.Column("label", sa.String(length=120), nullable=True),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("token_prefix", sa.String(length=12), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("rotated_from_qr_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("last_scanned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "scan_count",
            sa.Integer(),
            server_default=sa.text("0"),
            nullable=False,
        ),
        sa.Column("created_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("revoked_by_user_id", postgresql.UUID(as_uuid=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id", name="pk_qr_identities"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_qr_identities_branch_org",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["table_id", "organization_id", "branch_id"],
            [
                "dining_tables.id",
                "dining_tables.organization_id",
                "dining_tables.branch_id",
            ],
            name="fk_qr_identities_table_org_branch",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["rotated_from_qr_id"],
            ["qr_identities.id"],
            name="fk_qr_identities_rotated_from_qr_id_qr_identities",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"],
            ["users.id"],
            name="fk_qr_identities_created_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["revoked_by_user_id"],
            ["users.id"],
            name="fk_qr_identities_revoked_by_user_id_users",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("token_hash", name="uq_qr_identities_token_hash"),
        sa.UniqueConstraint(
            "id", "organization_id", "branch_id", name="uq_qr_identities_id_org_br"
        ),
        sa.CheckConstraint("target_type IN ('branch', 'table')", name="target_type_valid"),
        sa.CheckConstraint("status IN ('active', 'inactive', 'revoked')", name="status_valid"),
        sa.CheckConstraint(
            "(target_type = 'branch' AND table_id IS NULL) "
            "OR (target_type = 'table' AND table_id IS NOT NULL)",
            name="target_consistent",
        ),
        sa.CheckConstraint(
            "(status = 'revoked') = (revoked_at IS NOT NULL)",
            name="revoked_consistent",
        ),
        sa.CheckConstraint("char_length(token_hash) = 64", name="token_hash_sha256"),
        sa.CheckConstraint("scan_count >= 0", name="scan_count_nonneg"),
    )
    op.create_index(
        "ix_qr_identities_org_branch_status",
        "qr_identities",
        ["organization_id", "branch_id", "status"],
    )
    op.create_index("ix_qr_identities_table", "qr_identities", ["table_id"])

    op.create_table(
        "guest_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("organization_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("branch_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("table_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("qr_identity_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("public_reference", sa.String(length=48), nullable=False),
        sa.Column("session_token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "status",
            sa.String(length=24),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column("resolved_menu_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("resolved_menu_version_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "last_seen_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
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
        sa.PrimaryKeyConstraint("id", name="pk_guest_sessions"),
        sa.ForeignKeyConstraint(
            ["branch_id", "organization_id"],
            ["branches.id", "branches.organization_id"],
            name="fk_guest_sessions_branch_org",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["qr_identity_id", "organization_id", "branch_id"],
            [
                "qr_identities.id",
                "qr_identities.organization_id",
                "qr_identities.branch_id",
            ],
            name="fk_guest_sessions_qr_org_branch",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["table_id", "organization_id", "branch_id"],
            [
                "dining_tables.id",
                "dining_tables.organization_id",
                "dining_tables.branch_id",
            ],
            name="fk_guest_sessions_table_org_branch",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["resolved_menu_id"],
            ["menus.id"],
            name="fk_guest_sessions_resolved_menu_id_menus",
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["resolved_menu_version_id"],
            ["menu_versions.id"],
            name="fk_guest_sessions_resolved_menu_version_id_menu_versions",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("session_token_hash", name="uq_guest_sessions_token_hash"),
        sa.UniqueConstraint("public_reference", name="uq_guest_sessions_public_ref"),
        sa.CheckConstraint("status IN ('active', 'expired', 'revoked')", name="status_valid"),
        sa.CheckConstraint("char_length(session_token_hash) = 64", name="token_hash_sha256"),
        sa.CheckConstraint(
            "(status = 'revoked') = (revoked_at IS NOT NULL)",
            name="revoked_consistent",
        ),
    )
    op.create_index(
        "ix_guest_sessions_org_branch_status",
        "guest_sessions",
        ["organization_id", "branch_id", "status"],
    )
    op.create_index("ix_guest_sessions_qr", "guest_sessions", ["qr_identity_id"])

    # Seed granular table & QR permissions.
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
    perm_ids: dict[str, uuid.UUID] = {}
    perm_rows = []
    for code, desc, scope in _QR_PERMISSIONS:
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

    # Enable & FORCE RLS on all 3 new tables.
    for tbl in ("dining_tables", "qr_identities", "guest_sessions"):
        op.execute(f"ALTER TABLE public.{tbl} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE public.{tbl} FORCE ROW LEVEL SECURITY;")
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

    # Narrow SECURITY DEFINER function for public QR resolution by SHA-256 token hash.
    # Threat model:
    # - Accepts only a 64-char lowercase hex SHA-256 hash; rejects malformed inputs.
    # - Zero dynamic SQL; fixed search_path = pg_catalog, public.
    # - Returns at most ONE row with minimal public venue/table metadata (no user/secret data).
    # - Restores caller's previous app.scope GUC before returning or on error.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.mysa_resolve_qr_by_hash(p_token_hash text)
        RETURNS TABLE (
            qr_id uuid,
            organization_id uuid,
            branch_id uuid,
            table_id uuid,
            target_type text,
            qr_status text,
            qr_expires_at timestamptz,
            table_status text,
            table_label text,
            table_area_section text,
            branch_status text,
            branch_name text,
            branch_city text,
            branch_state_region text,
            branch_timezone text,
            branch_currency_code text,
            org_status text,
            org_display_name text,
            brand_name text,
            brand_public_display_name text
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            v_prev_scope text;
        BEGIN
            IF p_token_hash IS NULL OR p_token_hash !~ '^[0-9a-f]{64}$' THEN
                RETURN;
            END IF;

            v_prev_scope := current_setting('app.scope', true);
            PERFORM set_config('app.scope', 'platform', true);

            RETURN QUERY
            SELECT
                q.id,
                q.organization_id,
                q.branch_id,
                q.table_id,
                q.target_type::text,
                q.status::text,
                q.expires_at,
                t.status::text,
                t.label::text,
                t.area_section::text,
                b.status::text,
                b.name::text,
                b.city::text,
                b.state_region::text,
                b.timezone::text,
                b.currency_code::text,
                o.status::text,
                o.display_name::text,
                br.name::text,
                br.public_display_name::text
            FROM public.qr_identities q
            JOIN public.branches b
              ON b.id = q.branch_id AND b.organization_id = q.organization_id
            JOIN public.brands br
              ON br.id = b.brand_id AND br.organization_id = b.organization_id
            JOIN public.organizations o
              ON o.id = q.organization_id
            LEFT JOIN public.dining_tables t
              ON t.id = q.table_id
             AND t.organization_id = q.organization_id
             AND t.branch_id = q.branch_id
            WHERE q.token_hash = p_token_hash
            LIMIT 1;

            PERFORM set_config('app.scope', COALESCE(v_prev_scope, ''), true);
        EXCEPTION WHEN OTHERS THEN
            PERFORM set_config('app.scope', COALESCE(v_prev_scope, ''), true);
            RAISE;
        END;
        $$
        """
    )
    op.execute("REVOKE ALL ON FUNCTION public.mysa_resolve_qr_by_hash(text) FROM PUBLIC")

    # Narrow SECURITY DEFINER function for cookie-authenticated guest session lookup.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION public.mysa_lookup_guest_session_by_hash(p_session_hash text)
        RETURNS TABLE (
            session_id uuid,
            organization_id uuid,
            branch_id uuid,
            table_id uuid,
            qr_identity_id uuid,
            public_reference text,
            status text,
            expires_at timestamptz,
            resolved_menu_id uuid,
            resolved_menu_version_id uuid
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = pg_catalog, public
        AS $$
        DECLARE
            v_prev_scope text;
        BEGIN
            IF p_session_hash IS NULL OR p_session_hash !~ '^[0-9a-f]{64}$' THEN
                RETURN;
            END IF;

            v_prev_scope := current_setting('app.scope', true);
            PERFORM set_config('app.scope', 'platform', true);

            RETURN QUERY
            SELECT
                s.id,
                s.organization_id,
                s.branch_id,
                s.table_id,
                s.qr_identity_id,
                s.public_reference::text,
                s.status::text,
                s.expires_at,
                s.resolved_menu_id,
                s.resolved_menu_version_id
            FROM public.guest_sessions s
            WHERE s.session_token_hash = p_session_hash
            LIMIT 1;

            PERFORM set_config('app.scope', COALESCE(v_prev_scope, ''), true);
        EXCEPTION WHEN OTHERS THEN
            PERFORM set_config('app.scope', COALESCE(v_prev_scope, ''), true);
            RAISE;
        END;
        $$
        """
    )
    op.execute(
        "REVOKE ALL ON FUNCTION public.mysa_lookup_guest_session_by_hash(text) FROM PUBLIC"
    )

    app_role = get_settings().APP_DB_ROLE
    grant_sql = """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '__APP_ROLE__') THEN
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.dining_tables TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.qr_identities TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT SELECT, INSERT, UPDATE, DELETE ON public.guest_sessions TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT EXECUTE ON FUNCTION public.mysa_resolve_qr_by_hash(text) TO %I',
                    '__APP_ROLE__'
                );
                EXECUTE format(
                    'GRANT EXECUTE ON FUNCTION '
                    || 'public.mysa_lookup_guest_session_by_hash(text) TO %I',
                    '__APP_ROLE__'
                );
            END IF;
        END
        $$
    """.replace("__APP_ROLE__", app_role)
    op.execute(grant_sql)


def downgrade() -> None:
    perm_ids = [_det_uuid(f"perm:{code}") for code, _, _ in _QR_PERMISSIONS]
    bind = op.get_bind()
    bind.execute(
        sa.text("DELETE FROM public.role_permissions WHERE permission_id = ANY(:ids)"),
        {"ids": perm_ids},
    )
    bind.execute(
        sa.text("DELETE FROM public.permissions WHERE id = ANY(:ids)"),
        {"ids": perm_ids},
    )

    op.execute("DROP FUNCTION IF EXISTS public.mysa_lookup_guest_session_by_hash(text);")
    op.execute("DROP FUNCTION IF EXISTS public.mysa_resolve_qr_by_hash(text);")
    op.drop_table("guest_sessions")
    op.drop_table("qr_identities")
    op.drop_table("dining_tables")
