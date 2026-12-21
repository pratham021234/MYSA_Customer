"""Live PostgreSQL + Redis integration tests for Step 5 WHITE Menu & Catalog domain."""

from __future__ import annotations

import os
import uuid
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

from app.core.security import CSRF_HEADER_NAME, CSRF_TOKEN_COOKIE
from app.main import create_app
from app.services.email import EmailDeliveryResult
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


def _csrf_headers(client: TestClient) -> dict[str, str]:
    tok = client.cookies.get(CSRF_TOKEN_COOKIE, "")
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


def _onboard_org_and_branch(
    client: TestClient, headers: dict[str, str], *, tag: str
) -> tuple[str, str]:
    r = client.post(
        "/api/v1/onboarding/organization",
        headers=headers,
        json={
            "legal_name": f"Cafe {tag} Pvt Ltd",
            "display_name": f"Cafe {tag}",
            "slug": f"menu-org-{tag}",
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
        json={"name": f"Brand {tag}", "slug": f"menu-brand-{tag}"},
    )
    assert br.status_code == 200, br.text

    b = client.post(
        "/api/v1/onboarding/branch",
        headers=headers,
        json={
            "name": f"Main Venue {tag}",
            "branch_code": f"main-{tag}",
            "address_line_1": "12 MG Road",
            "city": "Bengaluru",
            "state_region": "Karnataka",
            "postal_code": "560001",
            "country_code": "IN",
            "timezone": "Asia/Kolkata",
            "currency_code": "INR",
        },
    )
    assert b.status_code == 201, b.text
    branch_id = b.json()["branch"]["id"]
    return org_id, branch_id


@pytest.mark.integration
def test_menu_catalog_full_lifecycle_versioning_and_security() -> None:
    app_url, owner_url, redis_url = _require_live_env()
    tag = uuid.uuid4().hex[:8]
    owner_email = f"menu-owner-{tag}@mysa.test"
    other_email = f"menu-other-{tag}@mysa.test"
    staff_email = f"menu-staff-{tag}@mysa.test"
    pw = f"MysaMenu!{tag}9Z"
    slugs = [f"menu-org-{tag}", f"menu-org-b-{tag}"]

    settings = make_test_settings(
        APP_ENV="test",
        DATABASE_URL=app_url,
        MIGRATION_DATABASE_URL=owner_url,
        REDIS_URL=redis_url,
        STORAGE_PROVIDER="none",
    )
    email_capture = _CapturingEmail()
    app = create_app(settings)
    app.state.email_provider = email_capture

    try:
        with TestClient(app) as c_owner, TestClient(app) as c_other, TestClient(app) as c_staff:
            h_owner = _register_verify_login(
                c_owner, email_capture, email=owner_email, password=pw, name="Menu Owner"
            )
            org_a, branch_a = _onboard_org_and_branch(c_owner, h_owner, tag=tag)

            h_other = _register_verify_login(
                c_other, email_capture, email=other_email, password=pw, name="Other Owner"
            )
            org_b, branch_b = _onboard_org_and_branch(c_other, h_other, tag=f"b-{tag}")

            # 1. Create menu in org A
            m_resp = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus",
                headers=h_owner,
                json={
                    "name": "All-Day Dining",
                    "description": "Seasonal menu",
                    "menu_type": "all_day",
                    "locale": "en-IN",
                    "timezone": "Asia/Kolkata",
                    "currency_code": "INR",
                },
            )
            assert m_resp.status_code == 201, m_resp.text
            menu = m_resp.json()
            menu_id = menu["id"]
            assert menu["status"] == "draft"
            assert menu["version"] == 1

            # 2. Publishing an empty draft fails validation (422) without creating versions
            bad_pub = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/publish",
                headers=h_owner,
                json={"expected_version": 1},
            )
            assert bad_pub.status_code == 422, bad_pub.text
            assert bad_pub.json()["code"] == "menu_validation_failed"

            # 3. Create two categories & reorder them
            cat1 = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/categories",
                headers=h_owner,
                json={"name": "Mains", "display_order": 0},
            )
            cat2 = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/categories",
                headers=h_owner,
                json={"name": "Starters", "display_order": 1},
            )
            assert cat1.status_code == 201 and cat2.status_code == 201
            cat1_id, cat2_id = cat1.json()["id"], cat2.json()["id"]

            reord = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/categories/reorder",
                headers=h_owner,
                json={
                    "items": [
                        {"category_id": cat2_id, "display_order": 0},
                        {"category_id": cat1_id, "display_order": 1},
                    ]
                },
            )
            assert reord.status_code == 200, reord.text
            assert [c["id"] for c in reord.json()] == [cat2_id, cat1_id]

            # 4. Pricing exclusivity & allergen validation
            ambiguous = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items",
                headers=h_owner,
                json={
                    "category_id": cat2_id,
                    "name": "Bad Pricing Dish",
                    "has_variants": True,
                    "base_price": "100.00",
                },
            )
            assert ambiguous.status_code == 422

            bad_allergen = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items",
                headers=h_owner,
                json={
                    "category_id": cat2_id,
                    "name": "Missing Allergen Code",
                    "has_variants": False,
                    "base_price": "150.00",
                    "allergen_status": "declared",
                    "allergen_codes": [],
                },
            )
            assert bad_allergen.status_code == 422

            # 5. Modifier rule validation & creation
            bad_mod = c_owner.post(
                f"/api/v1/organizations/{org_a}/modifier-groups",
                headers=h_owner,
                json={
                    "name": "Invalid Single",
                    "selection_type": "single",
                    "min_selections": 0,
                    "max_selections": 2,
                },
            )
            assert bad_mod.status_code == 422

            mod_resp = c_owner.post(
                f"/api/v1/organizations/{org_a}/modifier-groups",
                headers=h_owner,
                json={
                    "name": "Spice Level",
                    "selection_type": "single",
                    "is_required": True,
                    "min_selections": 1,
                    "max_selections": 1,
                    "options": [
                        {"name": "Mild", "price_adjustment": "0.00", "is_default": True},
                        {"name": "Extra Hot", "price_adjustment": "25.50"},
                    ],
                },
            )
            assert mod_resp.status_code == 201, mod_resp.text
            mod_id = mod_resp.json()["id"]

            # 6. Create base-priced item and variant-priced item with modifiers & allergens
            it1 = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items",
                headers=h_owner,
                json={
                    "category_id": cat2_id,
                    "name": "Truffle Fries",
                    "short_description": "Crisp hand-cut fries",
                    "sku": f"TF-{tag}",
                    "has_variants": False,
                    "base_price": "320.50",
                    "dietary_labels": ["vegetarian", "gluten_free"],
                    "allergen_status": "declared",
                    "allergen_codes": ["milk"],
                    "modifier_group_ids": [mod_id],
                },
            )
            assert it1.status_code == 201, it1.text
            item1 = it1.json()
            assert Decimal(str(item1["base_price"])) == Decimal("320.50")

            # Duplicate SKU rejected
            dup_sku = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items",
                headers=h_owner,
                json={
                    "category_id": cat2_id,
                    "name": "Duplicate SKU Item",
                    "sku": f"TF-{tag}",
                    "has_variants": False,
                    "base_price": "100.00",
                },
            )
            assert dup_sku.status_code == 409

            it2 = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items",
                headers=h_owner,
                json={
                    "category_id": cat1_id,
                    "name": "Wood-Fired Margherita",
                    "has_variants": True,
                    "base_price": None,
                    "dietary_labels": ["vegetarian"],
                    "allergen_status": "unknown",
                    "variants": [
                        {"name": "Regular", "price": "450.00", "is_default": True},
                        {"name": "Large", "price": "620.75"},
                    ],
                },
            )
            assert it2.status_code == 201, it2.text
            item2_id = it2.json()["id"]

            # 7. Storage unconfigured honestly returns 503
            img_resp = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items/{item1['id']}/image",
                headers=h_owner,
                files={"file": ("dish.png", _MINIMAL_PNG, "image/png")},
            )
            assert img_resp.status_code == 503

            # 8. Branch assignment: own branch allowed, cross-org branch rejected
            bad_br = c_owner.put(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/branches",
                headers=h_owner,
                json={"assignments": [{"branch_id": branch_b, "is_active": True}]},
            )
            assert bad_br.status_code == 422

            ok_br = c_owner.put(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/branches",
                headers=h_owner,
                json={"assignments": [{"branch_id": branch_a, "is_active": True}]},
            )
            assert ok_br.status_code == 200, ok_br.text

            # Branch override
            ovr = c_owner.put(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items/{item1['id']}/branch-overrides/{branch_a}",
                headers=h_owner,
                json={
                    "availability_status": "temporarily_unavailable",
                    "availability_reason": "Prep delay",
                    "price_override": "340.00",
                },
            )
            assert ovr.status_code == 200, ovr.text

            # 9. Preview & Publish v1
            prev = c_owner.get(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/preview",
                headers=h_owner,
            )
            assert prev.status_code == 200
            assert prev.json()["is_publishable"] is True
            current_menu_ver = prev.json()["menu"]["version"]

            pub1 = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/publish",
                headers=h_owner,
                json={"expected_version": current_menu_ver, "notes": "Launch v1"},
            )
            assert pub1.status_code == 201, pub1.text
            ver1 = pub1.json()
            assert ver1["version_number"] == 1
            assert ver1["snapshot"]["categories"][0]["items"][0]["base_price"] == "320.50"

            # Optimistic concurrency conflict on stale version
            stale_pub = c_owner.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/publish",
                headers=h_owner,
                json={"expected_version": current_menu_ver},
            )
            assert stale_pub.status_code == 409
            assert stale_pub.json()["code"] == "version_conflict"

            # 10. Draft edits do NOT mutate published v1 snapshot!
            upd_it = c_owner.patch(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items/{item1['id']}",
                headers=h_owner,
                json={"expected_version": item1["version"], "base_price": "399.00"},
            )
            assert upd_it.status_code == 200, upd_it.text
            # Stale item edit fails with 409
            stale_it = c_owner.patch(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items/{item1['id']}",
                headers=h_owner,
                json={"expected_version": item1["version"], "base_price": "410.00"},
            )
            assert stale_it.status_code == 409

            v1_recheck = c_owner.get(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/versions/{ver1['id']}",
                headers=h_owner,
            )
            assert v1_recheck.status_code == 200
            snap_item = v1_recheck.json()["snapshot"]["categories"][0]["items"][0]
            assert snap_item["base_price"] == "320.50"

            # 11. Cross-org tenant isolation (API)
            cross_read = c_other.get(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}", headers=h_other
            )
            assert cross_read.status_code == 403
            cross_list = c_other.get(
                f"/api/v1/organizations/{org_b}/menus", headers=h_other
            )
            assert cross_list.status_code == 200
            assert cross_list.json()["total"] == 0

            # 12. Staff permissions: menu.read allowed, create/pricing/publish denied
            h_staff = _register_verify_login(
                c_staff, email_capture, email=staff_email, password=pw, name="Staff User"
            )
            invite = c_owner.post(
                f"/api/v1/organizations/{org_a}/memberships",
                headers=h_owner,
                json={
                    "email": staff_email,
                    "role_keys": ["staff"],
                    "all_branches": True,
                },
            )
            assert invite.status_code == 201, invite.text
            membership_id = invite.json()["id"]

            # Pending invitation must NOT grant access yet.
            assert c_staff.get(
                f"/api/v1/organizations/{org_a}/menus", headers=h_staff
            ).status_code == 403

            # Accept invitation as the invited staff member.
            acc = c_staff.post(
                f"/api/v1/organizations/{org_a}/memberships/{membership_id}/accept",
                headers=h_staff,
            )
            assert acc.status_code == 200, acc.text

            assert c_staff.get(
                f"/api/v1/organizations/{org_a}/menus", headers=h_staff
            ).status_code == 200
            assert c_staff.post(
                f"/api/v1/organizations/{org_a}/menus",
                headers=h_staff,
                json={
                    "name": "Unauthorized Menu",
                    "timezone": "Asia/Kolkata",
                    "currency_code": "INR",
                },
            ).status_code == 403
            assert c_staff.post(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/publish",
                headers=h_staff,
                json={"expected_version": current_menu_ver + 1},
            ).status_code == 403
            assert c_staff.patch(
                f"/api/v1/organizations/{org_a}/menus/{menu_id}/items/{item2_id}",
                headers=h_staff,
                json={"expected_version": 1, "base_price": "99.00"},
            ).status_code == 403

            # Revoked membership immediately loses access
            revoke = c_owner.patch(
                f"/api/v1/organizations/{org_a}/memberships/{membership_id}",
                headers=h_owner,
                json={"status": "revoked"},
            )
            assert revoke.status_code == 200, revoke.text
            assert c_staff.get(
                f"/api/v1/organizations/{org_a}/menus", headers=h_staff
            ).status_code == 403

            # 13. Direct RLS & immutability check using restricted mysa_app role
            app_eng = create_engine(app_url, future=True)
            try:
                # Fail-closed without tenant context
                with app_eng.connect() as conn:
                    assert conn.execute(text("SELECT count(*) FROM menus")).scalar_one() == 0
                # Cross-org RLS sees zero rows from org A
                with app_eng.begin() as conn:
                    conn.execute(text("SELECT set_config('app.scope', 'organization', true)"))
                    conn.execute(
                        text("SELECT set_config('app.organization_id', :oid, true)"),
                        {"oid": org_b},
                    )
                    assert conn.execute(
                        text("SELECT count(*) FROM menus WHERE id = :mid"), {"mid": menu_id}
                    ).scalar_one() == 0
                # menu_versions is append-only (UPDATE and DELETE denied for mysa_app)
                with pytest.raises(ProgrammingError), app_eng.begin() as conn:
                    conn.execute(text("SELECT set_config('app.scope', 'organization', true)"))
                    conn.execute(
                        text("SELECT set_config('app.organization_id', :oid, true)"),
                        {"oid": org_a},
                    )
                    conn.execute(
                        text("UPDATE menu_versions SET notes = 'tampered' WHERE id = :vid"),
                        {"vid": ver1["id"]},
                    )
                with pytest.raises(ProgrammingError), app_eng.begin() as conn:
                    conn.execute(text("SELECT set_config('app.scope', 'organization', true)"))
                    conn.execute(
                        text("SELECT set_config('app.organization_id', :oid, true)"),
                        {"oid": org_a},
                    )
                    conn.execute(
                        text("DELETE FROM menu_versions WHERE id = :vid"),
                        {"vid": ver1["id"]},
                    )
            finally:
                app_eng.dispose()

            # 14. Audit events recorded for publish & menu creation
            owner_eng = create_engine(owner_url, future=True)
            try:
                with owner_eng.connect() as conn:
                    conn.execute(text("SELECT set_config('app.scope', 'platform', true)"))
                    actions = {
                        r[0]
                        for r in conn.execute(
                            text(
                                "SELECT action FROM audit_events WHERE organization_id = :oid"
                            ),
                            {"oid": org_a},
                        ).fetchall()
                    }
                assert "menu.created" in actions
                assert "menu.published" in actions
                assert "menu.item.created" in actions
                assert "menu.branch_assigned" in actions
            finally:
                owner_eng.dispose()
    finally:
        _cleanup(owner_url, [owner_email, other_email, staff_email], slugs)
