"""Live PostgreSQL + Redis integration tests for Step 3 Auth, MFA, RBAC, and Rate Limiting.

Requires:
  TEST_DATABASE_URL           — non-owner runtime role URL (mysa_app)
  TEST_MIGRATION_DATABASE_URL — owner URL for cleanup of immutable audit/org fixtures
  TEST_REDIS_URL              — live Redis URL for rate-limiting integration assertions
"""

from __future__ import annotations

import os
import threading
import uuid
from urllib.parse import parse_qs, urlparse

import pyotp
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select, text
from sqlalchemy.exc import IntegrityError, ProgrammingError
from sqlalchemy.orm import sessionmaker

from app.core.exceptions import ServiceUnavailableError, TooManyRequestsError, UnauthorizedError
from app.core.rate_limit import RateLimiter, RateLimitRule
from app.core.security import (
    CSRF_HEADER_NAME,
    CSRF_TOKEN_COOKIE,
    REFRESH_TOKEN_COOKIE,
    hash_token,
    verify_password,
)
from app.core.tenant import TenantContext, apply_tenant_context
from app.db.redis import RedisManager
from app.main import create_app
from app.models.identity import (
    AuthToken,
    MembershipBranchAccess,
    MfaRecoveryCode,
    User,
)
from app.services.auth import AuthService
from app.services.email import EmailDeliveryResult
from tests.conftest import make_test_settings


class _CapturingEmailProvider:
    """Test double capturing delivery URLs in memory without logging secrets."""

    def __init__(self) -> None:
        self.verification_urls: dict[str, str] = {}
        self.reset_urls: dict[str, str] = {}

    def send_verification_email(
        self, *, to_email: str, full_name: str, verification_url: str
    ) -> EmailDeliveryResult:
        del full_name
        self.verification_urls[to_email] = verification_url
        return EmailDeliveryResult(delivered=True, provider="test-capture", detail="captured")

    def send_password_reset_email(
        self, *, to_email: str, full_name: str, reset_url: str
    ) -> EmailDeliveryResult:
        del full_name
        self.reset_urls[to_email] = reset_url
        return EmailDeliveryResult(delivered=True, provider="test-capture", detail="captured")


def _extract_token(url: str) -> str:
    return parse_qs(urlparse(url).query)["token"][0]


def _require_live_env() -> tuple[str, str, str]:
    app_url = os.environ.get("TEST_DATABASE_URL")
    owner_url = os.environ.get("TEST_MIGRATION_DATABASE_URL")
    redis_url = os.environ.get("TEST_REDIS_URL")
    if not app_url or not owner_url:
        pytest.skip("Set TEST_DATABASE_URL and TEST_MIGRATION_DATABASE_URL for live Step 3 tests.")
    if not redis_url:
        pytest.skip("Set TEST_REDIS_URL for live Redis rate-limiting tests.")
    return app_url, owner_url, redis_url


def _cleanup_test_entities(owner_url: str, emails: list[str], slugs: list[str]) -> None:
    engine = create_engine(owner_url, future=True)
    try:
        with engine.begin() as conn:
            conn.execute(text("SELECT set_config('app.scope', 'platform', true)"))
            for slug in slugs:
                oid = conn.execute(
                    text("SELECT id FROM organizations WHERE slug = :s"),
                    {"s": slug},
                ).scalar_one_or_none()
                if oid is not None:
                    conn.execute(
                        text("DELETE FROM audit_events WHERE organization_id = :oid"),
                        {"oid": oid},
                    )
                    conn.execute(
                        text("DELETE FROM membership_branch_access WHERE organization_id = :oid"),
                        {"oid": oid},
                    )
                    conn.execute(
                        text("DELETE FROM membership_roles WHERE organization_id = :oid"),
                        {"oid": oid},
                    )
                    conn.execute(
                        text("DELETE FROM organization_memberships WHERE organization_id = :oid"),
                        {"oid": oid},
                    )
                    conn.execute(
                        text("DELETE FROM branches WHERE organization_id = :oid"),
                        {"oid": oid},
                    )
                    conn.execute(
                        text("DELETE FROM brands WHERE organization_id = :oid"),
                        {"oid": oid},
                    )
                    conn.execute(
                        text("DELETE FROM organizations WHERE id = :oid"),
                        {"oid": oid},
                    )
            for email in emails:
                uid = conn.execute(
                    text("SELECT id FROM users WHERE email = :e"),
                    {"e": email.lower()},
                ).scalar_one_or_none()
                if uid is not None:
                    conn.execute(
                        text("DELETE FROM audit_events WHERE entity_id = :uid"),
                        {"uid": uid},
                    )
                    conn.execute(
                        text(
                            "DELETE FROM audit_events WHERE organization_id IS NULL "
                            "AND actor_id = :uid_str"
                        ),
                        {"uid_str": str(uid)},
                    )
                    conn.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
    finally:
        engine.dispose()


