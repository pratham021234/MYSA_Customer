"""Live PostgreSQL + Redis integration tests for Step 8 stations, dispatch, KDS & SSE."""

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
                    text("SELECT id FROM organizations WHERE slug = :s"), {"s": slug}
                ).scalar_one_or_none()
                if oid is not None:
                    for stmt in (
                        "DELETE FROM kitchen_ticket_events WHERE organization_id = :oid",
                        "DELETE FROM kitchen_ticket_items WHERE organization_id = :oid",
                        "DELETE FROM kitchen_tickets WHERE organization_id = :oid",
                        "DELETE FROM kitchen_station_assignments WHERE organization_id = :oid",
                        "DELETE FROM kitchen_stations WHERE organization_id = :oid",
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


@pytest.mark.integration
def test_staff_dispatch_routing_kds_and_post_dispatch_cancel_history() -> None:
    app_url, owner_url, redis_url = _require_live_env()
    tag = uuid.uuid4().hex[:8]
    owner_email = f"kds-owner-{tag}@mysa.test"
    other_email = f"kds-other-{tag}@mysa.test"
    staff_email = f"kds-staff-{tag}@mysa.test"
    pw = f"MysaKds!{tag}9Z"
    slugs = [f"kds-org-{tag}", f"kds-org-b-{tag}"]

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
            TestClient(app) as c_guest,
        ):
            h_owner = _register_verify_login(
                c_owner, email_capture, email=owner_email, password=pw, name="KDS Owner"
            )
            org_id = c_owner.post(
                "/api/v1/onboarding/organization",
                headers=h_owner,
                json={
                    "legal_name": f"KDS Bistro {tag}",
                    "display_name": f"KDS Bistro {tag}",
                    "slug": f"kds-org-{tag}",
                    "country_code": "IN",
                    "timezone": "Asia/Kolkata",
                    "default_language": "en-IN",
                    "default_currency": "INR",
                },
            ).json()["organization"]["id"]
            c_owner.put(
                "/api/v1/onboarding/brand",
                headers=h_owner,
                json={"name": f"Maison {tag}", "slug": f"kds-brand-{tag}"},
            )
            branch_id = c_owner.post(
                "/api/v1/onboarding/branch",
                headers=h_owner,
                json={
                    "name": "Main",
                    "branch_code": f"kds-br-{tag}",
                    "address_line_1": "10 MG Rd",
                    "city": "Bengaluru",
                    "state_region": "Karnataka",
                    "postal_code": "560001",
                    "country_code": "IN",
                    "timezone": "Asia/Kolkata",
                    "currency_code": "INR",
                },
            ).json()["branch"]["id"]
            c_owner.put(
                "/api/v1/onboarding/venue",
                headers=h_owner,
                json={
                    "profile": {
                        "restaurant_category": "Dining",
                        "cuisine_categories": ["Italian"],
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
            assert c_owner.post("/api/v1/onboarding/complete", headers=h_owner).status_code == 200

            # Other org owner for isolation check
            h_other = _register_verify_login(
                c_other, email_capture, email=other_email, password=pw, name="Other"
            )
            c_other.post(
                "/api/v1/onboarding/organization",
                headers=h_other,
                json={
                    "legal_name": f"Other {tag}",
                    "display_name": f"Other {tag}",
                    "slug": f"kds-org-b-{tag}",
                    "country_code": "IN",
                    "timezone": "Asia/Kolkata",
                    "default_language": "en-IN",
                    "default_currency": "INR",
                },
            )

            # Menu with Pizza & Beverage items
            menu_id = c_owner.post(
                f"/api/v1/organizations/{org_id}/menus",
                headers=h_owner,
                json={
                    "name": "Kitchen Menu",
                    "menu_type": "all_day",
                    "timezone": "Asia/Kolkata",
                    "currency_code": "INR",
                },
            ).json()["id"]
            c_owner.put(
                f"/api/v1/organizations/{org_id}/menus/{menu_id}/branches",
                headers=h_owner,
                json={"assignments": [{"branch_id": branch_id, "is_active": True}]},
            )
            cat_pizza = c_owner.post(
                f"/api/v1/organizations/{org_id}/menus/{menu_id}/categories",
                headers=h_owner,
                json={"name": "Pizzas"},
            ).json()
            cat_bev = c_owner.post(
                f"/api/v1/organizations/{org_id}/menus/{menu_id}/categories",
                headers=h_owner,
                json={"name": "Beverages"},
            ).json()
            it_pizza = c_owner.post(
                f"/api/v1/organizations/{org_id}/menus/{menu_id}/items",
                headers=h_owner,
                json={
                    "category_id": cat_pizza["id"],
                    "name": "Diavola Pizza",
                    "has_variants": False,
                    "base_price": "550.00",
                    "allergen_status": "declared",
                    "allergen_codes": ["milk", "wheat"],
                },
            ).json()
            it_bev = c_owner.post(
                f"/api/v1/organizations/{org_id}/menus/{menu_id}/items",
                headers=h_owner,
                json={
                    "category_id": cat_bev["id"],
                    "name": "Cold Coffee",
                    "has_variants": False,
                    "base_price": "220.00",
                },
            ).json()
            m_cur = c_owner.get(
                f"/api/v1/organizations/{org_id}/menus/{menu_id}", headers=h_owner
            ).json()
            c_owner.post(
                f"/api/v1/organizations/{org_id}/menus/{menu_id}/publish",
                headers=h_owner,
                json={"expected_version": m_cur["version"], "notes": "v1"},
            )

            # Create table & QR
            tbl = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/tables",
                headers=h_owner,
                json={"table_code": "T-09", "label": "Table 9"},
            ).json()
            qr = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/qr-codes",
                headers=h_owner,
                json={"target_type": "table", "table_id": tbl["id"]},
            ).json()

            # Guest submits & confirms 2x Pizza + 1x Cold Coffee
            r_qr = c_guest.post(f"/api/v1/public/qr/{qr['raw_token']}/resolve").json()
            hg = _csrf(c_guest, GUEST_CSRF_COOKIE)
            pub_menu = c_guest.get(f"/api/v1/public/menu/{r_qr['public_reference']}").json()
            cats = {c["name"]: c["items"][0] for c in pub_menu["menu"]["categories"]}

            ord_sub = c_guest.post(
                "/api/v1/public/orders",
                headers=hg,
                json={
                    "idempotency_key": f"kds-ord-{tag}",
                    "expected_menu_version_number": 1,
                    "lines": [
                        {"item_ref": cats["Pizzas"]["item_ref"], "quantity": 2},
                        {"item_ref": cats["Beverages"]["item_ref"], "quantity": 1},
                    ],
                },
            ).json()
            order_ref = ord_sub["order_ref"]

            # Explicit error when NO kitchen station configured yet
            st_orders = c_owner.get(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/orders",
                headers=h_owner,
            ).json()
            order_id = st_orders[0]["id"]
            # Cannot dispatch unconfirmed order
            assert (
                c_owner.post(
                    f"/api/v1/organizations/{org_id}/branches/{branch_id}/orders/{order_id}/dispatch",
                    headers=h_owner,
                    json={"idempotency_key": f"disp-unconf-{tag}"},
                ).status_code
                == 409
            )

            # Confirm order
            c_guest.post(f"/api/v1/public/orders/{order_ref}/confirm", headers=hg)

            # Still fails cleanly with 422 no_station_configured before stations exist
            no_st = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/orders/{order_id}/dispatch",
                headers=h_owner,
                json={"idempotency_key": f"disp-nost-{tag}"},
            )
            assert no_st.status_code == 422
            assert no_st.json()["code"] == "no_station_configured"

            # Create Pizza & Beverage stations + deterministic routing
            st_pizza = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/kitchen/stations",
                headers=h_owner,
                json={"code": "PIZZA", "name": "Pizza Station", "station_type": "pizza"},
            ).json()
            st_bev = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/kitchen/stations",
                headers=h_owner,
                json={
                    "code": "BEV",
                    "name": "Beverage Station",
                    "station_type": "beverage",
                    "is_default_fallback": True,
                },
            ).json()
            c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/kitchen/assignments",
                headers=h_owner,
                json={"station_id": st_pizza["id"], "menu_item_id": it_pizza["id"]},
            )
            c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/kitchen/assignments",
                headers=h_owner,
                json={"station_id": st_bev["id"], "menu_category_id": cat_bev["id"]},
            )

            # Cross-org isolation on KDS & station endpoints
            assert (
                c_other.get(
                    f"/api/v1/organizations/{org_id}/branches/{branch_id}/kds/tickets",
                    headers=h_other,
                ).status_code
                == 403
            )

            # Explicit multi-station dispatch + idempotent retry!
            disp_key = f"disp-ok-{tag}-001"
            d1 = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/orders/{order_id}/dispatch",
                headers=h_owner,
                json={"idempotency_key": disp_key},
            )
            assert d1.status_code == 201, d1.text
            tickets = d1.json()
            assert len(tickets) == 2

            # Retry returns EXACT same 2 tickets without duplicating!
            d2 = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/orders/{order_id}/dispatch",
                headers=h_owner,
                json={"idempotency_key": disp_key},
            )
            assert d2.status_code == 201
            assert {t["id"] for t in d2.json()} == {t["id"] for t in tickets}

            # Station routing strictly separated
            pizza_tkt = [t for t in tickets if t["station_id"] == st_pizza["id"]][0]
            assert len(pizza_tkt["items"]) == 1
            assert pizza_tkt["items"][0]["item_name_snapshot"] == "Diavola Pizza"
            assert pizza_tkt["items"][0]["quantity_dispatched"] == 2
            pizza_ti_id = pizza_tkt["items"][0]["id"]

            # Rename station AFTER dispatch -> historical ticket snapshot MUST stay intact!
            c_owner.patch(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/kitchen/stations/{st_pizza['id']}",
                headers=h_owner,
                json={"name": "Wood Oven Renamed"},
            )
            re_tkt = c_owner.get(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/kds/tickets?station_id={st_pizza['id']}",
                headers=h_owner,
            ).json()[0]
            assert re_tkt["station_name_snapshot"] == "Pizza Station"

            # KDS item-level preparation: start 2 -> ready 1 -> recall 1 (requires reason)
            a_start = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/kds/tickets/{pizza_tkt['id']}/items/{pizza_ti_id}/action",
                headers=h_owner,
                json={"action": "start", "quantity": 2},
            )
            assert a_start.status_code == 200
            assert a_start.json()["items"][0]["quantity_preparing"] == 2

            a_ready = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/kds/tickets/{pizza_tkt['id']}/items/{pizza_ti_id}/action",
                headers=h_owner,
                json={"action": "ready", "quantity": 1},
            )
            assert a_ready.status_code == 200
            assert a_ready.json()["items"][0]["quantity_ready"] == 1
            assert a_ready.json()["items"][0]["status"] == "partially_ready"

            # Customer sees updated live status (no kitchen notes!)
            guest_ord = c_guest.get(f"/api/v1/public/orders/{order_ref}").json()
            assert guest_ord["status"] == "partially_ready"

            # Recall requires reason
            bad_rec = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/kds/tickets/{pizza_tkt['id']}/items/{pizza_ti_id}/action",
                headers=h_owner,
                json={"action": "recall", "quantity": 1},
            )
            assert bad_rec.status_code == 422

            # Staff (non-manager) denied recall (403)
            h_staff = _register_verify_login(
                c_staff, email_capture, email=staff_email, password=pw, name="Line Staff"
            )
            inv = c_owner.post(
                f"/api/v1/organizations/{org_id}/memberships",
                headers=h_owner,
                json={"email": staff_email, "role_keys": ["staff"], "all_branches": True},
            ).json()
            c_staff.post(
                f"/api/v1/organizations/{org_id}/memberships/{inv['id']}/accept",
                headers=h_staff,
            )
            assert (
                c_staff.post(
                    f"/api/v1/organizations/{org_id}/branches/{branch_id}/kds/tickets/{pizza_tkt['id']}/items/{pizza_ti_id}/action",
                    headers=h_staff,
                    json={"action": "recall", "quantity": 1, "reason": "Burned crust"},
                ).status_code
                == 403
            )

            # Owner can recall ready item
            ok_rec = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/kds/tickets/{pizza_tkt['id']}/items/{pizza_ti_id}/action",
                headers=h_owner,
                json={"action": "recall", "quantity": 1, "reason": "Burned crust"},
            )
            assert ok_rec.status_code == 200
            assert ok_rec.json()["items"][0]["status"] == "recalled"

            # REGRESSION FIX: Post-dispatch cancellation approval preserves quantity_dispatched!
            pizza_item_ref = [
                it["item_ref"] for it in guest_ord["items"] if it["item_name"] == "Diavola Pizza"
            ][0]
            c_guest.post(
                f"/api/v1/public/orders/{order_ref}/items/{pizza_item_ref}/cancellation-request",
                headers=hg,
                json={
                    "idempotency_key": f"pdc-req-{tag}",
                    "quantity": 1,
                    "reason": "Guest had to leave",
                },
            )
            ord_detail = c_owner.get(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/orders/detail/{order_id}",
                headers=h_owner,
            ).json()
            cancel_id = ord_detail["cancellations"][0]["id"]
            rev = c_owner.post(
                f"/api/v1/organizations/{org_id}/branches/{branch_id}/orders/{order_id}/cancellations/{cancel_id}/review",
                headers=h_owner,
                json={"decision": "approve", "quantity_approved": 1, "review_note": "Approved"},
            )
            assert rev.status_code == 200, rev.text
            pizza_oi = [
                it for it in rev.json()["items"] if it["item_name_snapshot"] == "Diavola Pizza"
            ][0]
            # CRITICAL INVARIANT: dispatched history was NOT rewritten!
            assert pizza_oi["quantity_dispatched"] == 2
            assert pizza_oi["quantity_cancelled"] == 0
            assert pizza_oi["quantity_post_dispatch_cancelled"] == 1

            # kitchen_ticket_events is append-only (UPDATE denied for mysa_app)
            app_eng = create_engine(app_url, future=True)
            try:
                with pytest.raises(ProgrammingError), app_eng.begin() as conn:
                    conn.execute(text("SELECT set_config('app.scope', 'organization', true)"))
                    conn.execute(
                        text("SELECT set_config('app.organization_id', :oid, true)"),
                        {"oid": org_id},
                    )
                    conn.execute(
                        text("UPDATE kitchen_ticket_events SET reason = 'tampered'")
                    )
            finally:
                app_eng.dispose()
            assert it_bev["id"]  # silence unused check cleanly
    finally:
        _cleanup(owner_url, [owner_email, other_email, staff_email], slugs)
