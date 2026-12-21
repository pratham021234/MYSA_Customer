"""Live PostgreSQL integration tests for tenancy invariants, RLS, and pool safety.

Requires:
  TEST_DATABASE_URL           — non-owner runtime role URL (e.g. mysa_app)
  TEST_MIGRATION_DATABASE_URL — optional owner role URL for role-privilege assertions

Run with:
  pytest -m integration
"""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import sessionmaker

from app.core.exceptions import ConflictError, NotFoundError
from app.core.tenant import TenantContext, apply_tenant_context
from app.models.audit import AuditEvent
from app.models.organization import Branch, Brand, Organization
from app.schemas.organization import (
    BranchCreate,
    BrandCreate,
    OrganizationCreate,
    OrganizationUpdate,
)
from app.services.organization import OrganizationService


def _get_app_db_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL (non-owner mysa_app role) to run live RLS/DB tests.")
    return url


def _make_slug(prefix: str) -> str:
    return f"{prefix}-{uuid.uuid4().hex[:8]}"


@pytest.mark.integration
def test_app_role_cannot_bypass_rls_or_alter_audit() -> None:
    app_engine = create_engine(_get_app_db_url(), future=True)
    try:
        with app_engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole
                    FROM pg_roles
                    WHERE rolname = current_user
                    """
                )
            ).one()
            assert row.rolsuper is False, "Application DB role must NOT be superuser."
            assert row.rolbypassrls is False, "Application DB role must NOT have BYPASSRLS."
            assert row.rolcreatedb is False, "Application DB role must NOT have CREATEDB."
            assert row.rolcreaterole is False, "Application DB role must NOT have CREATEROLE."

            protected = ("organizations", "brands", "branches", "audit_events")
            table_rows = conn.execute(
                text(
                    """
                    SELECT
                        c.relname,
                        pg_get_userbyid(c.relowner) AS owner_name,
                        c.relrowsecurity,
                        c.relforcerowsecurity,
                        current_user AS runtime_user
                    FROM pg_class c
                    JOIN pg_namespace n ON n.oid = c.relnamespace
                    WHERE n.nspname = 'public' AND c.relname = ANY(:tables)
                    """
                ),
                {"tables": list(protected)},
            ).all()
            found = {r.relname for r in table_rows}
            assert found == set(protected), f"Missing protected tables: {set(protected) - found}"
            for table in table_rows:
                assert table.owner_name != table.runtime_user, (
                    f"Runtime role must NOT own table {table.relname}."
                )
                assert table.relrowsecurity is True, f"RLS not enabled on {table.relname}."
                assert table.relforcerowsecurity is True, (
                    f"FORCE RLS not active on {table.relname}."
                )
    finally:
        app_engine.dispose()


@pytest.mark.integration
def test_tenancy_constraints_rls_isolation_and_pool_non_leakage() -> None:
    # Single pooled connection forces real connection reuse across tenants!
    engine = create_engine(_get_app_db_url(), pool_size=1, max_overflow=0, future=True)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    platform_ctx = TenantContext.for_platform(actor_type="service", actor_id="integration-test")
    slug_a = _make_slug("org-a")
    slug_b = _make_slug("org-b")

    try:
        # 1. Create Org A, Brand A, Branch A1, Branch A2 and Org B, Brand B via platform context.
        with SessionLocal() as session:
            svc = OrganizationService(session)
            org_a = svc.create_organization(
                context=platform_ctx,
                payload=OrganizationCreate(
                    legal_name="Integration Org A",
                    display_name="Org A",
                    slug=slug_a,
                    country_code="IN",
                    timezone="Asia/Kolkata",
                ),
            )
            org_b = svc.create_organization(
                context=platform_ctx,
                payload=OrganizationCreate(
                    legal_name="Integration Org B",
                    display_name="Org B",
                    slug=slug_b,
                    country_code="IN",
                    timezone="Asia/Kolkata",
                ),
            )
            brand_a = svc.create_brand(
                context=platform_ctx,
                organization_id=org_a.id,
                payload=BrandCreate(name="Brand A", slug=_make_slug("brand-a")),
            )
            brand_b = svc.create_brand(
                context=platform_ctx,
                organization_id=org_b.id,
                payload=BrandCreate(name="Brand B", slug=_make_slug("brand-b")),
            )
            branch_a1 = svc.create_branch(
                context=platform_ctx,
                organization_id=org_a.id,
                brand_id=brand_a.id,
                payload=BranchCreate(
                    name="Branch A1",
                    branch_code=_make_slug("br-a1"),
                    address_line_1="1 Test Road",
                    city="Mumbai",
                    state_region="MH",
                    postal_code="400001",
                    country_code="IN",
                    timezone="Asia/Kolkata",
                    currency_code="INR",
                ),
            )
            branch_a2 = svc.create_branch(
                context=platform_ctx,
                organization_id=org_a.id,
                brand_id=brand_a.id,
                payload=BranchCreate(
                    name="Branch A2",
                    branch_code=_make_slug("br-a2"),
                    address_line_1="2 Test Road",
                    city="Delhi",
                    state_region="DL",
                    postal_code="110001",
                    country_code="IN",
                    timezone="Asia/Kolkata",
                    currency_code="INR",
                ),
            )

        # 2. Duplicate organization slug rejected.
        with SessionLocal() as session:
            svc = OrganizationService(session)
            with pytest.raises(ConflictError):
                svc.create_organization(
                    context=platform_ctx,
                    payload=OrganizationCreate(
                        legal_name="Dup Org",
                        display_name="Dup Org",
                        slug=slug_a,
                        country_code="IN",
                        timezone="Asia/Kolkata",
                    ),
                )

        # 3. Cross-organization Branch -> Brand FK rejected at DB engine level.
        with SessionLocal() as session:
            apply_tenant_context(session, platform_ctx)
            bad_branch = Branch(
                organization_id=org_a.id,
                brand_id=brand_b.id,  # belongs to Org B!
                name="Cross Org Branch",
                branch_code=_make_slug("bad-br"),
                address_line_1="99 Bad St",
                city="Mumbai",
                state_region="MH",
                postal_code="400001",
                country_code="IN",
                timezone="Asia/Kolkata",
                currency_code="INR",
            )
            session.add(bad_branch)
            with pytest.raises(IntegrityError):
                session.flush()
            session.rollback()

        # 4. Cross-organization Brand access via service returns NotFoundError (RLS hides it).
        with SessionLocal() as session:
            svc = OrganizationService(session)
            with pytest.raises(NotFoundError):
                svc.get_brand(
                    context=platform_ctx,
                    organization_id=org_a.id,
                    brand_id=brand_b.id,
                )

        # 5. Missing tenant context returns 0 rows (fail-closed) on the SAME pooled connection!
        with SessionLocal() as session:
            assert session.execute(select(Organization)).scalars().all() == []
            assert session.execute(select(Brand)).scalars().all() == []
            assert session.execute(select(Branch)).scalars().all() == []
            assert session.execute(select(AuditEvent)).scalars().all() == []

        # 6. Malformed UUID in app.organization_id fails closed without raising.
        with SessionLocal() as session:
            session.execute(
                text(
                    "SELECT set_config('app.scope', 'organization', true), "
                    "set_config('app.organization_id', 'not-a-uuid', true)"
                )
            )
            assert session.execute(select(Organization)).scalars().all() == []

        # 7. Org A context cannot read, update, or delete Org B records.
        with SessionLocal() as session:
            apply_tenant_context(session, TenantContext.for_organization(org_a.id))
            visible_orgs = {o.id for o in session.execute(select(Organization)).scalars().all()}
            assert visible_orgs == {org_a.id}
            visible_brands = {b.id for b in session.execute(select(Brand)).scalars().all()}
            assert visible_brands == {brand_a.id}

            upd_result = session.execute(
                text("UPDATE organizations SET display_name = 'Hacked' WHERE id = :oid"),
                {"oid": org_b.id},
            )
            assert upd_result.rowcount == 0
            del_result = session.execute(
                text("DELETE FROM brands WHERE id = :bid"),
                {"bid": brand_b.id},
            )
            assert del_result.rowcount == 0
            session.rollback()

        # 8. Branch A1 context can see only Branch A1, NOT Branch A2 in the same Org!
        with SessionLocal() as session:
            apply_tenant_context(
                session,
                TenantContext.for_branch(org_a.id, branch_a1.id),
            )
            visible_branches = {b.id for b in session.execute(select(Branch)).scalars().all()}
            assert visible_branches == {branch_a1.id}
            assert branch_a2.id not in visible_branches
            upd_a2 = session.execute(
                text("UPDATE branches SET name = 'CrossBranch' WHERE id = :bid"),
                {"bid": branch_a2.id},
            )
            assert upd_a2.rowcount == 0
            session.rollback()

        # 9. Connection pool non-leakage check across commit AND rollback on same physical PID:
        with SessionLocal() as session:
            pid_1 = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
            apply_tenant_context(session, TenantContext.for_organization(org_a.id))
            assert len(session.execute(select(Organization)).scalars().all()) == 1
            session.commit()

        with SessionLocal() as session:
            pid_2 = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
            assert pid_2 == pid_1, "Expected pool_size=1 to reuse the same physical connection."
            # No context set on reused pooled connection after COMMIT -> MUST see 0 rows!
            assert session.execute(select(Organization)).scalars().all() == []
            apply_tenant_context(session, TenantContext.for_organization(org_b.id))
            visible_orgs = {o.id for o in session.execute(select(Organization)).scalars().all()}
            assert visible_orgs == {org_b.id}
            session.rollback()

        with SessionLocal() as session:
            pid_3 = session.execute(text("SELECT pg_backend_pid()")).scalar_one()
            assert pid_3 == pid_1, "Expected pool_size=1 to reuse the same physical connection."
            # No context set on reused pooled connection after ROLLBACK -> MUST see 0 rows!
            assert session.execute(select(Organization)).scalars().all() == []
            apply_tenant_context(session, TenantContext.for_organization(org_a.id))
            visible_orgs = {o.id for o in session.execute(select(Organization)).scalars().all()}
            assert visible_orgs == {org_a.id}
            session.commit()

        # 10. Audit events recorded and strictly append-only (no UPDATE or DELETE) for mysa_app.
        with SessionLocal() as session:
            svc = OrganizationService(session)
            svc.update_organization(
                context=platform_ctx,
                organization_id=org_a.id,
                payload=OrganizationUpdate(status="suspended"),
            )
            apply_tenant_context(session, TenantContext.for_organization(org_a.id))
            events = session.execute(
                select(AuditEvent).where(AuditEvent.entity_id == org_a.id)
            ).scalars().all()
            actions = {e.action for e in events}
            assert "organization.created" in actions
            assert "organization.status_changed" in actions
            with pytest.raises(ProgrammingError), session.begin_nested():
                session.execute(
                    text("UPDATE audit_events SET action = 'tampered' WHERE entity_id = :eid"),
                    {"eid": org_a.id},
                )
            with pytest.raises(ProgrammingError), session.begin_nested():
                session.execute(text("DELETE FROM audit_events"))
            session.rollback()
    finally:
        # Clean up test records using privileged owner role if provided (audit_events is
        # append-only for the non-owner runtime role).
        owner_url = os.environ.get("TEST_MIGRATION_DATABASE_URL")
        if owner_url:
            owner_engine = create_engine(owner_url, future=True)
            try:
                with owner_engine.begin() as conn:
                    conn.execute(text("SELECT set_config('app.scope', 'platform', true)"))
                    for org_slug in (slug_a, slug_b):
                        org_id = conn.execute(
                            text("SELECT id FROM organizations WHERE slug = :s"),
                            {"s": org_slug},
                        ).scalar_one_or_none()
                        if org_id is not None:
                            conn.execute(
                                text("DELETE FROM audit_events WHERE organization_id = :oid"),
                                {"oid": org_id},
                            )
                            conn.execute(
                                text("DELETE FROM branches WHERE organization_id = :oid"),
                                {"oid": org_id},
                            )
                            conn.execute(
                                text("DELETE FROM brands WHERE organization_id = :oid"),
                                {"oid": org_id},
                            )
                            conn.execute(
                                text("DELETE FROM organizations WHERE id = :oid"),
                                {"oid": org_id},
                            )
            finally:
                owner_engine.dispose()
        engine.dispose()