@pytest.mark.integration
def test_redis_rate_limiter_enforces_limit_and_fails_closed() -> None:
    _app_url, _owner_url, redis_url = _require_live_env()
    live_settings = make_test_settings(
        REDIS_URL=redis_url,
        RATE_LIMIT_ENABLED=True,
        RATE_LIMIT_FAIL_CLOSED=True,
    )
    redis_mgr = RedisManager(live_settings)
    try:
        limiter = RateLimiter(live_settings, redis_mgr)
        rule = RateLimitRule(bucket=f"test:{uuid.uuid4().hex[:8]}", limit=2, window_seconds=30)
        limiter.enforce(rule, "client-ip-1")
        limiter.enforce(rule, "client-ip-1")
        with pytest.raises(TooManyRequestsError):
            limiter.enforce(rule, "client-ip-1")
    finally:
        redis_mgr.close()

    # Unreachable Redis with RATE_LIMIT_FAIL_CLOSED=true MUST raise 503.
    down_settings = make_test_settings(
        REDIS_URL="redis://127.0.0.1:59998/0",
        REDIS_CONNECT_TIMEOUT_SECONDS=0.5,
        RATE_LIMIT_ENABLED=True,
        RATE_LIMIT_FAIL_CLOSED=True,
    )
    down_mgr = RedisManager(down_settings)
    try:
        down_limiter = RateLimiter(down_settings, down_mgr)
        with pytest.raises(ServiceUnavailableError):
            down_limiter.enforce(
                RateLimitRule(bucket="test:down", limit=5, window_seconds=60), "ip"
            )
    finally:
        down_mgr.close()


