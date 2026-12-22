"""Live PostgreSQL + Redis integration tests for Step 6 QR, tables, guest sessions & menu."""

from __future__ import annotations

import os
import uuid
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text

from app.core.security import CSRF_HEADER_NAME, CSRF_TOKEN_COOKIE, GUEST_CSRF_COOKIE, hash_token
from app.main import create_app
from app.services.email import EmailDeliveryResult
from tests.conftest import make_test_settings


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


def _csrf_headers(client: TestClient, cookie_name: str = CSRF_TOKEN_COOKIE) -> dict[str, str]:
    tok = client.cookies.get(cookie_name, "")
    return {CSRF_HEADER_NAME: tok} if tok else {}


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
                        "DELETE FROM guest_sessions WHERE organization_id = :oid",
                        "UPDATE qr_identities SET rotated_from_qr_id = NULL "
                        "WHERE organization_id = :oid",
                        "DELETE FROM qr_identities WHERE organization_id = :oid",
                        "DELETE FROM dining_tables WHERE organization_id = :oid",
                        "UPDATE menus SET current_published_version_id = NULL "
                        "WHERE organization_id = :oid",
                        "DELETE FROM menu_versions WHERE organization_id = :oid",
                        "DELETE FROM menu_item_branch_overrides WHERE organization_id = :oid",
                        "DELETE FROM menu_item_modifier_groups WHERE organization_id = :oid",
                        "DELETE FROM menu_item_variants WHERE organization_id = :oid",
                        "DELETE FROM menu_items WHERE organization_id = :oid",
                        "DELETE FROM menu_categories WHERE organization_id = :oid",
                        "DELETE FROM menu_branch_assignments WHERE organization_id = :oid",
                        "DELETE FROM menus WHERE organization_id = :oid",
                        "DELETE FROM modifier_options WHERE organization_id = :oid",
                        "DELETE FROM modifier_groups WHERE organization_id = :oid",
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
                    for stmt in (
                        "DELETE FROM onboarding_sessions WHERE user_id = :uid",
                        "DELETE FROM audit_events WHERE entity_id = :uid",
                        "DELETE FROM audit_events WHERE organization_id IS NULL "
                        "AND actor_id = :s",
                        "DELETE FROM users WHERE id = :uid",
                    ):
                        conn.execute(text(stmt), {"uid": uid, "s": str(uid)})
    finally:
        engine.dispose()


def _register_verify_login(
    client: TestClient, email_capture: _CapturingEmail, *, email: str, password: str, name: str
) -> dict[str, str]:
    r = client.post(
        "/api/v1/auth/register",
        json={"full_name": name, "email": email, "password": password},
    )
    assert r.status_code == 202, r.text
    token = _extract_token(email_capture.urls[email])
    vr = client.post("/api/v1/auth/verify-email", json={"token": token})
    assert vr.status_code == 200, vr.text
    lr = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert lr.status_code == 200, lr.text
    return _csrf_headers(client)


def _complete_onboarding(
    client: TestClient, headers: dict[str, str], *, tag: str
) -> tuple[str, str]:
    r = client.post(
        "/api/v1/onboarding/organization",
        headers=headers,
        json={
            "legal_name": f"Bistro {tag} Pvt Ltd",
            "display_name": f"Bistro {tag}",
            "slug": f"qr-org-{tag}",
            "country_code": "IN",
            "timezone": "Asia/Kolkata",
            "default_language": "en-IN",
            "default_currency": "INR",
        },
    )
    assert r.status_code == 201, r.text
    org_id = r.json()["organization"]["id"]

    br = client.put(
        "/api/v1/onboarding/brand",
        headers=headers,
        json={"name": f"Maison {tag}", "slug": f"qr-brand-{tag}"},
    )
    assert br.status_code == 200, br.text

    b = client.post(
        "/api/v1/onboarding/branch",
        headers=headers,
        json={
            "name": f"Downtown {tag}",
            "branch_code": f"dt-{tag}",
            "address_line_1": "42 Residency Rd",
            "city": "Bengaluru",
            "state_region": "Karnataka",
            "postal_code": "560025",
            "country_code": "IN",
            "timezone": "Asia/Kolkata",
            "currency_code": "INR",
        },
    )
    assert b.status_code == 201, b.text
    branch_id = b.json()["branch"]["id"]

    v = client.put(
        "/api/v1/onboarding/venue",
        headers=headers,
        json={
            "profile": {
                "restaurant_category": "Fine Dining",
                "cuisine_categories": ["Modern European"],
                "locale": "en-IN",
                "date_format": "DD MMM YYYY",
                "time_format": "24h",
                "unit_system": "metric",
            },
            "operating_hours": {
                "intervals": [
                    {
                        "day_of_week": 0,
                        "is_closed": False,
                        "open_time": "12:00:00",
                        "close_time": "23:00:00",
                        "spans_overnight": False,
                    }
                ]
            },
            "service_modes": {
                "modes": [
                    {
                        "service_mode": "dine_in",
                        "enabled": True,
                        "availability_status": "configured",
                    }
                ]
            },
            "policies": {"policies": [{"policy_type": "cancellation", "settings": {}}]},
        },
    )
    assert v.status_code == 200, v.text

    done = client.post("/api/v1/onboarding/complete", headers=headers)
    assert done.status_code == 200, done.text
    return org_id, branch_id


