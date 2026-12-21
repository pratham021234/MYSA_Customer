"""Branch-scoped venue configuration and private asset retrieval endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response

from app.api.deps import (
    get_authorization_service,
    get_current_session,
    get_onboarding_service,
    get_storage_provider,
    get_venue_config_service,
)
from app.core.exceptions import NotFoundError
from app.core.logging import request_id_ctx
from app.schemas.venue import (
    OperatingHoursPayload,
    OperatingHoursResponse,
    PoliciesPayload,
    ServiceModeResponse,
    ServiceModesPayload,
    VenueConfigResponse,
    VenuePolicyResponse,
    VenueProfilePayload,
    VenueProfileResponse,
)
from app.services.auth import AuthenticatedSession
from app.services.authorization import AuthorizationService
from app.services.onboarding import OnboardingService, VenueConfigService
from app.services.storage import StorageProvider

router = APIRouter(prefix="/organizations/{organization_id}", tags=["venue"])


@router.get(
    "/branches/{branch_id}/venue",
    response_model=VenueConfigResponse,
    summary="Get venue profile, hours, service modes, and active policies (requires venue.read)",
)
def get_venue_config(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    venue_service: VenueConfigService = Depends(get_venue_config_service),  # noqa: B008
) -> VenueConfigResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="venue.read",
        request_id=request_id_ctx.get(),
    )
    profile, hours, services, policies = venue_service.get_venue_config(
        context=ctx, organization_id=organization_id, branch_id=branch_id
    )
    return VenueConfigResponse(
        branch_id=branch_id,
        organization_id=organization_id,
        profile=VenueProfileResponse.model_validate(profile) if profile else None,
        operating_hours=[OperatingHoursResponse.model_validate(h) for h in hours],
        service_modes=[ServiceModeResponse.model_validate(s) for s in services],
        policies=[VenuePolicyResponse.model_validate(p) for p in policies],
    )


@router.put(
    "/branches/{branch_id}/venue/profile",
    response_model=VenueProfileResponse,
    summary="Update venue profile & preferences (requires venue.write)",
)
def update_venue_profile(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: VenueProfilePayload,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    venue_service: VenueConfigService = Depends(get_venue_config_service),  # noqa: B008
) -> VenueProfileResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="venue.write",
        request_id=request_id_ctx.get(),
    )
    profile = venue_service.upsert_profile(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        payload=payload,
    )
    return VenueProfileResponse.model_validate(profile)


@router.put(
    "/branches/{branch_id}/venue/hours",
    response_model=list[OperatingHoursResponse],
    summary="Replace weekly operating hours (requires venue.hours.write)",
)
def update_venue_hours(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: OperatingHoursPayload,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    venue_service: VenueConfigService = Depends(get_venue_config_service),  # noqa: B008
) -> list[OperatingHoursResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="venue.hours.write",
        request_id=request_id_ctx.get(),
    )
    rows = venue_service.replace_operating_hours(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        intervals=payload.intervals,
    )
    return [OperatingHoursResponse.model_validate(r) for r in rows]


@router.put(
    "/branches/{branch_id}/venue/services",
    response_model=list[ServiceModeResponse],
    summary="Update venue service modes (requires venue.services.write)",
)
def update_venue_services(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: ServiceModesPayload,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    venue_service: VenueConfigService = Depends(get_venue_config_service),  # noqa: B008
) -> list[ServiceModeResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="venue.services.write",
        request_id=request_id_ctx.get(),
    )
    rows = venue_service.upsert_service_modes(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        payload=payload,
    )
    return [ServiceModeResponse.model_validate(r) for r in rows]


@router.put(
    "/branches/{branch_id}/venue/policies",
    response_model=list[VenuePolicyResponse],
    summary="Publish new versions of venue policies (requires venue.policies.write)",
)
def update_venue_policies(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: PoliciesPayload,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    venue_service: VenueConfigService = Depends(get_venue_config_service),  # noqa: B008
) -> list[VenuePolicyResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="venue.policies.write",
        request_id=request_id_ctx.get(),
    )
    rows = venue_service.upsert_policies(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        payload=payload,
    )
    return [VenuePolicyResponse.model_validate(r) for r in rows]


@router.get(
    "/assets/{asset_id}",
    summary="Retrieve a private tenant-scoped storage asset (requires brand.read)",
)
def download_org_asset(
    organization_id: uuid.UUID,
    asset_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    onboarding: OnboardingService = Depends(get_onboarding_service),  # noqa: B008
    storage: StorageProvider = Depends(get_storage_provider),  # noqa: B008
) -> Response:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="brand.read",
        request_id=request_id_ctx.get(),
    )
    asset = onboarding.get_asset_for_org(
        context=ctx, organization_id=organization_id, asset_id=asset_id
    )
    try:
        content = storage.read_bytes(object_key=asset.object_key)
    except FileNotFoundError as exc:
        raise NotFoundError("Stored file object is missing.") from exc
    return Response(
        content=content,
        media_type=asset.content_type,
        headers={
            "Content-Disposition": f'inline; filename="{asset.original_filename}"',
            "Cache-Control": "private, max-age=300",
        },
    )
