"""API boundary, auth, RBAC, validation, and pagination tests for tenancy endpoints."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import status
from fastapi.testclient import TestClient

from app.api.deps import get_current_session, get_organization_service
from app.main import create_app
from app.models.identity import AuthSession, User
from app.schemas.organization import OrganizationResponse
from app.services.auth import AuthenticatedSession
from tests.conftest import make_test_settings


def _org_record(**overrides: object) -> OrganizationResponse:
    now = datetime.now(UTC)
    data: dict[str, object] = {
        "id": uuid.uuid4(),
        "legal_name": "Sample Legal Entity Ltd",
        "display_name": "Display Name",
        "slug": "sample-org",
        "status": "active",
        "country_code": "IN",
        "timezone": "Asia/Kolkata",
        "contact_email": "ops@example.com",
        "contact_phone": None,
        "archived_at": None,
        "created_at": now,
        "updated_at": now,
    }
    data.update(overrides)
    return OrganizationResponse(**data)  # type: ignore[arg-type]


def _stub_authenticated_session(
    *, is_platform_admin: bool = False, mfa_verified: bool = False
) -> AuthenticatedSession:
    now = datetime.now(UTC)
    user = User(
        id=uuid.uuid4(),
        full_name="Test Principal",
        email="principal@example.com",
        status="active",
        password_hash="not-used",
        is_platform_admin=is_platform_admin,
        mfa_enabled=mfa_verified,
        failed_login_attempts=0,
    )
    sess = AuthSession(
        id=uuid.uuid4(),
        user_id=user.id,
        token_family_id=uuid.uuid4(),
        refresh_token_hash="a" * 64,
        rotation_counter=0,
        mfa_verified=mfa_verified,
        expires_at=now,
    )
    return AuthenticatedSession(user=user, session=sess)


class _FakeOrgService:
    def __init__(self) -> None:
        self.orgs: dict[uuid.UUID, OrganizationResponse] = {}

    def create_organization(self, *, context: object, payload: object) -> OrganizationResponse:
        org = _org_record(
            legal_name=payload.legal_name,  # type: ignore[attr-defined]
            display_name=payload.display_name,  # type: ignore[attr-defined]
            slug=payload.slug,  # type: ignore[attr-defined]
            country_code=payload.country_code,  # type: ignore[attr-defined]
            timezone=payload.timezone,  # type: ignore[attr-defined]
        )
        self.orgs[org.id] = org
        return org

    def list_organizations(
        self, *, context: object, limit: int, offset: int
    ) -> tuple[list[OrganizationResponse], int]:
        all_items = list(self.orgs.values())
        return all_items[offset : offset + limit], len(all_items)


def test_org_endpoints_require_authentication_returning_401() -> None:
    app = create_app(settings=make_test_settings())
    with TestClient(app) as client:
        res_list = client.get("/api/v1/organizations")
        res_create = client.post(
            "/api/v1/organizations",
            json={
                "legal_name": "Blocked Org",
                "display_name": "Blocked Org",
                "slug": "blocked-org",
                "country_code": "IN",
                "timezone": "Asia/Kolkata",
            },
        )
    assert res_list.status_code == status.HTTP_401_UNAUTHORIZED
    assert res_create.status_code == status.HTTP_401_UNAUTHORIZED


def test_org_platform_endpoints_require_platform_admin_and_mfa() -> None:
    app = create_app(settings=make_test_settings())
    app.dependency_overrides[get_current_session] = lambda: _stub_authenticated_session(
        is_platform_admin=False, mfa_verified=False
    )
    with TestClient(app) as client:
        non_admin = client.get("/api/v1/organizations")
    assert non_admin.status_code == status.HTTP_403_FORBIDDEN

    app.dependency_overrides[get_current_session] = lambda: _stub_authenticated_session(
        is_platform_admin=True, mfa_verified=False
    )
    with TestClient(app) as client:
        admin_no_mfa = client.get("/api/v1/organizations")
    assert admin_no_mfa.status_code == status.HTTP_403_FORBIDDEN
    assert admin_no_mfa.json()["code"] == "mfa_required"


def test_org_create_validation_rejects_bad_slug_timezone_country_and_extra_fields() -> None:
    app = create_app(settings=make_test_settings())
    app.dependency_overrides[get_current_session] = lambda: _stub_authenticated_session(
        is_platform_admin=True, mfa_verified=True
    )
    app.dependency_overrides[get_organization_service] = lambda: _FakeOrgService()

    with TestClient(app) as client:
        res = client.post(
            "/api/v1/organizations",
            json={
                "legal_name": "Invalid Org",
                "display_name": "Invalid Org",
                "slug": "INVALID SLUG!!",
                "country_code": "IND",
                "timezone": "Not/A_Real_Zone",
                "unexpected_field": "nope",
            },
        )
    assert res.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
    payload = res.json()
    assert payload["code"] == "validation_error"
    fields = {item["field"] for item in payload["details"]}
    assert "body.slug" in fields
    assert "body.country_code" in fields
    assert "body.timezone" in fields
    assert "body.unexpected_field" in fields


def test_org_pagination_and_response_schema() -> None:
    fake_service = _FakeOrgService()
    app = create_app(settings=make_test_settings())
    app.dependency_overrides[get_current_session] = lambda: _stub_authenticated_session(
        is_platform_admin=True, mfa_verified=True
    )
    app.dependency_overrides[get_organization_service] = lambda: fake_service

    with TestClient(app) as client:
        for i in range(3):
            create_res = client.post(
                "/api/v1/organizations",
                json={
                    "legal_name": f"Entity {i}",
                    "display_name": f"Org {i}",
                    "slug": f"entity-{i}",
                    "country_code": "IN",
                    "timezone": "Asia/Kolkata",
                },
            )
            assert create_res.status_code == status.HTTP_201_CREATED

        page = client.get("/api/v1/organizations?limit=2&offset=1")
        invalid_limit = client.get("/api/v1/organizations?limit=500")

    assert page.status_code == status.HTTP_200_OK
    data = page.json()
    assert data["total"] == 3
    assert data["limit"] == 2
    assert data["offset"] == 1
    assert len(data["items"]) == 2
    assert invalid_limit.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
