"""Live PostgreSQL + Redis + Storage integration tests for Step 4 WHITE onboarding & venues."""

from __future__ import annotations

import os
import tempfile
import uuid
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.core.security import CSRF_HEADER_NAME, CSRF_TOKEN_COOKIE
from app.main import create_app
from app.schemas.venue import OperatingHoursInterval
from app.services.email import EmailDeliveryResult
from app.services.onboarding import validate_operating_hours_no_overlap
from app.services.storage import (
    InvalidUploadError,
    LocalDiskStorageProvider,
    NullStorageProvider,
    sanitize_filename,
)
from tests.conftest import make_test_settings

_MINIMAL_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


class _CapturingEmail:
    def __init__(self) -> None:
        self.urls: dict[str, str] = {}

    def send_verification_email(
        self, *, to_email: str, full_name: str, verification_url: str
    ) -> EmailDeliveryResult:
        del full_name
        self.urls[to_email] = verification_url
        return EmailDeliveryResult(delivered=True, provider="test", detail="captured")

    def send_password_reset_email(
        self, *, to_email: str, full_name: str, reset_url: str
    ) -> EmailDeliveryResult:
        del to_email, full_name, reset_url
        return EmailDeliveryResult(delivered=True, provider="test", detail="captured")


def _extract_token(url: str) -> str:
    return parse_qs(urlparse(url).query)["token"][0]


def _require_live_env() -> tuple[str, str, str]:
    app_url = os.environ.get("TEST_DATABASE_URL")
    owner_url = os.environ.get("TEST_MIGRATION_DATABASE_URL")
    redis_url = os.environ.get("TEST_REDIS_URL")
    if not app_url or not owner_url or not redis_url:
        pytest.skip("Set TEST_DATABASE_URL, TEST_MIGRATION_DATABASE_URL, and TEST_REDIS_URL.")
    return app_url, owner_url, redis_url


def _cleanup(owner_url: str, emails: list[str], slugs: list[str]) -> None:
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
                    for stmt in (
                        "DELETE FROM audit_events WHERE organization_id = :oid",
                        "DELETE FROM venue_policies WHERE organization_id = :oid",
                        "DELETE FROM venue_service_modes WHERE organization_id = :oid",
                        "DELETE FROM venue_operating_hours WHERE organization_id = :oid",
                        "DELETE FROM venue_profiles WHERE organization_id = :oid",
                        "DELETE FROM onboarding_sessions WHERE organization_id = :oid",
                        "DELETE FROM membership_branch_access WHERE organization_id = :oid",
                        "DELETE FROM membership_roles WHERE organization_id = :oid",
                        "DELETE FROM organization_memberships WHERE organization_id = :oid",
                        "UPDATE brands SET logo_asset_id = NULL WHERE organization_id = :oid",
                        "DELETE FROM storage_assets WHERE organization_id = :oid",
                        "DELETE FROM branches WHERE organization_id = :oid",
                        "DELETE FROM brands WHERE organization_id = :oid",
                        "DELETE FROM organizations WHERE id = :oid",
                    ):
                        conn.execute(text(stmt), {"oid": oid})
            for email in emails:
                uid = conn.execute(
                    text("SELECT id FROM users WHERE email = :e"), {"e": email}
                ).scalar_one_or_none()
                if uid is not None:
                    conn.execute(
                        text("DELETE FROM onboarding_sessions WHERE user_id = :uid"),
                        {"uid": uid},
                    )
                    conn.execute(
                        text("DELETE FROM audit_events WHERE entity_id = :uid"),
                        {"uid": uid},
                    )
                    conn.execute(
                        text(
                            "DELETE FROM audit_events WHERE organization_id IS NULL "
                            "AND actor_id = :uid_s"
                        ),
                        {"uid_s": str(uid)},
                    )
                    conn.execute(text("DELETE FROM users WHERE id = :uid"), {"uid": uid})
    finally:
        engine.dispose()