@pytest.mark.integration
def test_qr_tables_sessions_published_menu_isolation_and_security() -> None:
    app_url, owner_url, redis_url = _require_live_env()
    tag = uuid.uuid4().hex[:8]
    owner_email = f"qr-owner-{tag}@mysa.test"
    other_email = f"qr-other-{tag}@mysa.test"
    staff_email = f"qr-staff-{tag}@mysa.test"
    pw = f"MysaQr!{tag}9Z"
    slugs = [f"qr-org-{tag}", f"qr-org-b-{tag}"]

    settings = make_test_settings(
        APP_ENV="test",
        DATABASE_URL=app_url,
        MIGRATION_DATABASE_URL=owner_url,
        REDIS_URL=redis_url,
    )
    email_capture = _CapturingEmail()
    app = create_app(settings)
    app.state.email_provider = email_capture

    try:
        with (
            TestClient(app) as c_owner,
            TestClient(app) as c_other,
            TestClient(app) as c_staff,
            TestClient(app) as c_guest1,
            TestClient(app) as c_guest2,
        ):
            h_owner = _register_verify_login(
                c_owner, email_capture, email=owner_email, password=pw, name="QR Owner"
            )
            org_a, branch_a = _complete_onboarding(c_owner, h_owner, tag=tag)

            h_other = _register_verify_login(
                c_other, email_capture, email=other_email, password=pw, name="Other Owner"
            )
            org_b, _branch_b = _complete_onboarding(c_other, h_other, tag=f"b-{tag}")

            # 1. Admin table creation & duplicate code rejection
            t1_resp = c_owner.post(
                f"/api/v1/organizations/{org_a}/branches/{branch_a}/tables",
                headers=h_owner,
                json={
                    "table_code": "T-01",
                    "label": "Table 1",
                    "area_section": "Patio",
                    "capacity": 4,
                },
            )
            assert t1_resp.status_code == 201, t1_resp.text
            table_id = t1_resp.json()["id"]

            dup_tbl = c_owner.post(
                f"/api/v1/organizations/{org_a}/branches/{branch_a}/tables",
                headers=h_owner,
                json={"table_code": "T-01", "label": "Dup Table"},
            )
            assert dup_tbl.status_code == 409

            # Anonymous cannot access admin QR/table endpoints
            assert c_guest1.get(
                f"/api/v1/organizations/{org_a}/branches/{branch_a}/tables"
            ).status_code == 401

            # Cross-org access denied
            assert c_other.get(
                f"/api/v1/organizations/{org_a}/branches/{branch_a}/tables", headers=h_other
            ).status_code == 403

            # 2. Generate table QR & branch QR; verify raw token is hashed at rest
            qr_resp = c_owner.post(
                f"/api/v1/organizations/{org_a}/branches/{branch_a}/qr-codes",
                headers=h_owner,
                json={"target_type": "table", "table_id": table_id, "label": "Patio T1"},
            )
            assert qr_resp.status_code == 201, qr_resp.text
            issued = qr_resp.json()
            raw_qr = issued["raw_token"]
            qr_id = issued["qr"]["id"]
            assert "<svg" in issued["qr_svg"]
            assert f"/m/{raw_qr}" in issued["public_url"]

            # List endpoint must NEVER return raw_token
            list_qrs = c_owner.get(
                f"/api/v1/organizations/{org_a}/branches/{branch_a}/qr-codes",
                headers=h_owner,
            )
            assert list_qrs.status_code == 200
            assert "raw_token" not in list_qrs.json()[0]

            # Verify hashed storage directly in DB
            owner_eng = create_engine(owner_url, future=True)
            try:
                with owner_eng.connect() as conn:
                    conn.execute(text("SELECT set_config('app.scope', 'platform', true)"))
                    stored_hash = conn.execute(
                        text("SELECT token_hash FROM qr_identities WHERE id = :qid"),
                        {"qid": qr_id},
                    ).scalar_one()
                    assert stored_hash == hash_token(raw_qr)
                    assert stored_hash != raw_qr
            finally:
                owner_eng.dispose()

            # 3. Draft menu must NOT appear before publishing
            res_before_pub = c_guest1.post(f"/api/v1/public/qr/{raw_qr}/resolve")
            assert res_before_pub.status_code == 200, res_before_pub.text
            assert res_before_pub.json()["has_published_menu"] is False
            ref1 = res_before_pub.json()["public_reference"]
            menu_no_pub = c_guest1.get(f"/api/v1/public/menu/{ref1}")
            assert menu_no_pub.status_code == 200
            assert menu_no_pub.json()["menu"] is None
            assert menu_no_pub.json()["unavailable_reason"] == "no_published_menu"

            # Create draft menu (assigned to branch) — still invisible until published
            m_resp = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus",
                headers=h_owner,
                json={
                    "name": "All-Day Dining",
                    "menu_type": "all_day",
                    "timezone": "Asia/Kolkata",
                    "currency_code": "INR",
                },
            )
            assert m_resp.status_code == 201
            menu_id = m_resp.json()["id"]
            c_owner.put(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/branches",
                headers=h_owner,
                json={"assignments": [{"branch_id": branch_a, "is_active": True}]},
            )
            cat = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/categories",
                headers=h_owner,
                json={"name": "Plates", "display_order": 0},
            ).json()
            it1 = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items",
                headers=h_owner,
                json={
                    "category_id": cat["id"],
                    "name": "Burrata",
                    "has_variants": False,
                    "base_price": "480.00",
                    "dietary_labels": ["vegetarian"],
                    "allergen_status": "declared",
                    "allergen_codes": ["milk"],
                },
            ).json()
            it_hidden = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items",
                headers=h_owner,
                json={
                    "category_id": cat["id"],
                    "name": "Hidden Branch Item",
                    "has_variants": False,
                    "base_price": "200.00",
                },
            ).json()
            # Draft not yet visible
            assert c_guest1.get(f"/api/v1/public/menu/{ref1}").json()["menu"] is None

            # Branch override hides one item and overrides price on Burrata
            c_owner.put(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items/{it_hidden['id']}/branch-overrides/{branch_a}",
                headers=h_owner,
                json={"availability_status": "available", "is_visible_override": False},
            )
            c_owner.put(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items/{it1['id']}/branch-overrides/{branch_a}",
                headers=h_owner,
                json={"availability_status": "temporarily_unavailable", "price_override": "495.00"},
            )

            # Publish v1
            menu_cur = c_owner.get(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}", headers=h_owner
            ).json()
            pub1 = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/publish",
                headers=h_owner,
                json={"expected_version": menu_cur["version"], "notes": "v1"},
            )
            assert pub1.status_code == 201, pub1.text

            # Public menu now shows published v1 with branch overrides applied & zero internal IDs
            pub_menu = c_guest1.get(f"/api/v1/public/menu/{ref1}")
            assert pub_menu.status_code == 200, pub_menu.text
            body = pub_menu.json()
            assert body["table"]["label"] == "Table 1"
            assert body["menu"]["published_version_number"] == 1
            assert "organization_id" not in body
            assert "branch_id" not in body
            items = body["menu"]["categories"][0]["items"]
            assert len(items) == 1
            assert items[0]["name"] == "Burrata"
            assert items[0]["base_price"] == "495.00"
            assert items[0]["availability_status"] == "temporarily_unavailable"
            assert "id" not in items[0]

            # Draft update must NOT mutate customer's published v1 view!
            c_owner.patch(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items/{it1['id']}",
                headers=h_owner,
                json={"expected_version": it1["version"], "name": "Draft Burrata Rename"},
            )
            recheck = c_guest1.get(f"/api/v1/public/menu/{ref1}").json()
            assert recheck["menu"]["categories"][0]["items"][0]["name"] == "Burrata"

            # 4. Two anonymous browsers scanning same QR get independent isolated sessions
            res2 = c_guest2.post(f"/api/v1/public/qr/{raw_qr}/resolve")
            assert res2.status_code == 200
            ref2 = res2.json()["public_reference"]
            assert ref2 != ref1
            # Guest 2 cannot use Guest 1's public reference
            assert c_guest2.get(f"/api/v1/public/menu/{ref1}").status_code == 401
            # Missing cookie rejected
            with TestClient(app) as c_anon:
                assert c_anon.get(f"/api/v1/public/menu/{ref1}").status_code == 401

            # 5. End guest 1 session with CSRF protection
            assert c_guest1.post("/api/v1/public/session/end").status_code == 403
            end_resp = c_guest1.post(
                "/api/v1/public/session/end",
                headers=_csrf_headers(c_guest1, GUEST_CSRF_COOKIE),
            )
            assert end_resp.status_code == 204
            assert c_guest1.get(f"/api/v1/public/menu/{ref1}").status_code == 401

            # 6. Rotate QR: old token returns 410, new token works
            rot = c_owner.post(
                f"/api/v1/organizations/{org_a}/branches/{branch_a}/qr-codes/{qr_id}/rotate",
                headers=h_owner,
            )
            assert rot.status_code == 200, rot.text
            new_qr = rot.json()["raw_token"]
            new_qr_id = rot.json()["qr"]["id"]
            assert c_guest1.post(f"/api/v1/public/qr/{raw_qr}/resolve").status_code == 410
            assert c_guest1.post(f"/api/v1/public/qr/{new_qr}/resolve").status_code == 200

            # 7. Deactivate table: active table QR returns 410 table_inactive
            deact = c_owner.post(
                f"/api/v1/organizations/{org_a}/branches/{branch_a}/tables/{table_id}/deactivate",
                headers=h_owner,
            )
            assert deact.status_code == 200
            tbl_inact = c_guest1.post(f"/api/v1/public/qr/{new_qr}/resolve")
            assert tbl_inact.status_code == 410
            assert tbl_inact.json()["code"] == "table_inactive"

            # 8. Invalid QR returns 404
            assert (
                c_guest1.post("/api/v1/public/qr/not-a-real-qr-token-at-all/resolve").status_code
                == 404
            )

            # 9. Staff permission check: table.read allowed, qr.create/qr.revoke denied
            h_staff = _register_verify_login(
                c_staff, email_capture, email=staff_email, password=pw, name="Staff"
            )
            inv = c_owner.post(
                f"/api/v1/organizations/{org_a}/memberships",
                headers=h_owner,
                json={"email": staff_email, "role_keys": ["staff"], "all_branches": True},
            ).json()
            c_staff.post(
                f"/api/v1/organizations/{org_a}/memberships/{inv['id']}/accept",
                headers=h_staff,
            )
            assert (
                c_staff.get(
                    f"/api/v1/organizations/{org_a}/branches/{branch_a}/tables", headers=h_staff
                ).status_code
                == 200
            )
            assert (
                c_staff.post(
                    f"/api/v1/organizations/{org_a}/branches/{branch_a}/qr-codes",
                    headers=h_staff,
                    json={"target_type": "branch"},
                ).status_code
                == 403
            )
            assert (
                c_staff.post(
                    f"/api/v1/organizations/{org_a}/branches/{branch_a}/qr-codes/{new_qr_id}/revoke",
                    headers=h_staff,
                ).status_code
                == 403
            )

            # 10. Direct RLS check using mysa_app: fail-closed without context + cross-org empty
            app_eng = create_engine(app_url, future=True)
            try:
                with app_eng.connect() as conn:
                    for tbl in ("dining_tables", "qr_identities", "guest_sessions"):
                        cnt = conn.execute(text(f"SELECT count(*) FROM {tbl}")).scalar_one()  # noqa: S608
                        assert cnt == 0
                with app_eng.begin() as conn:
                    conn.execute(text("SELECT set_config('app.scope', 'organization', true)"))
                    conn.execute(
                        text("SELECT set_config('app.organization_id', :oid, true)"),
                        {"oid": org_b},
                    )
                    assert conn.execute(
                        text("SELECT count(*) FROM qr_identities WHERE id = :qid"),
                        {"qid": new_qr_id},
                    ).scalar_one() == 0
                # Malformed hash input returns zero rows from SECURITY DEFINER function
                with app_eng.connect() as conn:
                    assert conn.execute(
                        text("SELECT count(*) FROM public.mysa_resolve_qr_by_hash('bad')"),
                    ).scalar_one() == 0
            finally:
                app_eng.dispose()
    finally:
        _cleanup(owner_url, [owner_email, other_email, staff_email], slugs)
