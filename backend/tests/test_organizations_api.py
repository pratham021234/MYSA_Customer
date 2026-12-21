"""API boundary, auth-gate, validation, and pagination tests for tenancy endpoints."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import status
from fastapi.testclient import TestClient

from app.api.deps import get_organization_service
from app.main import create_app
from app.schemas.organization import BranchResponse, BrandResponse, OrganizationResponse
from tests.conftest import make_test_settings

DEV_KEY = "unit-test-dev-admin-key-abcdefghijklmnopqrstuvwxyz-012345"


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

    def get_organization(
        self, *, context: object, organization_id: uuid.UUID
    ) -> OrganizationResponse:
        return self.orgs[organization_id]

    def create_brand(
        self, *, context: object, organization_id: uuid.UUID, payload: object
    ) -> BrandResponse:
        now = datetime.now(UTC)
        return BrandResponse(
            id=uuid.uuid4(),
            organization_id=organization_id,
            name=payload.name,  # type: ignore[attr-defined]
            slug=payload.slug,  # type: ignore[attr-defined]
            description=None,
            status="active",
            branding_settings={},
            archived_at=None,
            created_at=now,
            updated_at=now,
        )

    def create_branch(
        self,
        *,
        context: object,
        organization_id: uuid.UUID,
        brand_id: uuid.UUID,
        payload: object,
    ) -> BranchResponse:
        now = datetime.now(UTC)
        return BranchResponse(
            id=uuid.uuid4(),
            organization_id=organization_id,
            brand_id=brand_id,
            name=payload.name,  # type: ignore[attr-defined]
            branch_code=payload.branch_code,  # type: ignore[attr-defined]
            address_line_1=payload.address_line_1,  # type: ignore[attr-defined]
            address_line_2=None,
            city=payload.city,  # type: ignore[attr-defined]
            state_region=payload.state_region,  # type: ignore[attr-defined]
            postal_code=payload.postal_code,  # type: ignore[attr-defined]
            country_code=payload.country_code,  # type: ignore[attr-defined]
            timezone=payload.timezone,  # type: ignore[attr-defined]
            currency_code=payload.currency_code,  # type: ignore[attr-defined]
            tax_registration_number=None,
            business_registration_number=None,
            contact_email=None,
            contact_phone=None,
            status="onboarding",
            archived_at=None,
            created_at=now,
            updated_at=now,
        )


def test_org_endpoints_disabled_by_default_without_auth() -> None:
    settings = make_test_settings(ENABLE_DEV_ADMIN_API=False)
    app = create_app(settings=settings)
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
    assert res_list.status_code == status.HTTP_403_FORBIDDEN
    assert res_list.json()["code"] == "endpoint_disabled_pending_auth"
    assert res_create.status_code == status.HTTP_403_FORBIDDEN


def test_org_endpoints_reject_missing_or_wrong_dev_admin_key() -> None:
    settings = make_test_settings(ENABLE_DEV_ADMIN_API=True, DEV_ADMIN_API_KEY=DEV_KEY)
    app = create_app(settings=settings)
    with TestClient(app) as client:
        missing = client.get("/api/v1/organizations")
        wrong = client.get(
            "/api/v1/organizations",
            headers={"X-MYSA-Dev-Admin-Key": "wrong-key"},
        )
    assert missing.status_code == status.HTTP_401_UNAUTHORIZED
    assert wrong.status_code == status.HTTP_401_UNAUTHORIZED


def test_org_create_validation_rejects_bad_slug_timezone_country_and_extra_fields() -> None:
    settings = make_test_settings(ENABLE_DEV_ADMIN_API=True, DEV_ADMIN_API_KEY=DEV_KEY)
    app = create_app(settings=settings)
    app.dependency_overrides[get_organization_service] = lambda: _FakeOrgService()
    headers = {"X-MYSA-Dev-Admin-Key": DEV_KEY}

    with TestClient(app) as client:
        res = client.post(
            "/api/v1/organizations",
            headers=headers,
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
    settings = make_test_settings(ENABLE_DEV_ADMIN_API=True, DEV_ADMIN_API_KEY=DEV_KEY)
    fake_service = _FakeOrgService()
    app = create_app(settings=settings)
    app.dependency_overrides[get_organization_service] = lambda: fake_service
    headers = {"X-MYSA-Dev-Admin-Key": DEV_KEY}

    with TestClient(app) as client:
        for i in range(3):
            create_res = client.post(
                "/api/v1/organizations",
                headers=headers,
                json={
                    "legal_name": f"Entity {i}",
                    "display_name": f"Org {i}",
                    "slug": f"entity-{i}",
                    "country_code": "IN",
                    "timezone": "Asia/Kolkata",
                },
            )
            assert create_res.status_code == status.HTTP_201_CREATED

        page = client.get("/api/v1/organizations?limit=2&offset=1", headers=headers)
        invalid_limit = client.get("/api/v1/organizations?limit=500", headers=headers)

    assert page.status_code == status.HTTP_200_OK
    data = page.json()
    assert data["total"] == 3
    assert data["limit"] == 2
    assert data["offset"] == 1
    assert len(data["items"]) == 2
    assert invalid_limit.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
