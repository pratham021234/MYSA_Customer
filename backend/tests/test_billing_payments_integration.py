"""Unit tests for tax engine & live PostgreSQL/Redis integration tests for Step 9 billing."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

from app.core.exceptions import AppError
from app.core.security import CSRF_HEADER_NAME, CSRF_TOKEN_COOKIE, GUEST_CSRF_COOKIE
from app.main import create_app
from app.services.email import EmailDeliveryResult
from app.services.tax_engine import (
    LineTaxInput,
    calculate_bill_taxes,
    split_amount_equally,
    to_decimal,
)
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


def _sign(secret: str, payload: dict[str, object]) -> tuple[bytes, str]:
    raw = json.dumps(payload).encode("utf-8")
    sig = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return raw, sig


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
                        "DELETE FROM financial_ledger_entries WHERE organization_id = :oid",
                        "DELETE FROM reconciliation_records WHERE organization_id = :oid",
                        "DELETE FROM receipts WHERE organization_id = :oid",
                        "DELETE FROM refunds WHERE organization_id = :oid",
                        "DELETE FROM tips WHERE organization_id = :oid",
                        "DELETE FROM cash_payments WHERE organization_id = :oid",
                        "DELETE FROM payment_allocations WHERE organization_id = :oid",
                        "DELETE FROM payment_transactions WHERE organization_id = :oid",
                        "DELETE FROM payment_intents WHERE organization_id = :oid",
                        "DELETE FROM bill_splits WHERE organization_id = :oid",
                        "DELETE FROM bill_adjustments WHERE organization_id = :oid",
                        "DELETE FROM bill_line_items WHERE organization_id = :oid",
                        "DELETE FROM bill_orders WHERE organization_id = :oid",
                        "DELETE FROM bills WHERE organization_id = :oid",
                        "DELETE FROM payment_provider_configurations WHERE organization_id = :oid",
                        "DELETE FROM tax_policy_versions WHERE organization_id = :oid",
                        "DELETE FROM tax_policies WHERE organization_id = :oid",
                        "DELETE FROM tax_categories WHERE organization_id = :oid",
                        "DELETE FROM bill_sequences WHERE organization_id = :oid",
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
            conn.execute(
                text(
                    "DELETE FROM payment_webhook_events "
                    "WHERE provider_code = 'sandbox' AND received_at > now() - interval '1 hour'"
                )
            )
            for email in emails:
                uid = conn.execute(
                    text("SELECT id FROM users WHERE email = :e"), {"e": email}
                ).scalar_one_or_none()
                if uid is not None:
                    conn.execute(text("DELETE FROM auth_sessions WHERE user_id = :u"), {"u": uid})
                    conn.execute(text("DELETE FROM auth_tokens WHERE user_id = :u"), {"u": uid})
                    conn.execute(
                        text("DELETE FROM onboarding_sessions WHERE user_id = :u"), {"u": uid}
                    )
                    conn.execute(text("DELETE FROM audit_events WHERE entity_id = :u"), {"u": uid})
                    conn.execute(
                        text(
                            "DELETE FROM audit_events "
                            "WHERE organization_id IS NULL AND actor_id = :s"
                        ),
                        {"s": str(uid)},
                    )
                    conn.execute(text("DELETE FROM users WHERE id = :u"), {"u": uid})
    finally:
        engine.dispose()


# --- Pure Unit Tests (Tax Engine & Decimal Safety) ---


def test_tax_engine_exclusive_inclusive_exempt_and_rounding_unit() -> None:
    with pytest.raises(AppError):
        to_decimal(12.34)  # floats strictly forbidden

    # Exclusive CGST 2.5% + SGST 2.5% on 1000.00 - 100.00 discount = 900.00 taxable
    ex = calculate_bill_taxes(
        lines=[
            LineTaxInput(line_key="1", line_subtotal=Decimal("600.00"), item_discount=Decimal("0")),
            LineTaxInput(
                line_key="2",
                line_subtotal=Decimal("400.00"),
                item_discount=Decimal("0"),
                tax_category_code="EXEMPT_ITEM",
            ),
        ],
        bill_discount=Decimal("100.00"),
        tax_configured=True,
        pricing_mode="exclusive",
        rounding_mode="half_up",
        default_components_raw=[
            {"code": "CGST", "label": "CGST", "rate_percent": "2.5000"},
            {"code": "SGST", "label": "SGST", "rate_percent": "2.5000"},
        ],
        category_overrides_raw={"EXEMPT_ITEM": {"is_exempt": True, "components": []}},
        service_charge_enabled=True,
        service_charge_label="Optional Service Charge",
        service_charge_percent=Decimal("5.0000"),
    )
    assert ex.subtotal_amount == Decimal("1000.00")
    assert ex.discount_amount == Decimal("100.00")
    assert ex.taxable_amount == Decimal("900.00")
    # Line 1 gets 60.00 discount -> 540.00 taxable -> CGST 13.50 + SGST 13.50 = 27.00
    assert ex.tax_amount == Decimal("27.00")
    assert ex.service_charge_amount == Decimal("45.00")
    assert ex.grand_total_before_tip == Decimal("972.00")

    # Inclusive extraction on 105.00 with 5% total tax -> 100.00 base + 5.00 tax
    inc = calculate_bill_taxes(
        lines=[
            LineTaxInput(line_key="1", line_subtotal=Decimal("105.00"), item_discount=Decimal("0"))
        ],
        tax_configured=True,
        pricing_mode="inclusive",
        default_components_raw=[
            {"code": "CGST", "label": "CGST", "rate_percent": "2.5000"},
            {"code": "SGST", "label": "SGST", "rate_percent": "2.5000"},
        ],
    )
    assert inc.taxable_amount == Decimal("100.00")
    assert inc.tax_amount == Decimal("5.00")
    assert inc.grand_total_before_tip == Decimal("105.00")

    # Deterministic equal split remainder: 100.00 / 3 -> [33.33, 33.33, 33.34]
    parts = split_amount_equally(Decimal("100.00"), 3)
    assert sum(parts, Decimal("0.00")) == Decimal("100.00")
    assert len(parts) == 3

    # Invalid tax rate rejected
    with pytest.raises(AppError):
        calculate_bill_taxes(
            lines=[
                LineTaxInput(
                    line_key="1",
                    line_subtotal=Decimal("10"),
                    item_discount=Decimal("0"),
                )
            ],
            tax_configured=True,
            default_components_raw=[{"code": "BAD", "label": "Bad", "rate_percent": "150"}],
        )


# --- Live Full Integration Test (PostgreSQL 16 + FORCE RLS + mysa_app + Redis) ---


def _setup_org_menu_table_qr(
    client: TestClient,
    mailer: _CapturingEmail,
    tag: str,
) -> tuple[str, str, str, str, str, str]:
    email = f"bill-owner-{tag}@mysa.test"
    pw = f"MysaBill!{tag}9Z"
    assert client.post(
        "/api/v1/auth/register",
        json={"full_name": "Bill Owner", "email": email, "password": pw},
    ).status_code == 202
    assert client.post(
        "/api/v1/auth/verify-email",
        json={"token": _extract_token(mailer.urls[email])},
    ).status_code == 200
    assert client.post(
        "/api/v1/auth/login", json={"email": email, "password": pw}
    ).status_code == 200
    hdrs = _csrf(client)

    org_slug = f"bill-org-{tag}"
    org_res = client.post(
        "/api/v1/onboarding/organization",
        headers=hdrs,
        json={
            "legal_name": f"Bill Bistro {tag} Ltd",
            "display_name": "Bill Bistro",
            "slug": org_slug,
            "country_code": "IN",
            "timezone": "Asia/Kolkata",
            "default_language": "en-IN",
            "default_currency": "INR",
        },
    )
    assert org_res.status_code == 201
    org_id = org_res.json()["organization"]["id"]

    assert client.put(
        "/api/v1/onboarding/brand",
        headers=hdrs,
        json={"name": "Bill Brand", "slug": f"bill-br-{tag}"},
    ).status_code == 200
    br_res = client.post(
        "/api/v1/onboarding/branch",
        headers=hdrs,
        json={
            "name": "Main",
            "branch_code": f"br-{tag[:8]}",
            "address_line_1": "10 MG Road",
            "city": "Bengaluru",
            "state_region": "Karnataka",
            "postal_code": "560001",
            "country_code": "IN",
            "timezone": "Asia/Kolkata",
            "currency_code": "INR",
        },
    )
    assert br_res.status_code == 201
    branch_id = br_res.json()["branch"]["id"]
    assert client.put(
        "/api/v1/onboarding/venue",
        headers=hdrs,
        json={
            "profile": {
                "restaurant_category": "Bistro",
                "cuisine_categories": ["Contemporary"],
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
                        "open_time": "10:00:00",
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
    ).status_code == 200
    assert client.post("/api/v1/onboarding/complete", headers=hdrs).status_code == 200

    # Create, assign, populate & publish menu
    menu_id = client.post(
        f"/api/v1/organizations/{org_id}/menus",
        headers=hdrs,
        json={
            "name": "Dining Menu",
            "menu_type": "all_day",
            "timezone": "Asia/Kolkata",
            "currency_code": "INR",
        },
    ).json()["id"]
    assert client.put(
        f"/api/v1/organizations/{org_id}/menus/{menu_id}/branches",
        headers=hdrs,
        json={"assignments": [{"branch_id": branch_id, "is_active": True}]},
    ).status_code == 200
    cat_id = client.post(
        f"/api/v1/organizations/{org_id}/menus/{menu_id}/categories",
        headers=hdrs,
        json={"name": "Mains"},
    ).json()["id"]
    item_res = client.post(
        f"/api/v1/organizations/{org_id}/menus/{menu_id}/items",
        headers=hdrs,
        json={
            "category_id": cat_id,
            "name": "Truffle Pasta",
            "has_variants": False,
            "base_price": "400.00",
        },
    )
    assert item_res.status_code == 201
    mv = client.get(f"/api/v1/organizations/{org_id}/menus/{menu_id}").json()["version"]
    assert client.post(
        f"/api/v1/organizations/{org_id}/menus/{menu_id}/publish",
        headers=hdrs,
        json={"expected_version": mv, "notes": "v1"},
    ).status_code == 201

    tbl_id = client.post(
        f"/api/v1/organizations/{org_id}/branches/{branch_id}/tables",
        headers=hdrs,
        json={"table_code": "T9", "label": "Table 9"},
    ).json()["id"]
    qr_token = client.post(
        f"/api/v1/organizations/{org_id}/branches/{branch_id}/qr-codes",
        headers=hdrs,
        json={"target_type": "table", "table_id": tbl_id},
    ).json()["raw_token"]
    return email, org_slug, org_id, branch_id, tbl_id, qr_token


@pytest.mark.integration
def test_billing_tax_splits_webhooks_cash_refunds_ledger_and_rls_end_to_end() -> None:
    app_url, owner_url, redis_url = _require_live_env()
    tag = uuid.uuid4().hex[:8]
    webhook_secret = "mysa-sandbox-test-webhook-secret-987654"
    emails: list[str] = []
    slugs: list[str] = []

    try:
        # 1. Honest unconfigured provider returns 503 when PAYMENT_PROVIDER=none
        settings_none = make_test_settings(
            DATABASE_URL=app_url,
            REDIS_URL=redis_url,
            PAYMENT_PROVIDER="none",
        )
        mailer = _CapturingEmail()
        app_none = create_app(settings_none)
        app_none.state.email_provider = mailer

        with TestClient(app_none) as owner_c:
            email1, slug1, org_id, branch_id, _tbl_id, qr_token = _setup_org_menu_table_qr(
                owner_c, mailer, tag
            )
            emails.append(email1)
            slugs.append(slug1)
            hdrs = _csrf(owner_c)
            base = f"/api/v1/organizations/{org_id}/branches/{branch_id}/billing"

            # Tax category + versioned policy (CGST 2.5% + SGST 2.5%, no service charge)
            assert owner_c.post(
                f"{base}/tax-categories",
                headers=hdrs,
                json={"code": "STD_FOOD", "name": "Standard Food"},
            ).status_code == 201
            pol_res = owner_c.post(
                f"{base}/tax-policies",
                headers=hdrs,
                json={
                    "name": "India Dining Tax",
                    "jurisdiction_code": "IN-KA",
                    "currency_code": "INR",
                    "tax_registration_number": "29ABCDE1234F1Z5",
                    "pricing_mode": "exclusive",
                    "rounding_mode": "half_up",
                    "components": [
                        {"code": "CGST", "label": "CGST", "rate_percent": "2.5000"},
                        {"code": "SGST", "label": "SGST", "rate_percent": "2.5000"},
                    ],
                    "service_charge_enabled": False,
                },
            )
            assert pol_res.status_code == 201
            pol_id = pol_res.json()["id"]

            # Guest 1 scans QR, orders 3 x 400.00, confirms, cancels 1 pre-dispatch -> 2 billable
            with TestClient(app_none) as g1, TestClient(app_none) as g2:
                r1 = g1.post(f"/api/v1/public/qr/{qr_token}/resolve")
                assert r1.status_code == 200
                m1 = g1.get(f"/api/v1/public/menu/{r1.json()['public_reference']}").json()
                i1_ref = m1["menu"]["categories"][0]["items"][0]["item_ref"]
                o1 = g1.post(
                    "/api/v1/public/orders",
                    headers=_csrf(g1, GUEST_CSRF_COOKIE),
                    json={
                        "idempotency_key": f"ord-g1-{tag}",
                        "expected_menu_version_number": 1,
                        "lines": [{"item_ref": i1_ref, "quantity": 3}],
                    },
                )
                assert o1.status_code == 201
                o1_ref = o1.json()["order_ref"]
                o1_conf = g1.post(
                    f"/api/v1/public/orders/{o1_ref}/confirm",
                    headers=_csrf(g1, GUEST_CSRF_COOKIE),
                ).json()
                # Pre-dispatch cancel 1 unit -> 2 billable units = 800.00 subtotal
                o1_item_ref = o1_conf["items"][0]["item_ref"]
                assert g1.post(
                    f"/api/v1/public/orders/{o1_ref}/items/{o1_item_ref}/cancel",
                    headers=_csrf(g1, GUEST_CSRF_COOKIE),
                    json={
                        "quantity": 1,
                        "reason": "Changed mind",
                        "idempotency_key": f"can-{tag}",
                    },
                ).status_code == 200

                # Guest 2 places independent order for 2 x 400.00 = 800.00
                r2 = g2.post(f"/api/v1/public/qr/{qr_token}/resolve")
                m2 = g2.get(f"/api/v1/public/menu/{r2.json()['public_reference']}").json()
                i2_ref = m2["menu"]["categories"][0]["items"][0]["item_ref"]
                o2 = g2.post(
                    "/api/v1/public/orders",
                    headers=_csrf(g2, GUEST_CSRF_COOKIE),
                    json={
                        "idempotency_key": f"ord-g2-{tag}",
                        "expected_menu_version_number": 1,
                        "lines": [{"item_ref": i2_ref, "quantity": 2}],
                    },
                )
                o2_ref = o2.json()["order_ref"]
                assert g2.post(
                    f"/api/v1/public/orders/{o2_ref}/confirm",
                    headers=_csrf(g2, GUEST_CSRF_COOKIE),
                ).status_code == 200

                staff_orders = owner_c.get(
                    f"/api/v1/organizations/{org_id}/branches/{branch_id}/orders"
                ).json()
                oid1 = next(o["id"] for o in staff_orders if o["order_number"] == "ORD-000001")
                oid2 = next(o["id"] for o in staff_orders if o["order_number"] == "ORD-000002")

                # Generate bill for Guest 1 -> cancelled unit excluded (2 * 400 = 800 + 5% = 840)
                b1 = owner_c.post(
                    f"{base}/bills",
                    headers=hdrs,
                    json={
                        "bill_scope": "single_order",
                        "order_ids": [oid1],
                        "idempotency_key": f"bill-1-{tag}",
                    },
                )
                assert b1.status_code == 201
                bill1 = b1.json()
                assert bill1["subtotal_amount"] == "800.00"
                assert bill1["tax_amount"] == "40.00"
                assert bill1["grand_total_amount"] == "840.00"
                assert bill1["lines"][0]["quantity_billed"] == 2
                assert bill1["lines"][0]["quantity_cancelled_pre_dispatch"] == 1

                # Duplicate active bill for same order rejected (409)
                assert owner_c.post(
                    f"{base}/bills",
                    headers=hdrs,
                    json={
                        "bill_scope": "single_order",
                        "order_ids": [oid1],
                        "idempotency_key": f"bill-dup-{tag}",
                    },
                ).status_code == 409

                # Discount > subtotal rejected (422)
                assert owner_c.post(
                    f"{base}/bills/{bill1['id']}/adjustments",
                    headers=hdrs,
                    json={
                        "adjustment_type": "bill_discount",
                        "scope": "bill",
                        "calc_mode": "fixed",
                        "input_value": "9999.00",
                        "reason": "Too big",
                    },
                ).status_code == 422

                # Finalize bill 1 -> immutable snapshot even after v2 tax policy created!
                fin1 = owner_c.post(
                    f"{base}/bills/{bill1['id']}/finalize", headers=hdrs
                )
                assert fin1.status_code == 200
                assert fin1.json()["status"] == "finalized"

                # Add future-effective v2 tax policy (20%) — must NOT alter finalized bill 1!
                assert owner_c.post(
                    f"{base}/tax-policies/{pol_id}/versions",
                    headers=hdrs,
                    json={
                        "effective_from": (
                            datetime.now(UTC) - timedelta(seconds=1)
                        ).isoformat(),
                        "components": [
                            {"code": "IGST", "label": "IGST", "rate_percent": "20.0000"}
                        ],
                        "change_note": "Rate change",
                    },
                ).status_code == 201
                assert owner_c.get(f"{base}/bills/{bill1['id']}").json()["tax_amount"] == "40.00"

                # With PAYMENT_PROVIDER=none, digital payment returns honest 503!
                assert g1.post(
                    f"/api/v1/public/billing/bills/{bill1['bill_ref']}/payment-intents",
                    headers=_csrf(g1, GUEST_CSRF_COOKIE),
                    json={
                        "payment_method": "upi",
                        "tip_amount": "0.00",
                        "idempotency_key": f"pi-none-{tag}",
                    },
                ).status_code == 503

                # 2. Switch to Sandbox adapter with real HMAC-SHA256 webhook verification
                settings_sbx = make_test_settings(
                    DATABASE_URL=app_url,
                    REDIS_URL=redis_url,
                    PAYMENT_PROVIDER="sandbox",
                    PAYMENT_SANDBOX_WEBHOOK_SECRET=webhook_secret,
                )
                app_sbx = create_app(settings_sbx)
                app_sbx.state.email_provider = mailer
                with TestClient(app_sbx) as sbx_c:
                    # Copy guest cookies
                    for c in g1.cookies.jar:
                        sbx_c.cookies.set(c.name, c.value, domain=c.domain, path=c.path)

                    # Guest 2 MUST NOT see Guest 1's bill
                    assert g2.get("/api/v1/public/billing/bills").json() == []

                    # Equal split bill 1 into 2 x 420.00
                    sp_res = owner_c.post(
                        f"{base}/bills/{bill1['id']}/splits",
                        headers=hdrs,
                        json={"split_mode": "equal", "equal_parts": 2},
                    )
                    assert sp_res.status_code == 200
                    split0, split1 = sp_res.json()["splits"]
                    assert split0["allocated_amount"] == "420.00"
                    assert split1["allocated_amount"] == "420.00"

                    # Guest 1 creates payment intent for split0 + 50.00 tip
                    pi_res = sbx_c.post(
                        f"/api/v1/public/billing/bills/{bill1['bill_ref']}/payment-intents",
                        headers=_csrf(sbx_c, GUEST_CSRF_COOKIE),
                        json={
                            "payment_method": "upi",
                            "bill_split_id": split0["id"],
                            "amount": "420.00",
                            "tip_amount": "50.00",
                            "idempotency_key": f"pi-sbx-1-{tag}",
                        },
                    )
                    assert pi_res.status_code == 201
                    pi1 = pi_res.json()
                    assert pi1["status"] == "requires_action"
                    # Intent creation does NOT mark bill paid!
                    assert (
                        owner_c.get(f"{base}/bills/{bill1['id']}").json()["status"] == "finalized"
                    )

                    # Invalid webhook signature -> 401
                    bad_raw, _ = _sign("wrong-secret-0000000000000", {"event_id": "e0"})
                    assert sbx_c.post(
                        "/api/v1/payments/webhooks/sandbox",
                        content=bad_raw,
                        headers={
                            "Content-Type": "application/json",
                            "X-MYSA-Payment-Signature": "deadbeef",
                        },
                    ).status_code == 401

                    # Mismatched amount -> 400
                    mm_raw, mm_sig = _sign(
                        webhook_secret,
                        {
                            "event_id": f"evt_mm_{tag}",
                            "event_type": "payment.succeeded",
                            "provider_intent_id": pi1["provider_intent_id"],
                            "amount": "1.00",
                            "tip_amount": "0.00",
                            "currency_code": "INR",
                        },
                    )
                    assert sbx_c.post(
                        "/api/v1/payments/webhooks/sandbox",
                        content=mm_raw,
                        headers={
                            "Content-Type": "application/json",
                            "X-MYSA-Payment-Signature": mm_sig,
                        },
                    ).status_code == 400

                    # Signed success webhook -> settles split0, partially_paid, receipt issued.
                    ok_payload = {
                        "event_id": f"evt_ok_{tag}",
                        "event_type": "payment.succeeded",
                        "provider_intent_id": pi1["provider_intent_id"],
                        "amount": "420.00",
                        "tip_amount": "50.00",
                        "currency_code": "INR",
                    }
                    ok_raw, ok_sig = _sign(webhook_secret, ok_payload)
                    wh_res = sbx_c.post(
                        "/api/v1/payments/webhooks/sandbox",
                        content=ok_raw,
                        headers={
                            "Content-Type": "application/json",
                            "X-MYSA-Payment-Signature": ok_sig,
                        },
                    )
                    assert wh_res.status_code == 200
                    assert wh_res.json()["bill_status"] == "partially_paid"

                    # Duplicate webhook idempotency
                    dup_wh = sbx_c.post(
                        "/api/v1/payments/webhooks/sandbox",
                        content=ok_raw,
                        headers={
                            "Content-Type": "application/json",
                            "X-MYSA-Payment-Signature": ok_sig,
                        },
                    )
                    assert dup_wh.status_code == 200
                    assert dup_wh.json()["status"] == "duplicate"

                    # Delayed failure webhook must NOT regress settled payment
                    late_raw, late_sig = _sign(
                        webhook_secret,
                        {
                            "event_id": f"evt_late_{tag}",
                            "event_type": "payment.failed",
                            "provider_intent_id": pi1["provider_intent_id"],
                            "amount": "420.00",
                            "tip_amount": "50.00",
                            "currency_code": "INR",
                        },
                    )
                    late_res = sbx_c.post(
                        "/api/v1/payments/webhooks/sandbox",
                        content=late_raw,
                        headers={
                            "Content-Type": "application/json",
                            "X-MYSA-Payment-Signature": late_sig,
                        },
                    )
                    assert late_res.json()["status"] == "already_settled"

                    # Staff confirms cash payment for split1 (420.00, tendered 500.00 -> change 80)
                    cash_res = owner_c.post(
                        f"{base}/bills/{bill1['id']}/cash-payments",
                        headers=hdrs,
                        json={
                            "bill_split_id": split1["id"],
                            "amount_applied": "420.00",
                            "amount_tendered": "500.00",
                            "tip_amount": "0.00",
                            "idempotency_key": f"cash-1-{tag}",
                        },
                    )
                    assert cash_res.status_code == 201
                    assert cash_res.json()["receipt"]["receipt_type"] == "paid_final"
                    settled = owner_c.get(f"{base}/bills/{bill1['id']}").json()
                    assert settled["status"] == "paid"
                    assert settled["outstanding_amount"] == "0.00"
                    assert settled["tip_amount"] == "50.00"

                    # Partial refund request & approval (excess rejected, original txn immutable!)
                    txn_id = cash_res.json()["transaction"]["id"]
                    assert owner_c.post(
                        f"{base}/bills/{bill1['id']}/refunds",
                        headers=hdrs,
                        json={
                            "payment_transaction_id": txn_id,
                            "refund_type": "partial",
                            "method": "cash",
                            "amount": "999.00",
                            "reason": "Too high",
                            "idempotency_key": f"rf-bad-{tag}",
                        },
                    ).status_code == 409
                    rf_res = owner_c.post(
                        f"{base}/bills/{bill1['id']}/refunds",
                        headers=hdrs,
                        json={
                            "payment_transaction_id": txn_id,
                            "refund_type": "partial",
                            "method": "cash",
                            "amount": "100.00",
                            "reason": "Courtesy partial refund",
                            "idempotency_key": f"rf-ok-{tag}",
                        },
                    )
                    assert rf_res.status_code == 201
                    rf_app = owner_c.post(
                        f"{base}/refunds/{rf_res.json()['id']}/review",
                        headers=hdrs,
                        json={"decision": "approve", "review_note": "Approved"},
                    )
                    assert rf_app.status_code == 200
                    assert rf_app.json()["status"] == "succeeded"

                    # Verify guest 2 isolation for payments & receipts
                    assert g2.get("/api/v1/public/billing/payments").json()["transactions"] == []
                    assert g2.get("/api/v1/public/billing/receipts").json() == []

                    # Owner financial overview + balanced ledger verification
                    ov = owner_c.get(f"{base}/overview").json()
                    assert ov["gross_billed_amount"] == "840.00"
                    assert ov["cash_collected"] == "420.00"
                    assert ov["digital_collected"] == "420.00"
                    assert ov["tips_collected"] == "50.00"
                    assert ov["refunds_total"] == "100.00"
                    assert ov["net_collected_amount"] == "740.00"
                    assert ov["ledger_balanced"] is True

                    # Reconciliation check
                    rec = owner_c.post(
                        f"{base}/reconciliation",
                        headers=hdrs,
                        json={
                            "source_type": "cash_drawer",
                            "period_start": (datetime.now(UTC) - timedelta(hours=1)).isoformat(),
                            "period_end": (datetime.now(UTC) + timedelta(hours=1)).isoformat(),
                            "actual_amount": "420.00",
                        },
                    )
                    assert rec.status_code == 201
                    assert rec.json()["status"] == "matched"

                    # Order 2 unbilled appears in ordered_revenue_not_billed (no silent mix!)
                    assert oid2 is not None
                    assert Decimal(ov["ordered_revenue_not_billed"]) == Decimal("800.00")

        # 3. Verify append-only grants & FORCE RLS directly as non-owner mysa_app
        app_eng = create_engine(app_url, future=True)
        try:
            with app_eng.connect() as conn:
                # Fail-closed unset tenant context returns 0 rows
                assert conn.execute(text("SELECT count(*) FROM bills")).scalar_one() == 0
                assert (
                    conn.execute(text("SELECT count(*) FROM financial_ledger_entries")).scalar_one()
                    == 0
                )
            for tbl in (
                "financial_ledger_entries",
                "receipts",
                "bill_adjustments",
                "tax_policy_versions",
                "payment_webhook_events",
            ):
                with pytest.raises(ProgrammingError), app_eng.begin() as conn:
                    conn.execute(text(f"DELETE FROM {tbl}"))  # noqa: S608
        finally:
            app_eng.dispose()
    finally:
        _cleanup(owner_url, emails, slugs)