def test_storage_validation_and_sanitization_unit() -> None:
    assert sanitize_filename("../../etc/passwd.png") == "passwd.png"
    assert sanitize_filename("..\\..\\evil<script>.png") == "evil_script_.png"

    with tempfile.TemporaryDirectory() as tmp:
        provider = LocalDiskStorageProvider(root_dir=tmp, max_bytes=1024)
        org_id = uuid.uuid4()
        stored = provider.put_image(
            organization_id=org_id,
            purpose="brand-logo",
            filename="../../logo.png",
            content_type="image/png",
            data=_MINIMAL_PNG,
        )
        assert stored.object_key.startswith(f"org/{org_id}/brand-logo/")
        assert stored.original_filename == "logo.png"
        assert provider.read_bytes(object_key=stored.object_key) == _MINIMAL_PNG

        # Reject spoofed content type / bad magic bytes
        with pytest.raises(InvalidUploadError):
            provider.put_image(
                organization_id=org_id,
                purpose="brand-logo",
                filename="fake.png",
                content_type="image/png",
                data=b"<script>alert(1)</script>",
            )
        # Reject SVG / HTML MIME types
        with pytest.raises(InvalidUploadError):
            provider.put_image(
                organization_id=org_id,
                purpose="brand-logo",
                filename="logo.svg",
                content_type="image/svg+xml",
                data=b"<svg></svg>",
            )
        # Reject oversized payload
        with pytest.raises(InvalidUploadError):
            provider.put_image(
                organization_id=org_id,
                purpose="brand-logo",
                filename="big.png",
                content_type="image/png",
                data=_MINIMAL_PNG + b"\x00" * 2000,
            )


def test_operating_hours_overlap_and_overnight_validation() -> None:
    # Valid: split lunch & dinner + Friday overnight shift into Saturday 02:00.
    validate_operating_hours_no_overlap(
        [
            OperatingHoursInterval(day_of_week=0, open_time="11:00", close_time="15:00"),
            OperatingHoursInterval(day_of_week=0, open_time="18:00", close_time="23:00"),
            OperatingHoursInterval(day_of_week=1, is_closed=True),
            OperatingHoursInterval(
                day_of_week=4, open_time="22:00", close_time="02:00", spans_overnight=True
            ),
            OperatingHoursInterval(day_of_week=5, open_time="09:00", close_time="22:00"),
        ]
    )

    # Invalid: overlapping intervals on Monday.
    with pytest.raises(Exception, match="Overlapping operating hours"):
        validate_operating_hours_no_overlap(
            [
                OperatingHoursInterval(day_of_week=0, open_time="11:00", close_time="16:00"),
                OperatingHoursInterval(day_of_week=0, open_time="15:00", close_time="22:00"),
            ]
        )

    # Invalid: overnight shift colliding with Saturday morning opening.
    with pytest.raises(Exception, match="Overlapping operating hours"):
        validate_operating_hours_no_overlap(
            [
                OperatingHoursInterval(
                    day_of_week=4, open_time="22:00", close_time="10:00", spans_overnight=True
                ),
                OperatingHoursInterval(day_of_week=5, open_time="09:00", close_time="22:00"),
            ]
        )


