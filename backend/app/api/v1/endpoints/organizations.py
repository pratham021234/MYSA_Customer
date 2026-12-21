"""Organization, Brand, Branch, and Membership endpoints protected by RBAC + RLS.

Replaces the Step 2 temporary dev-admin gate with real server-side authentication,
session checks, membership lookup, permission evaluation, and branch-scope checks.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import (
    get_authorization_service,
    get_current_session,
    get_membership_service,
    get_organization_service,
)
from app.core.logging import request_id_ctx
from app.schemas.auth import (
    MembershipInviteRequest,
    MembershipResponse,
    MembershipUpdateRequest,
    RoleResponse,
)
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
from app.services.auth import AuthenticatedSession
from app.services.authorization import AuthorizationService, MembershipService
from app.services.organization import OrganizationService

router = APIRouter(prefix="/organizations", tags=["organizations"])


@router.post(
    "",
    response_model=OrganizationResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an organization (requires platform admin + MFA)",
)
def create_organization(
    payload: OrganizationCreate,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> OrganizationResponse:
    ctx = authz.authorize_platform(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        permission="platform.org.create",
        request_id=request_id_ctx.get(),
    )
    org = service.create_organization(context=ctx, payload=payload)
    return OrganizationResponse.model_validate(org)


@router.get(
    "",
    response_model=PaginatedResponse[OrganizationResponse],
    summary="List organizations (requires platform admin + MFA)",
)
def list_organizations(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> PaginatedResponse[OrganizationResponse]:
    ctx = authz.authorize_platform(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        permission="platform.org.list",
        request_id=request_id_ctx.get(),
    )
    items, total = service.list_organizations(context=ctx, limit=limit, offset=offset)
    return PaginatedResponse(
        items=[OrganizationResponse.model_validate(item) for item in items],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{organization_id}",
    response_model=OrganizationResponse,
    summary="Retrieve an organization (requires org.read)",
)
def get_organization(
    organization_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> OrganizationResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="org.read",
        request_id=request_id_ctx.get(),
    )
    org = service.get_organization(context=ctx, organization_id=organization_id)
    return OrganizationResponse.model_validate(org)


@router.patch(
    "/{organization_id}",
    response_model=OrganizationResponse,
    summary="Update an organization (requires org.write)",
)
def update_organization(
    organization_id: uuid.UUID,
    payload: OrganizationUpdate,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> OrganizationResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="org.write",
        request_id=request_id_ctx.get(),
    )
    org = service.update_organization(
        context=ctx,
        organization_id=organization_id,
        payload=payload,
    )
    return OrganizationResponse.model_validate(org)


@router.post(
    "/{organization_id}/brands",
    response_model=BrandResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a brand (requires brand.write)",
)
def create_brand(
    organization_id: uuid.UUID,
    payload: BrandCreate,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> BrandResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="brand.write",
        request_id=request_id_ctx.get(),
    )
    brand = service.create_brand(context=ctx, organization_id=organization_id, payload=payload)
    return BrandResponse.model_validate(brand)


@router.get(
    "/{organization_id}/brands",
    response_model=PaginatedResponse[BrandResponse],
    summary="List brands (requires brand.read)",
)
def list_brands(
    organization_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> PaginatedResponse[BrandResponse]:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="brand.read",
        request_id=request_id_ctx.get(),
    )
    items, total = service.list_brands(
        context=ctx,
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
    summary="Retrieve a brand (requires brand.read)",
)
def get_brand(
    organization_id: uuid.UUID,
    brand_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> BrandResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="brand.read",
        request_id=request_id_ctx.get(),
    )
    brand = service.get_brand(
        context=ctx,
        organization_id=organization_id,
        brand_id=brand_id,
    )
    return BrandResponse.model_validate(brand)


@router.patch(
    "/{organization_id}/brands/{brand_id}",
    response_model=BrandResponse,
    summary="Update a brand (requires brand.write)",
)
def update_brand(
    organization_id: uuid.UUID,
    brand_id: uuid.UUID,
    payload: BrandUpdate,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> BrandResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="brand.write",
        request_id=request_id_ctx.get(),
    )
    brand = service.update_brand(
        context=ctx,
        organization_id=organization_id,
        brand_id=brand_id,
        payload=payload,
    )
    return BrandResponse.model_validate(brand)


@router.post(
    "/{organization_id}/brands/{brand_id}/branches",
    response_model=BranchResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a branch (requires branch.write)",
)
def create_branch(
    organization_id: uuid.UUID,
    brand_id: uuid.UUID,
    payload: BranchCreate,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> BranchResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="branch.write",
        request_id=request_id_ctx.get(),
    )
    branch = service.create_branch(
        context=ctx,
        organization_id=organization_id,
        brand_id=brand_id,
        payload=payload,
    )
    return BranchResponse.model_validate(branch)


@router.get(
    "/{organization_id}/branches",
    response_model=PaginatedResponse[BranchResponse],
    summary="List branches within organization scope (requires branch.read)",
)
def list_branches(
    organization_id: uuid.UUID,
    brand_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> PaginatedResponse[BranchResponse]:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="branch.read",
        request_id=request_id_ctx.get(),
    )
    items, total = service.list_branches(
        context=ctx,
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
    summary="Retrieve a branch within authorized branch scope (requires branch.read)",
)
def get_branch(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> BranchResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="branch.read",
        request_id=request_id_ctx.get(),
    )
    # Branch RLS policy filters cleanly when ctx.scope == "branch".
    branch = service.get_branch(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
    )
    return BranchResponse.model_validate(branch)


@router.patch(
    "/{organization_id}/branches/{branch_id}",
    response_model=BranchResponse,
    summary="Update a branch within authorized branch scope (requires branch.write)",
)
def update_branch(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: BranchUpdate,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    service: OrganizationService = Depends(get_organization_service),  # noqa: B008
) -> BranchResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="branch.write",
        request_id=request_id_ctx.get(),
    )
    branch = service.update_branch(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        payload=payload,
    )
    return BranchResponse.model_validate(branch)


# ---- Roles & Memberships ----


@router.get(
    "/{organization_id}/roles",
    response_model=list[RoleResponse],
    summary="List roles visible to this organization (requires member.read)",
)
def list_org_roles(
    organization_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    memberships: MembershipService = Depends(get_membership_service),  # noqa: B008
) -> list[RoleResponse]:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="member.read",
        request_id=request_id_ctx.get(),
    )
    roles = memberships.list_roles(context=ctx)
    return [
        RoleResponse(
            id=r.id,
            organization_id=r.organization_id,
            key=r.key,
            name=r.name,
            scope_level=r.scope_level,
            is_system=r.is_system,
            permissions=sorted(p.code for p in r.permissions),
        )
        for r in roles
    ]


@router.get(
    "/{organization_id}/memberships",
    response_model=list[MembershipResponse],
    summary="List memberships for an organization (requires member.read)",
)
def list_memberships(
    organization_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    memberships: MembershipService = Depends(get_membership_service),  # noqa: B008
) -> list[MembershipResponse]:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="member.read",
        request_id=request_id_ctx.get(),
    )
    return memberships.list_memberships(context=ctx, organization_id=organization_id)


@router.post(
    "/{organization_id}/memberships",
    response_model=MembershipResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Invite a registered user into an organization (requires member.invite)",
)
def invite_member(
    organization_id: uuid.UUID,
    payload: MembershipInviteRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    memberships: MembershipService = Depends(get_membership_service),  # noqa: B008
) -> MembershipResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="member.invite",
        request_id=request_id_ctx.get(),
    )
    return memberships.invite_member(
        context=ctx,
        organization_id=organization_id,
        email=payload.email,
        role_keys=payload.role_keys,
        all_branches=payload.all_branches,
        branch_ids=payload.branch_ids,
    )


@router.post(
    "/{organization_id}/memberships/{membership_id}/accept",
    response_model=MembershipResponse,
    summary="Accept your own pending organization membership invitation",
)
def accept_membership(
    organization_id: uuid.UUID,
    membership_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    memberships: MembershipService = Depends(get_membership_service),  # noqa: B008
) -> MembershipResponse:
    return memberships.accept_invitation(
        user_id=auth.user.id,
        organization_id=organization_id,
        membership_id=membership_id,
        request_id=request_id_ctx.get(),
    )


@router.patch(
    "/{organization_id}/memberships/{membership_id}",
    response_model=MembershipResponse,
    summary="Update membership status, roles, or branch scope (requires member.manage)",
)
def update_membership(
    organization_id: uuid.UUID,
    membership_id: uuid.UUID,
    payload: MembershipUpdateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    memberships: MembershipService = Depends(get_membership_service),  # noqa: B008
) -> MembershipResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="member.manage",
        request_id=request_id_ctx.get(),
    )
    return memberships.update_membership(
        context=ctx,
        organization_id=organization_id,
        membership_id=membership_id,
        status=payload.status,
        role_keys=payload.role_keys,
        all_branches=payload.all_branches,
        branch_ids=payload.branch_ids,
    )
