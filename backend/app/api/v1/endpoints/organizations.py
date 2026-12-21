"""Versioned Organization, Brand, and Branch management endpoints.

SECURITY NOTICE:
Full user authentication and RBAC are NOT implemented in Step 2. Every endpoint in
this router depends on `require_dev_admin_context`, which:
- returns HTTP 403 by default in all environments,
- is forbidden in staging/production by config validation, and
- requires an explicit local DEV_ADMIN_API_KEY header in development/test only.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import get_organization_service, require_dev_admin_context
from app.core.tenant import TenantContext
from app.schemas.common import PaginatedResponse
from app.schemas.organization import (
    BranchCreate,
    BranchResponse,
    BranchUpdate,
    BrandCreate,
    BrandResponse,
    BrandUpdate,
    OrganizationCreate,
    OrganizationResponse,
    OrganizationUpdate,
)
from app.services.organization import OrganizationService

router = APIRouter(prefix="/organizations", tags=["organizations"])


@router.post(
    "",
    response_model=OrganizationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an organization (dev/test admin boundary only)",
)
def create_organization(
    payload: OrganizationCreate,
    context: TenantContext = Depends(require_dev_admin_context),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> OrganizationResponse:
    org = service.create_organization(context=context, payload=payload)
    return OrganizationResponse.model_validate(org)


@router.get(
    "",
    response_model=PaginatedResponse[OrganizationResponse],
    summary="List organizations (dev/test admin boundary only)",
)
def list_organizations(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    context: TenantContext = Depends(require_dev_admin_context),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> PaginatedResponse[OrganizationResponse]:
    items, total = service.list_organizations(context=context, limit=limit, offset=offset)
    return PaginatedResponse(
        items=[OrganizationResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{organization_id}",
    response_model=OrganizationResponse,
    summary="Retrieve an organization by ID (dev/test admin boundary only)",
)
def get_organization(
    organization_id: uuid.UUID,
    context: TenantContext = Depends(require_dev_admin_context),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> OrganizationResponse:
    org = service.get_organization(context=context, organization_id=organization_id)
    return OrganizationResponse.model_validate(org)


@router.patch(
    "/{organization_id}",
    response_model=OrganizationResponse,
    summary="Update an organization (dev/test admin boundary only)",
)
def update_organization(
    organization_id: uuid.UUID,
    payload: OrganizationUpdate,
    context: TenantContext = Depends(require_dev_admin_context),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> OrganizationResponse:
    org = service.update_organization(
        context=context,
        organization_id=organization_id,
        payload=payload,
    )
    return OrganizationResponse.model_validate(org)


@router.post(
    "/{organization_id}/brands",
    response_model=BrandResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a brand under an organization (dev/test admin boundary only)",
)
def create_brand(
    organization_id: uuid.UUID,
    payload: BrandCreate,
    context: TenantContext = Depends(require_dev_admin_context),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> BrandResponse:
    brand = service.create_brand(
        context=context,
        organization_id=organization_id,
        payload=payload,
    )
    return BrandResponse.model_validate(brand)


@router.get(
    "/{organization_id}/brands",
    response_model=PaginatedResponse[BrandResponse],
    summary="List brands under an organization (dev/test admin boundary only)",
)
def list_brands(
    organization_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    context: TenantContext = Depends(require_dev_admin_context),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> PaginatedResponse[BrandResponse]:
    items, total = service.list_brands(
        context=context,
        organization_id=organization_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[BrandResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{organization_id}/brands/{brand_id}",
    response_model=BrandResponse,
    summary="Retrieve a brand within an organization (dev/test admin boundary only)",
)
def get_brand(
    organization_id: uuid.UUID,
    brand_id: uuid.UUID,
    context: TenantContext = Depends(require_dev_admin_context),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> BrandResponse:
    brand = service.get_brand(
        context=context,
        organization_id=organization_id,
        brand_id=brand_id,
    )
    return BrandResponse.model_validate(brand)


@router.patch(
    "/{organization_id}/brands/{brand_id}",
    response_model=BrandResponse,
    summary="Update a brand within an organization (dev/test admin boundary only)",
)
def update_brand(
    organization_id: uuid.UUID,
    brand_id: uuid.UUID,
    payload: BrandUpdate,
    context: TenantContext = Depends(require_dev_admin_context),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> BrandResponse:
    brand = service.update_brand(
        context=context,
        organization_id=organization_id,
        brand_id=brand_id,
        payload=payload,
    )
    return BrandResponse.model_validate(brand)


@router.post(
    "/{organization_id}/brands/{brand_id}/branches",
    response_model=BranchResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a branch under an organization and brand (dev/test admin boundary only)",
)
def create_branch(
    organization_id: uuid.UUID,
    brand_id: uuid.UUID,
    payload: BranchCreate,
    context: TenantContext = Depends(require_dev_admin_context),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> BranchResponse:
    branch = service.create_branch(
        context=context,
        organization_id=organization_id,
        brand_id=brand_id,
        payload=payload,
    )
    return BranchResponse.model_validate(branch)


@router.get(
    "/{organization_id}/branches",
    response_model=PaginatedResponse[BranchResponse],
    summary="List branches within an organization (dev/test admin boundary only)",
)
def list_branches(
    organization_id: uuid.UUID,
    brand_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    context: TenantContext = Depends(require_dev_admin_context),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> PaginatedResponse[BranchResponse]:
    items, total = service.list_branches(
        context=context,
        organization_id=organization_id,
        brand_id=brand_id,
        limit=limit,
        offset=offset,
    )
    return PaginatedResponse(
        items=[BranchResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{organization_id}/branches/{branch_id}",
    response_model=BranchResponse,
    summary="Retrieve a branch within an organization (dev/test admin boundary only)",
)
def get_branch(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    context: TenantContext = Depends(require_dev_admin_context),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> BranchResponse:
    branch = service.get_branch(
        context=context,
        organization_id=organization_id,
        branch_id=branch_id,
    )
    return BranchResponse.model_validate(branch)


@router.patch(
    "/{organization_id}/branches/{branch_id}",
    response_model=BranchResponse,
    summary="Update a branch within an organization (dev/test admin boundary only)",
)
def update_branch(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: BranchUpdate,
    context: TenantContext = Depends(require_dev_admin_context),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> BranchResponse:
    branch = service.update_branch(
        context=context,
        organization_id=organization_id,
        branch_id=branch_id,
        payload=payload,
    )
    return BranchResponse.model_validate(branch)