@pytest.mark.integration
def test_full_onboarding_venue_storage_rbac_and_policy_versioning() -> None:
    app_url, owner_url, redis_url = _require_live_env()
    tag = uuid.uuid4().hex[:8]
    owner_email = f"owner-{tag}@mysa.test"
    other_email = f"other-{tag}@mysa.test"
    staff_email = f"staff-{tag}@mysa.test"
    slug_a = f"white-a-{tag}"
    slug_b = f"white-b-{tag}"
    password = f"OwnerPass!{tag}Z"

    with tempfile.TemporaryDirectory() as storage_dir:
        email_provider = _CapturingEmail()
        settings = make_test_settings(
            DATABASE_URL=app_url,
            REDIS_URL=redis_url,
            RATE_LIMIT_ENABLED=True,
            RATE_LIMIT_FAIL_CLOSED=True,
            STORAGE_PROVIDER="local",
            STORAGE_LOCAL_ROOT=storage_dir,
        )
        app = create_app(settings=settings)
        app.state.email_provider = email_provider

        try:
            with TestClient(app) as owner_client:
                # 1. Anonymous denied
                assert owner_client.get("/api/v1/onboarding/status").status_code == 401

                # Register & verify all 3 users
                for name, addr in (
                    ("Owner One", owner_email),
                    ("Owner Two", other_email),
                    ("Staff User", staff_email),
                ):
                    assert (
                        owner_client.post(
                            "/api/v1/auth/register",
                            json={"full_name": name, "email": addr, "password": password},
                        ).status_code
                        == 202
                    )
                    tok = _extract_token(email_provider.urls[addr])
                    verify_res = owner_client.post(
                        "/api/v1/auth/verify-email", json={"token": tok}
                    )
                    assert verify_res.status_code == 200

                # Login owner 1
                login_res = owner_client.post(
                    "/api/v1/auth/login", json={"email": owner_email, "password": password}
                )
                assert login_res.status_code == 200
                csrf = login_res.cookies[CSRF_TOKEN_COOKIE]

                # 2. Invalid state transition rejected (skipping org step!)
                status_res = owner_client.get("/api/v1/onboarding/status")
                assert status_res.status_code == 200
                assert status_res.json()["current_step"] == "not_started"
                assert (
                    owner_client.put(
                        "/api/v1/onboarding/brand",
                        headers={CSRF_HEADER_NAME: csrf},
                        json={"name": "Too Early", "slug": "too-early"},
                    ).status_code
                    == 409
                )

                # 3. Create organization (atomic org + org_owner) + idempotent retry!
                org_payload = {
                    "legal_name": "Maison Lumiere Hospitality Pvt Ltd",
                    "display_name": "Maison Lumiere",
                    "slug": slug_a,
                    "country_code": "IN",
                    "timezone": "Asia/Kolkata",
                    "default_language": "en",
                    "default_currency": "INR",
                    "contact_email": owner_email,
                    "idempotency_key": f"idemp-{tag}",
                }
                c1 = owner_client.post(
                    "/api/v1/onboarding/organization",
                    headers={CSRF_HEADER_NAME: csrf},
                    json=org_payload,
                )
                assert c1.status_code == 201
                org_a_id = c1.json()["organization_id"]
                assert c1.json()["current_step"] == "organization_created"

                c2 = owner_client.post(
                    "/api/v1/onboarding/organization",
                    headers={CSRF_HEADER_NAME: csrf},
                    json=org_payload,
                )
                assert c2.status_code == 201
                assert c2.json()["organization_id"] == org_a_id

                # 4. Configure brand + upload valid logo + reject spoofed upload
                b_res = owner_client.put(
                    "/api/v1/onboarding/brand",
                    headers={CSRF_HEADER_NAME: csrf},
                    json={
                        "name": "Lumiere Dining",
                        "slug": f"lumiere-{tag}",
                        "primary_color": "#1B1A17",
                        "accent_color": "#8C6D42",
                        "website_url": "https://lumiere.example.com",
                    },
                )
                assert b_res.status_code == 200
                assert b_res.json()["current_step"] == "brand_configured"

                bad_up = owner_client.post(
                    "/api/v1/onboarding/brand/logo",
                    headers={CSRF_HEADER_NAME: csrf},
                    files={"file": ("evil.png", b"<script>x</script>", "image/png")},
                )
                assert bad_up.status_code == 400

                good_up = owner_client.post(
                    "/api/v1/onboarding/brand/logo",
                    headers={CSRF_HEADER_NAME: csrf},
                    files={"file": ("../../logo.png", _MINIMAL_PNG, "image/png")},
                )
                assert good_up.status_code == 201
                asset_id = good_up.json()["id"]
                assert good_up.json()["original_filename"] == "logo.png"

                # Owner can download private asset
                dl = owner_client.get(f"/api/v1/organizations/{org_a_id}/assets/{asset_id}")
                assert dl.status_code == 200
                assert dl.content == _MINIMAL_PNG

                # 5. Create first venue / branch
                br_res = owner_client.post(
                    "/api/v1/onboarding/branch",
                    headers={CSRF_HEADER_NAME: csrf},
                    json={
                        "name": "Flagship Colaba",
                        "branch_code": f"colaba-{tag}",
                        "address_line_1": "12 Arthur Bunder Rd",
                        "locality": "Colaba",
                        "city": "Mumbai",
                        "state_region": "Maharashtra",
                        "postal_code": "400005",
                        "country_code": "IN",
                        "timezone": "Asia/Kolkata",
                        "currency_code": "INR",
                    },
                )
                assert br_res.status_code == 201
                branch_a_id = br_res.json()["branch_id"]
                assert br_res.json()["current_step"] == "branch_created"

                # 6. Configure venue profile, hours, services, policies
                v_res = owner_client.put(
                    "/api/v1/onboarding/venue",
                    headers={CSRF_HEADER_NAME: csrf},
                    json={
                        "profile": {
                            "restaurant_category": "Fine Dining",
                            "cuisine_categories": ["Coastal", "Contemporary Indian"],
                            "locale": "en-IN",
                            "time_format": "24h",
                            "unit_system": "metric",
                        },
                        "operating_hours": {
                            "intervals": [
                                {"day_of_week": 0, "open_time": "12:00", "close_time": "23:00"},
                                {"day_of_week": 1, "is_closed": True},
                            ]
                        },
                        "service_modes": {
                            "modes": [
                                {"service_mode": "dine_in", "enabled": True},
                                {"service_mode": "table_service", "enabled": True},
                            ]
                        },
                        "policies": {
                            "policies": [
                                {
                                    "policy_type": "cancellation",
                                    "settings": {"summary": "24h notice"},
                                }
                            ]
                        },
                    },
                )
                assert v_res.status_code == 200
                assert v_res.json()["current_step"] == "venue_configured"

                # 7. Complete onboarding -> activates branch!
                comp = owner_client.post(
                    "/api/v1/onboarding/complete", headers={CSRF_HEADER_NAME: csrf}
                )
                assert comp.status_code == 200
                assert comp.json()["current_step"] == "completed"
                assert comp.json()["branch"]["status"] == "active"

                # 8. Policy versioning: update increments version to 2.
                pol_res = owner_client.put(
                    f"/api/v1/organizations/{org_a_id}/branches/{branch_a_id}/venue/policies",
                    headers={CSRF_HEADER_NAME: csrf},
                    json={
                        "policies": [
                            {
                                "policy_type": "cancellation",
                                "settings": {"summary": "12h notice updated"},
                            }
                        ]
                    },
                )
                assert pol_res.status_code == 200
                assert pol_res.json()[0]["version"] == 2

                # 9. Cross-org owner isolation check: Owner Two cannot read Org A venue or asset!
                other_client = TestClient(app)
                o2_login = other_client.post(
                    "/api/v1/auth/login", json={"email": other_email, "password": password}
                )
                o2_csrf = o2_login.cookies[CSRF_TOKEN_COOKIE]
                o2_org = other_client.post(
                    "/api/v1/onboarding/organization",
                    headers={CSRF_HEADER_NAME: o2_csrf},
                    json={**org_payload, "slug": slug_b, "idempotency_key": f"idemp2-{tag}"},
                )
                assert o2_org.status_code == 201
                assert (
                    other_client.get(
                        f"/api/v1/organizations/{org_a_id}/branches/{branch_a_id}/venue"
                    ).status_code
                    == 403
                )
                assert (
                    other_client.get(
                        f"/api/v1/organizations/{org_a_id}/assets/{asset_id}"
                    ).status_code
                    == 403
                )

                # 10. Staff member can read venue (venue.read) but CANNOT mutate hours/policies!
                inv = owner_client.post(
                    f"/api/v1/organizations/{org_a_id}/memberships",
                    headers={CSRF_HEADER_NAME: csrf},
                    json={
                        "email": staff_email,
                        "role_keys": ["staff"],
                        "all_branches": False,
                        "branch_ids": [branch_a_id],
                    },
                )
                assert inv.status_code == 201
                m_id = inv.json()["id"]

                staff_client = TestClient(app)
                s_login = staff_client.post(
                    "/api/v1/auth/login", json={"email": staff_email, "password": password}
                )
                s_csrf = s_login.cookies[CSRF_TOKEN_COOKIE]
                assert (
                    staff_client.post(
                        f"/api/v1/organizations/{org_a_id}/memberships/{m_id}/accept",
                        headers={CSRF_HEADER_NAME: s_csrf},
                    ).status_code
                    == 200
                )
                assert (
                    staff_client.get(
                        f"/api/v1/organizations/{org_a_id}/branches/{branch_a_id}/venue"
                    ).status_code
                    == 200
                )
                assert (
                    staff_client.put(
                        f"/api/v1/organizations/{org_a_id}/branches/{branch_a_id}/venue/hours",
                        headers={CSRF_HEADER_NAME: s_csrf},
                        json={"intervals": [{"day_of_week": 0, "is_closed": True}]},
                    ).status_code
                    == 403
                )

                # 11. Honest unconfigured storage adapter returns 503.
                app.state.storage_provider = NullStorageProvider()
                unconf = owner_client.post(
                    "/api/v1/onboarding/brand/logo",
                    headers={CSRF_HEADER_NAME: csrf},
                    files={"file": ("logo.png", _MINIMAL_PNG, "image/png")},
                )
                assert unconf.status_code == 503

                # 12. Verify onboarding & venue audit events recorded.
                owner_engine = create_engine(owner_url, future=True)
                try:
                    with owner_engine.connect() as conn:
                        actions = {
                            r[0]
                            for r in conn.execute(
                                text(
                                    "SELECT action FROM audit_events WHERE organization_id = :oid"
                                ),
                                {"oid": org_a_id},
                            ).all()
                        }
                        assert "organization.created" in actions
                        assert "brand.created" in actions
                        assert "brand.logo_uploaded" in actions
                        assert "branch.created" in actions
                        assert "venue.profile_updated" in actions
                        assert "venue.operating_hours_updated" in actions
                        assert "venue.service_modes_updated" in actions
                        assert "venue.policies_updated" in actions
                        assert "onboarding.completed" in actions
                finally:
                    owner_engine.dispose()
        finally:
            _cleanup(owner_url, [owner_email, other_email, staff_email], [slug_a, slug_b])
