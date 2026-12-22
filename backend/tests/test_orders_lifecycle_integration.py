"""Live PostgreSQL + Redis integration tests for Step 7 cart, ordering & lifecycle engine."""

from __future__ import annotations

import os
import uuid
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

from app.core.security import CSRF_HEADER_NAME, CSRF_TOKEN_COOKIE, GUEST_CSRF_COOKIE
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


def _csrf(client: TestClient, name: str = CSRF_TOKEN_COOKIE) -> dict[str, str]:
    tok = client.cookies.get(name, "")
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
                        "DELETE FROM order_events WHERE organization_id = :oid",
                        "DELETE FROM order_cancellations WHERE organization_id = :oid",
                        "DELETE FROM order_items WHERE organization_id = :oid",
                        "DELETE FROM orders WHERE organization_id = :oid",
                        "DELETE FROM order_sequences WHERE organization_id = :oid",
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
    assert client.post("/api/v1/auth/verify-email", json={"token": token}).status_code == 200
    assert client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    ).status_code == 200
    return _csrf(client)


def _setup_venue_menu_qr(
    client: TestClient, headers: dict[str, str], *, tag: str
) -> tuple[str, str, str, str]:
    org_id = client.post(
        "/api/v1/onboarding/organization",
        headers=headers,
        json={
            "legal_name": f"Ord Bistro {tag}",
            "display_name": f"Ord Bistro {tag}",
            "slug": f"ord-org-{tag}",
            "country_code": "IN",
            "timezone": "Asia/Kolkata",
            "default_language": "en-IN",
            "default_currency": "INR",
        },
    ).json()["organization"]["id"]
    client.put(
        "/api/v1/onboarding/brand",
        headers=headers,
        json={"name": f"Atelier {tag}", "slug": f"ord-brand-{tag}"},
    )
    branch_id = client.post(
        "/api/v1/onboarding/branch",
        headers=headers,
        json={
            "name": "Main",
            "branch_code": f"main-{tag}",
            "address_line_1": "10 Lavelle Rd",
            "city": "Bengaluru",
            "state_region": "Karnataka",
            "postal_code": "560001",
            "country_code": "IN",
            "timezone": "Asia/Kolkata",
            "currency_code": "INR",
        },
    ).json()["branch"]["id"]
    client.put(
        "/api/v1/onboarding/venue",
        headers=headers,
        json={
            "profile": {
                "restaurant_category": "Dining",
                "cuisine_categories": ["Modern"],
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
                        "open_time": "11:00:00",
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
    assert client.post("/api/v1/onboarding/complete", headers=headers).status_code == 200

    menu = client.post(
        f"/api/v1/organizations/{org_id}/menus",
        headers=headers,
        json={
            "name": "All-Day",
            "menu_type": "all_day",
            "timezone": "Asia/Kolkata",
            "currency_code": "INR",
        },
    ).json()
    menu_id = menu["id"]
    client.put(
        f"/api/v1/organizations/{org_id}/menus/{menu_id}/branches",
        headers=headers,
        json={"assignments": [{"branch_id": branch_id, "is_active": True}]},
    )
    cat = client.post(
        f"/api/v1/organizations/{org_id}/menus/{menu_id}/categories",
        headers=headers,
        json={"name": "Mains"},
    ).json()
    mod = client.post(
        f"/api/v1/organizations/{org_id}/modifier-groups",
        headers=headers,
        json={
            "name": "Spice",
            "selection_type": "single",
            "is_required": True,
            "min_selections": 1,
            "max_selections": 1,
            "options": [
                {"name": "Mild", "price_adjustment": "0.00", "is_default": True},
                {"name": "Hot", "price_adjustment": "30.00"},
            ],
        },
    ).json()
    item = client.post(
        f"/api/v1/organizations/{org_id}/menus/{menu_id}/items",
        headers=headers,
        json={
            "category_id": cat["id"],
            "name": "Pasta",
            "has_variants": False,
            "base_price": "400.00",
            "modifier_group_ids": [mod["id"]],
        },
    ).json()
    # Apply branch price override
    client.put(
        f"/api/v1/organizations/{org_id}/menus/{menu_id}/items/{item['id']}/branch-overrides/{branch_id}",
        headers=headers,
        json={"availability_status": "available", "price_override": "420.50"},
    )
    m_cur = client.get(
        f"/api/v1/organizations/{org_id}/menus/{menu_id}", headers=headers
    ).json()
    pub = client.post(
        f"/api/v1/organizations/{org_id}/menus/{menu_id}/publish",
        headers=headers,
        json={"expected_version": m_cur["version"], "notes": "v1"},
    )
    assert pub.status_code == 201, pub.text

    tbl = client.post(
        f"/api/v1/organizations/{org_id}/branches/{branch_id}/tables",
        headers=headers,
        json={"table_code": "T-12", "label": "Table 12"},
    ).json()
    qr = client.post(
        f"/api/v1/organizations/{org_id}/branches/{branch_id}/qr-codes",
        headers=headers,
        json={"target_type": "table", "table_id": tbl["id"]},
    ).json()
    return org_id, branch_id, menu_id, qr["raw_token"]


@pytest.mark.integration
def test_orders_cart_confirmation_cancellation_privacy_and_rls() -> None:
    app_url, owner_url, redis_url = _require_live_env()
    tag = uuid.uuid4().hex[:8]
    owner_email = f"ord-owner-{tag}@mysa.test"
    pw = f"MysaOrd!{tag}9Z"
    slugs = [f"ord-org-{tag}"]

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
            TestClient(app) as c_g1,
            TestClient(app) as c_g2,
        ):
            h_owner = _register_verify_login(
                c_owner, email_capture, email=owner_email, password=pw, name="Ord Owner"
            )
            org_id, branch_id, menu_id, raw_qr = _setup_venue_menu_qr(
                c_owner, h_owner, tag=tag
            )

            # Both guests scan the SAME table QR -> independent sessions
            r1 = c_g1.post(f"/api/v1/public/qr/{raw_qr}/resolve").json()
            r2 = c_g2.post(f"/api/v1/public/qr/{raw_qr}/resolve").json()
            assert r1["public_reference"] != r2["public_reference"]
            hg1 = _csrf(c_g1, GUEST_CSRF_COOKIE)
            hg2 = _csrf(c_g2, GUEST_CSRF_COOKIE)

            menu_g1 = c_g1.get(f"/api/v1/public/menu/{r1['public_reference']}").json()
            pasta = menu_g1["menu"]["categories"][0]["items"][0]
            hot_opt = [o for o in pasta["modifier_groups"][0]["options"] if o["name"] == "Hot"][0]

            # 1. Cart validation enforces required modifier and stale menu version
            missing_mod = c_g1.post(
                "/api/v1/public/orders/cart/validate",
                headers=hg1,
                json={
                    "expected_menu_version_number": 1,
                    "lines": [{"item_ref": pasta["item_ref"], "quantity": 2}],
                },
            )
            assert missing_mod.status_code == 422
            assert missing_mod.json()["code"] == "modifier_required"

            stale_ver = c_g1.post(
                "/api/v1/public/orders/cart/validate",
                headers=hg1,
                json={
                    "expected_menu_version_number": 99,
                    "lines": [
                        {
                            "item_ref": pasta["item_ref"],
                            "modifier_option_refs": [hot_opt["option_ref"]],
                            "quantity": 1,
                        }
                    ],
                },
            )
            assert stale_ver.status_code == 409
            assert stale_ver.json()["code"] == "stale_menu_version"

            # Valid cart uses authoritative branch override (420.50) + modifier (30.00) = 450.50
            val_ok = c_g1.post(
                "/api/v1/public/orders/cart/validate",
                headers=hg1,
                json={
                    "expected_menu_version_number": 1,
                    "lines": [
                        {
                            "item_ref": pasta["item_ref"],
                            "modifier_option_refs": [hot_opt["option_ref"]],
                            "quantity": 3,
                            "note": "Al dente",
                        }
                    ],
                },
            )
            assert val_ok.status_code == 200, val_ok.text
            assert val_ok.json()["subtotal_amount"] == "1351.50"
            assert val_ok.json()["tax_amount"] == "0.00"
            assert val_ok.json()["tax_configured"] is False

            # 2. Submit order idempotently -> awaiting_confirmation (NOT dispatched!)
            sub_payload = {
                "idempotency_key": f"submit-{tag}-001",
                "expected_menu_version_number": 1,
                "lines": [
                    {
                        "item_ref": pasta["item_ref"],
                        "modifier_option_refs": [hot_opt["option_ref"]],
                        "quantity": 3,
                        "note": "Al dente",
                    }
                ],
                "customer_note": "Serve together",
            }
            o1 = c_g1.post("/api/v1/public/orders", headers=hg1, json=sub_payload)
            assert o1.status_code == 201, o1.text
            order_ref = o1.json()["order_ref"]
            assert o1.json()["status"] == "awaiting_confirmation"
            assert o1.json()["confirmed_at"] is None
            assert o1.json()["subtotal_amount"] == "1351.50"

            # Retry with same idempotency_key returns SAME order (no duplicate!)
            o1_dup = c_g1.post("/api/v1/public/orders", headers=hg1, json=sub_payload)
            assert o1_dup.status_code == 201
            assert o1_dup.json()["order_ref"] == order_ref

            # Staff CANNOT dispatch before explicit customer confirmation!
            staff_orders = c_owner.get(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/orders",
                headers=h_owner,
            ).json()
            assert len(staff_orders) == 1
            staff_ord_id = staff_orders[0]["id"]
            staff_item_id = staff_orders[0]["items"][0]["id"]
            bad_disp = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/orders/{staff_ord_id}/items/{staff_item_id}/dispatch",
                headers=h_owner,
                json={"quantity": 1},
            )
            assert bad_disp.status_code == 409
            assert bad_disp.json()["code"] == "order_not_confirmed"

            # Guest CANNOT access staff dispatch endpoint
            assert c_g1.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/orders/{staff_ord_id}/items/{staff_item_id}/dispatch",
                headers=hg1,
                json={"quantity": 1},
            ).status_code == 401

            # 3. Guest 2 cannot view or cancel Guest 1's order
            assert c_g2.get(f"/api/v1/public/orders/{order_ref}").status_code == 404
            assert c_g2.get("/api/v1/public/orders").json() == []
            assert (
                c_g2.post(
                    f"/api/v1/public/orders/{order_ref}/confirm", headers=hg2
                ).status_code
                == 404
            )

            # 4. Explicit customer confirmation sets server-UTC 2-min deadline
            conf = c_g1.post(f"/api/v1/public/orders/{order_ref}/confirm", headers=hg1)
            assert conf.status_code == 200, conf.text
            assert conf.json()["status"] == "confirmed"
            assert conf.json()["cancellation_deadline_at"] is not None
            item_ref = conf.json()["items"][0]["item_ref"]
            assert conf.json()["items"][0]["quantity_cancellable"] == 3

            # 5. Partial direct cancellation (1 of 3) within window + idempotent retry
            cancel_payload = {
                "idempotency_key": f"cancel-{tag}-001",
                "quantity": 1,
                "reason": "Changed mind",
            }
            c_part = c_g1.post(
                f"/api/v1/public/orders/{order_ref}/items/{item_ref}/cancel",
                headers=hg1,
                json=cancel_payload,
            )
            assert c_part.status_code == 200, c_part.text
            assert c_part.json()["status"] == "partially_cancelled"
            assert c_part.json()["items"][0]["quantity_cancelled"] == 1
            assert c_part.json()["items"][0]["quantity_cancellable"] == 2
            assert c_part.json()["subtotal_amount"] == "901.00"

            # Retry does NOT double-cancel
            c_part_dup = c_g1.post(
                f"/api/v1/public/orders/{order_ref}/items/{item_ref}/cancel",
                headers=hg1,
                json=cancel_payload,
            )
            assert c_part_dup.status_code == 200
            assert c_part_dup.json()["items"][0]["quantity_cancelled"] == 1

            # 6. Staff dispatches 1 of remaining 2 -> only 1 remains cancellable
            disp_ok = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/orders/{staff_ord_id}/items/{staff_item_id}/dispatch",
                headers=h_owner,
                json={"quantity": 1},
            )
            assert disp_ok.status_code == 200, disp_ok.text
            assert disp_ok.json()["items"][0]["quantity_dispatched"] == 1

            # Customer cannot cancel 2 units (only 1 undispatched remains!)
            over_cancel = c_g1.post(
                f"/api/v1/public/orders/{order_ref}/items/{item_ref}/cancel",
                headers=hg1,
                json={"idempotency_key": f"cancel-{tag}-over", "quantity": 2},
            )
            assert over_cancel.status_code == 409
            assert over_cancel.json()["code"] == "quantity_not_cancellable"

            # 7. Simulate expired 2-minute window via controlled DB timestamp shift (no sleep!)
            owner_eng = create_engine(owner_url, future=True)
            try:
                with owner_eng.begin() as conn:
                    conn.execute(text("SELECT set_config('app.scope', 'platform', true)"))
                    conn.execute(
                        text(
                            "UPDATE order_items SET cancellation_deadline_at = "
                            "now() - interval '10 seconds' WHERE order_id = :oid"
                        ),
                        {"oid": staff_ord_id},
                    )
            finally:
                owner_eng.dispose()

            expired = c_g1.post(
                f"/api/v1/public/orders/{order_ref}/items/{item_ref}/cancel",
                headers=hg1,
                json={"idempotency_key": f"cancel-{tag}-exp", "quantity": 1},
            )
            assert expired.status_code == 409
            assert expired.json()["code"] == "cancellation_window_expired"

            # 8. Post-dispatch cancellation request does NOT alter live order until staff review
            req_resp = c_g1.post(
                f"/api/v1/public/orders/{order_ref}/items/{item_ref}/cancellation-request",
                headers=hg1,
                json={
                    "idempotency_key": f"creq-{tag}-001",
                    "quantity": 1,
                    "reason": "Guest had to leave",
                },
            )
            assert req_resp.status_code == 200, req_resp.text
            assert req_resp.json()["items"][0]["quantity_cancelled"] == 1

            # Staff approves the post-dispatch request -> quantity_cancelled becomes 2
            owner_eng = create_engine(owner_url, future=True)
            try:
                with owner_eng.connect() as conn:
                    conn.execute(text("SELECT set_config('app.scope', 'platform', true)"))
                    cancel_id = str(
                        conn.execute(
                            text(
                                "SELECT id FROM order_cancellations "
                                "WHERE order_id = :oid AND status = 'pending_review'"
                            ),
                            {"oid": staff_ord_id},
                        ).scalar_one()
                    )
            finally:
                owner_eng.dispose()

            rev = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/orders/{staff_ord_id}/cancellations/{cancel_id}/review",
                headers=h_owner,
                json={"decision": "approve", "quantity_approved": 1, "review_note": "Approved"},
            )
            assert rev.status_code == 200, rev.text
            assert rev.json()["items"][0]["quantity_cancelled"] == 2

            # 9. order_events is append-only (UPDATE/DELETE denied for mysa_app) + RLS fail-closed
            app_eng = create_engine(app_url, future=True)
            try:
                with app_eng.connect() as conn:
                    assert conn.execute(text("SELECT count(*) FROM orders")).scalar_one() == 0
                with pytest.raises(ProgrammingError), app_eng.begin() as conn:
                    conn.execute(text("SELECT set_config('app.scope', 'organization', true)"))
                    conn.execute(
                        text("SELECT set_config('app.organization_id', :oid, true)"),
                        {"oid": org_id},
                    )
                    conn.execute(
                        text("UPDATE order_events SET reason = 'tampered' WHERE order_id = :o"),
                        {"o": staff_ord_id},
                    )
            finally:
                app_eng.dispose()
    finally:
        _cleanup(owner_url, [owner_email], slugs)