@pytest.mark.integration
def test_full_auth_mfa_session_csrf_rbac_and_rls_end_to_end() -> None:
    app_url, owner_url, redis_url = _require_live_env()
    tag = uuid.uuid4().hex[:8]
    admin_email = f"admin-{tag}@mysa.test"
    member_email = f"member-{tag}@mysa.test"
    outsider_email = f"outsider-{tag}@mysa.test"
    slug_a = f"auth-org-a-{tag}"
    slug_b = f"auth-org-b-{tag}"
    password = f"StrongPass!{tag}Z"
    new_password = f"RotatedPass!{tag}Q"

    email_provider = _CapturingEmailProvider()
    settings = make_test_settings(
        DATABASE_URL=app_url,
        REDIS_URL=redis_url,
        RATE_LIMIT_ENABLED=True,
        RATE_LIMIT_FAIL_CLOSED=True,
        MAX_FAILED_LOGIN_ATTEMPTS=5,
        REQUIRE_MFA_FOR_PLATFORM_ADMIN=True,
    )
    app = create_app(settings=settings)
    app.state.email_provider = email_provider

    app_engine = create_engine(app_url, future=True)
    owner_engine = create_engine(owner_url, future=True)
    AppSession = sessionmaker(bind=app_engine, expire_on_commit=False)

    try:
        # 1. Verify `permissions` catalog is read-only for mysa_app.
        with AppSession() as db:
            with pytest.raises(ProgrammingError), db.begin_nested():
                db.execute(
                    text(
                        "INSERT INTO permissions (id, code, description, scope_level) "
                        "VALUES (gen_random_uuid(), 'evil.perm', 'x', 'platform')"
                    )
                )
            db.rollback()

        with TestClient(app) as client:
            # 2. Register users (Argon2id hashed; duplicate email suppressed safely).
            for name, addr in (
                ("Platform Admin", admin_email),
                ("Branch Member", member_email),
                ("Outsider User", outsider_email),
            ):
                r = client.post(
                    "/api/v1/auth/register",
                    json={"full_name": name, "email": addr, "password": password},
                )
                assert r.status_code == 202
                assert r.json()["email_delivery_configured"] is True

            dup = client.post(
                "/api/v1/auth/register",
                json={"full_name": "Dup", "email": member_email.upper(), "password": password},
            )
            assert dup.status_code == 202

            # Verify password hash is Argon2id and raw verification token is NOT stored.
            raw_admin_verify = _extract_token(email_provider.verification_urls[admin_email])
            with AppSession() as db:
                apply_tenant_context(db, TenantContext.for_auth())
                admin_user = db.execute(
                    select(User).where(User.email == admin_email)
                ).scalar_one()
                assert admin_user.password_hash.startswith("$argon2id$")
                assert password not in admin_user.password_hash
                ok, _ = verify_password(password, admin_user.password_hash)
                assert ok is True
                token_row = db.execute(
                    select(AuthToken).where(AuthToken.token_hash == hash_token(raw_admin_verify))
                ).scalar_one()
                assert token_row.token_hash != raw_admin_verify

            # 3. Unverified account cannot log in.
            assert (
                client.post(
                    "/api/v1/auth/login", json={"email": admin_email, "password": password}
                ).status_code
                == 401
            )

            # Verify all 3 emails (single-use check on admin).
            for addr in (admin_email, member_email, outsider_email):
                tok = _extract_token(email_provider.verification_urls[addr])
                assert (
                    client.post("/api/v1/auth/verify-email", json={"token": tok}).status_code == 200
                )
            assert (
                client.post(
                    "/api/v1/auth/verify-email", json={"token": raw_admin_verify}
                ).status_code
                == 401
            )

            # Elevate admin_email to platform_admin via privileged owner connection.
            with owner_engine.begin() as conn:
                conn.execute(
                    text("UPDATE users SET is_platform_admin = true WHERE email = :e"),
                    {"e": admin_email},
                )

            # 4. Wrong password rejected generically.
            assert (
                client.post(
                    "/api/v1/auth/login", json={"email": admin_email, "password": "Wrong!Password1"}
                ).status_code
                == 401
            )

            # 5. Admin login without MFA: /api/v1/organizations blocked with 403 mfa_required.
            login_res = client.post(
                "/api/v1/auth/login", json={"email": admin_email, "password": password}
            )
            assert login_res.status_code == 200
            csrf = login_res.cookies[CSRF_TOKEN_COOKIE]
            assert client.get("/api/v1/organizations").status_code == 403
            assert client.get("/api/v1/organizations").json()["code"] == "mfa_required"

            # 6. CSRF enforced on unsafe cookie-authenticated request.
            assert client.post("/api/v1/auth/mfa/enroll").status_code == 403

            # 7. MFA enrollment -> confirm -> verify secret encrypted & recovery codes hashed!
            enroll_res = client.post(
                "/api/v1/auth/mfa/enroll", headers={CSRF_HEADER_NAME: csrf}
            )
            assert enroll_res.status_code == 200
            totp_secret = enroll_res.json()["secret"]
            assert enroll_res.json()["provisioning_uri"].startswith("otpauth://totp/")

            with AppSession() as db:
                apply_tenant_context(db, TenantContext.for_auth())
                u = db.execute(select(User).where(User.email == admin_email)).scalar_one()
                assert u.mfa_pending_secret_encrypted is not None
                assert totp_secret not in u.mfa_pending_secret_encrypted

            assert (
                client.post(
                    "/api/v1/auth/mfa/confirm",
                    headers={CSRF_HEADER_NAME: csrf},
                    json={"code": "000000"},
                ).status_code
                == 401
            )

            valid_code = pyotp.TOTP(totp_secret).now()
            confirm_res = client.post(
                "/api/v1/auth/mfa/confirm",
                headers={CSRF_HEADER_NAME: csrf},
                json={"code": valid_code},
            )
            assert confirm_res.status_code == 200
            recovery_codes: list[str] = confirm_res.json()["recovery_codes"]
            assert len(recovery_codes) == 8

            with AppSession() as db:
                apply_tenant_context(db, TenantContext.for_auth())
                u = db.execute(select(User).where(User.email == admin_email)).scalar_one()
                assert u.mfa_enabled is True
                assert u.mfa_secret_encrypted is not None
                assert totp_secret not in u.mfa_secret_encrypted
                stored_hashes = {
                    rc.code_hash
                    for rc in db.execute(
                        select(MfaRecoveryCode).where(MfaRecoveryCode.user_id == u.id)
                    )
                    .scalars()
                    .all()
                }
                for rc in recovery_codes:
                    assert rc not in stored_hashes

            # 8. Refresh rotation + replay detection revoking the entire session family!
            old_refresh = client.cookies[REFRESH_TOKEN_COOKIE]
            rot_res = client.post("/api/v1/auth/refresh", headers={CSRF_HEADER_NAME: csrf})
            assert rot_res.status_code == 200
            csrf = rot_res.cookies[CSRF_TOKEN_COOKIE]
            new_refresh = rot_res.cookies[REFRESH_TOKEN_COOKIE]
            assert new_refresh != old_refresh

            # Replaying old_refresh MUST fail AND revoke the entire family!
            replay_client = TestClient(app)
            replay_client.cookies.set(
                REFRESH_TOKEN_COOKIE, old_refresh, path="/api/v1/auth"
            )
            replay_client.cookies.set(CSRF_TOKEN_COOKIE, csrf, path="/")
            replay_res = replay_client.post(
                "/api/v1/auth/refresh", headers={CSRF_HEADER_NAME: csrf}
            )
            assert replay_res.status_code == 401
            # Original client's active access token is now revoked too!
            assert client.get("/api/v1/auth/me").status_code == 401

            # 9. MFA login challenge using single-use recovery code + reuse rejection!
            mfa_login = client.post(
                "/api/v1/auth/login", json={"email": admin_email, "password": password}
            )
            assert mfa_login.status_code == 200
            assert mfa_login.json()["mfa_required"] is True
            challenge = mfa_login.json()["challenge_token"]

            rc_login = client.post(
                "/api/v1/auth/mfa/verify-login",
                json={"challenge_token": challenge, "code": recovery_codes[0]},
            )
            assert rc_login.status_code == 200
            csrf = rc_login.cookies[CSRF_TOKEN_COOKIE]

            # Attempt to reuse the exact same recovery code -> MUST be rejected!
            mfa_login_2 = client.post(
                "/api/v1/auth/login", json={"email": admin_email, "password": password}
            )
            challenge_2 = mfa_login_2.json()["challenge_token"]
            assert (
                client.post(
                    "/api/v1/auth/mfa/verify-login",
                    json={"challenge_token": challenge_2, "code": recovery_codes[0]},
                ).status_code
                == 401
            )

            # 10. Platform admin WITH MFA creates Org A, Brand A, Branch A1, Branch A2, and Org B.
            org_a = client.post(
                "/api/v1/organizations",
                headers={CSRF_HEADER_NAME: csrf},
                json={
                    "legal_name": "Auth Org A",
                    "display_name": "Auth Org A",
                    "slug": slug_a,
                    "country_code": "IN",
                    "timezone": "Asia/Kolkata",
                },
            )
            assert org_a.status_code == 201
            org_a_id = org_a.json()["id"]

            org_b = client.post(
                "/api/v1/organizations",
                headers={CSRF_HEADER_NAME: csrf},
                json={
                    "legal_name": "Auth Org B",
                    "display_name": "Auth Org B",
                    "slug": slug_b,
                    "country_code": "IN",
                    "timezone": "Asia/Kolkata",
                },
            )
            assert org_b.status_code == 201
            org_b_id = org_b.json()["id"]

            brand_a = client.post(
                f"/api/v1/organizations/{org_a_id}/brands",
                headers={CSRF_HEADER_NAME: csrf},
                json={"name": "Brand A", "slug": f"ba-{tag}"},
            )
            brand_a_id = brand_a.json()["id"]

            branch_a1 = client.post(
                f"/api/v1/organizations/{org_a_id}/brands/{brand_a_id}/branches",
                headers={CSRF_HEADER_NAME: csrf},
                json={
                    "name": "Branch A1",
                    "branch_code": f"br-a1-{tag}",
                    "address_line_1": "1 Street",
                    "city": "Mumbai",
                    "state_region": "MH",
                    "postal_code": "400001",
                    "country_code": "IN",
                    "timezone": "Asia/Kolkata",
                    "currency_code": "INR",
                },
            )
            branch_a1_id = branch_a1.json()["id"]

            branch_a2 = client.post(
                f"/api/v1/organizations/{org_a_id}/brands/{brand_a_id}/branches",
                headers={CSRF_HEADER_NAME: csrf},
                json={
                    "name": "Branch A2",
                    "branch_code": f"br-a2-{tag}",
                    "address_line_1": "2 Street",
                    "city": "Delhi",
                    "state_region": "DL",
                    "postal_code": "110001",
                    "country_code": "IN",
                    "timezone": "Asia/Kolkata",
                    "currency_code": "INR",
                },
            )
            branch_a2_id = branch_a2.json()["id"]

            brand_b = client.post(
                f"/api/v1/organizations/{org_b_id}/brands",
                headers={CSRF_HEADER_NAME: csrf},
                json={"name": "Brand B", "slug": f"bb-{tag}"},
            )
            brand_b_id = brand_b.json()["id"]
            branch_b1 = client.post(
                f"/api/v1/organizations/{org_b_id}/brands/{brand_b_id}/branches",
                headers={CSRF_HEADER_NAME: csrf},
                json={
                    "name": "Branch B1",
                    "branch_code": f"br-b1-{tag}",
                    "address_line_1": "3 Street",
                    "city": "Pune",
                    "state_region": "MH",
                    "postal_code": "411001",
                    "country_code": "IN",
                    "timezone": "Asia/Kolkata",
                    "currency_code": "INR",
                },
            )
            branch_b1_id = branch_b1.json()["id"]

            # 11. Invite member_email as branch_manager scoped ONLY to Branch A1.
            invite_res = client.post(
                f"/api/v1/organizations/{org_a_id}/memberships",
                headers={CSRF_HEADER_NAME: csrf},
                json={
                    "email": member_email,
                    "role_keys": ["branch_manager"],
                    "all_branches": False,
                    "branch_ids": [branch_a1_id],
                },
            )
            assert invite_res.status_code == 201
            membership_id = invite_res.json()["id"]
            assert invite_res.json()["status"] == "invited"

            # Verify DB composite FK prevents granting Org B branch to Org A membership!
            with AppSession() as db:
                apply_tenant_context(
                    db, TenantContext.for_organization(uuid.UUID(org_a_id))
                )
                db.add(
                    MembershipBranchAccess(
                        membership_id=uuid.UUID(membership_id),
                        organization_id=uuid.UUID(org_a_id),
                        branch_id=uuid.UUID(branch_b1_id),
                    )
                )
                with pytest.raises(IntegrityError):
                    db.flush()
                db.rollback()

            # 12. Member logs in: cannot access Org A BEFORE accepting invitation!
            member_client = TestClient(app)
            m_login = member_client.post(
                "/api/v1/auth/login", json={"email": member_email, "password": password}
            )
            assert m_login.status_code == 200
            m_csrf = m_login.cookies[CSRF_TOKEN_COOKIE]
            assert (
                member_client.get(
                    f"/api/v1/organizations/{org_a_id}/branches/{branch_a1_id}"
                ).status_code
                == 403
            )

            # Accept invitation.
            accept_res = member_client.post(
                f"/api/v1/organizations/{org_a_id}/memberships/{membership_id}/accept",
                headers={CSRF_HEADER_NAME: m_csrf},
            )
            assert accept_res.status_code == 200
            assert accept_res.json()["status"] == "active"

            # Now member CAN read Branch A1, CANNOT read Branch A2, Org B, or invite members!
            assert (
                member_client.get(
                    f"/api/v1/organizations/{org_a_id}/branches/{branch_a1_id}"
                ).status_code
                == 200
            )
            assert (
                member_client.get(
                    f"/api/v1/organizations/{org_a_id}/branches/{branch_a2_id}"
                ).status_code
                == 403
            )
            assert member_client.get(f"/api/v1/organizations/{org_b_id}").status_code == 403
            assert (
                member_client.post(
                    f"/api/v1/organizations/{org_a_id}/memberships",
                    headers={CSRF_HEADER_NAME: m_csrf},
                    json={"email": outsider_email, "role_keys": ["staff"], "all_branches": False},
                ).status_code
                == 403
            )

            # 13. Revoke membership -> member immediately loses access!
            revoke_res = client.patch(
                f"/api/v1/organizations/{org_a_id}/memberships/{membership_id}",
                headers={CSRF_HEADER_NAME: csrf},
                json={"status": "revoked"},
            )
            assert revoke_res.status_code == 200
            assert (
                member_client.get(
                    f"/api/v1/organizations/{org_a_id}/branches/{branch_a1_id}"
                ).status_code
                == 403
            )

            # 14. Password reset revokes all active sessions for member.
            assert (
                client.post(
                    "/api/v1/auth/password/forgot", json={"email": member_email}
                ).status_code
                == 202
            )
            assert (
                client.post(
                    "/api/v1/auth/password/forgot", json={"email": "nobody@mysa.test"}
                ).status_code
                == 202
            )
            reset_tok = _extract_token(email_provider.reset_urls[member_email])
            assert (
                client.post(
                    "/api/v1/auth/password/reset",
                    json={"token": reset_tok, "new_password": new_password},
                ).status_code
                == 200
            )
            assert member_client.get("/api/v1/auth/me").status_code == 401
            # Old password fails, new password succeeds.
            assert (
                member_client.post(
                    "/api/v1/auth/login", json={"email": member_email, "password": password}
                ).status_code
                == 401
            )
            assert (
                member_client.post(
                    "/api/v1/auth/login", json={"email": member_email, "password": new_password}
                ).status_code
                == 200
            )

            # 15. MFA disablement requires valid password + TOTP code.
            assert (
                client.post(
                    "/api/v1/auth/mfa/disable",
                    headers={CSRF_HEADER_NAME: csrf},
                    json={
                        "current_password": "Wrong!Password1",
                        "code": pyotp.TOTP(totp_secret).now(),
                    },
                ).status_code
                == 401
            )
            assert (
                client.post(
                    "/api/v1/auth/mfa/disable",
                    headers={CSRF_HEADER_NAME: csrf},
                    json={"current_password": password, "code": pyotp.TOTP(totp_secret).now()},
                ).status_code
                == 200
            )

            # 16. Verify concurrent refresh-token rotation cannot BOTH succeed!
            conc_login = member_client.post(
                "/api/v1/auth/login", json={"email": member_email, "password": new_password}
            )
            shared_refresh = conc_login.cookies[REFRESH_TOKEN_COOKIE]
            results: list[str] = []
            lock = threading.Lock()
            barrier = threading.Barrier(2)

            def _do_refresh() -> None:
                with AppSession() as s:
                    svc = AuthService(session=s, settings=settings, email_provider=email_provider)
                    barrier.wait()
                    try:
                        svc.refresh_session(raw_refresh_token=shared_refresh)
                        outcome = "ok"
                    except UnauthorizedError:
                        outcome = "denied"
                    with lock:
                        results.append(outcome)

            t1 = threading.Thread(target=_do_refresh)
            t2 = threading.Thread(target=_do_refresh)
            t1.start()
            t2.start()
            t1.join(timeout=15)
            t2.join(timeout=15)
            assert sorted(results) == ["denied", "ok"], f"Concurrent refresh race: {results}"

            # 17. Audit log has zero plaintext secrets and covers key security events.
            with owner_engine.connect() as conn:
                rows = conn.execute(
                    text("SELECT action, metadata::text FROM audit_events")
                ).all()
                actions = {r.action for r in rows}
                assert "user.registered" in actions
                assert "user.email_verified" in actions
                assert "auth.login_succeeded" in actions
                assert "auth.mfa_enabled" in actions
                assert "auth.refresh_replay_detected" in actions
                assert "membership.invited" in actions
                assert "membership.accepted" in actions
                assert "membership.revoked" in actions
                assert "auth.password_reset_completed" in actions
                assert "auth.mfa_disabled" in actions
                for r in rows:
                    assert password not in r[1]
                    assert new_password not in r[1]
                    assert totp_secret not in r[1]
                    assert shared_refresh not in r[1]
    finally:
        _cleanup_test_entities(
            owner_url,
            [admin_email, member_email, outsider_email],
            [slug_a, slug_b],
        )
        app_engine.dispose()
        owner_engine.dispose()
