"""WHITE restaurant onboarding API endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, File, UploadFile, status

from app.api.deps import (
    get_app_settings,
    get_current_session,
    get_onboarding_service,
    get_storage_provider,
)
from app.core.config import Settings
from app.core.logging import request_id_ctx
from app.schemas.venue import (
    OnboardingBranchRequest,
    OnboardingBrandRequest,
    OnboardingOrganizationRequest,
    OnboardingStartRequest,
    OnboardingStatusResponse,
    OnboardingVenuePayload,
    OperatingHoursResponse,
    ServiceModeResponse,
    StorageAssetResponse,
    VenueConfigResponse,
    VenuePolicyResponse,
    VenueProfileResponse,
)
from app.services.auth import AuthenticatedSession
from app.services.onboarding import OnboardingService
from app.services.storage import StorageProvider

router = APIRouter(prefix="/onboarding", tags=["onboarding"])


def _to_status_response(
    *,
    snapshot: dict[str, object],
) -> OnboardingStatusResponse:
    venue_resp: VenueConfigResponse | None = None
    venue_tuple = snapshot.get("venue_tuple")
    if venue_tuple is not None and snapshot["organization_id"] and snapshot["branch_id"]:
        profile, hours, services, policies = venue_tuple  # type: ignore[misc]
        venue_resp = VenueConfigResponse(
            branch_id=snapshot["branch_id"],  # type: ignore[arg-type]
            organization_id=snapshot["organization_id"],  # type: ignore[arg-type]
            profile=VenueProfileResponse.model_validate(profile) if profile else None,
            operating_hours=[OperatingHoursResponse.model_validate(h) for h in hours],
            service_modes=[ServiceModeResponse.model_validate(s) for s in services],
            policies=[VenuePolicyResponse.model_validate(p) for p in policies],
        )
    return OnboardingStatusResponse(
        session_id=snapshot["session_id"],  # type: ignore[arg-type]
        vertical=str(snapshot["vertical"]),
        current_step=snapshot["current_step"],  # type: ignore[arg-type]
        organization_id=snapshot["organization_id"],  # type: ignore[arg-type]
        brand_id=snapshot["brand_id"],  # type: ignore[arg-type]
        branch_id=snapshot["branch_id"],  # type: ignore[arg-type]
        storage_configured=bool(snapshot["storage_configured"]),
        completed_at=snapshot["completed_at"],  # type: ignore[arg-type]
        organization=snapshot["organization"],  # type: ignore[arg-type]
        brand=snapshot["brand"],  # type: ignore[arg-type]
        branch=snapshot["branch"],  # type: ignore[arg-type]
        venue=venue_resp,
    )


@router.get(
    "/status",
    response_model=OnboardingStatusResponse,
    summary="Get or resume server-authoritative WHITE onboarding status",
)
def get_onboarding_status(
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    onboarding: OnboardingService = Depends(get_onboarding_service),  # noqa: B008
    storage: StorageProvider = Depends(get_storage_provider),  # noqa: B008
) -> OnboardingStatusResponse:
    ob = onboarding.get_or_start_session(
        user_id=auth.user.id,
        request_id=request_id_ctx.get(),
        create_if_missing=True,
    )
    assert ob is not None
    snapshot = onboarding.build_status_snapshot(
        user_id=auth.user.id,
        ob=ob,
        storage_configured=storage.is_configured,
        request_id=request_id_ctx.get(),
    )
    return _to_status_response(snapshot=snapshot)


@router.post(
    "/start",
    response_model=OnboardingStatusResponse,
    summary="Start (or resume) a WHITE onboarding session",
)
def start_onboarding(
    payload: OnboardingStartRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    onboarding: OnboardingService = Depends(get_onboarding_service),  # noqa: B008
    storage: StorageProvider = Depends(get_storage_provider),  # noqa: B008
) -> OnboardingStatusResponse:
    ob = onboarding.get_or_start_session(
        user_id=auth.user.id,
        idempotency_key=payload.idempotency_key,
        request_id=request_id_ctx.get(),
        create_if_missing=True,
    )
    assert ob is not None
    snapshot = onboarding.build_status_snapshot(
        user_id=auth.user.id,
        ob=ob,
        storage_configured=storage.is_configured,
        request_id=request_id_ctx.get(),
    )
    return _to_status_response(snapshot=snapshot)


@router.post(
    "/organization",
    response_model=OnboardingStatusResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create organization and assign creator as org_owner atomically",
)
def create_onboarding_organization(
    payload: OnboardingOrganizationRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    onboarding: OnboardingService = Depends(get_onboarding_service),  # noqa: B008
    storage: StorageProvider = Depends(get_storage_provider),  # noqa: B008
) -> OnboardingStatusResponse:
    ob, _org = onboarding.create_organization(
        user_id=auth.user.id,
        payload=payload,
        request_id=request_id_ctx.get(),
    )
    snapshot = onboarding.build_status_snapshot(
        user_id=auth.user.id,
        ob=ob,
        storage_configured=storage.is_configured,
        request_id=request_id_ctx.get(),
    )
    return _to_status_response(snapshot=snapshot)


@router.put(
    "/brand",
    response_model=OnboardingStatusResponse,
    summary="Create or update the organization's restaurant brand identity",
)
def configure_onboarding_brand(
    payload: OnboardingBrandRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    onboarding: OnboardingService = Depends(get_onboarding_service),  # noqa: B008
    storage: StorageProvider = Depends(get_storage_provider),  # noqa: B008
) -> OnboardingStatusResponse:
    ob, _brand = onboarding.configure_brand(
        user_id=auth.user.id,
        payload=payload,
        request_id=request_id_ctx.get(),
    )
    snapshot = onboarding.build_status_snapshot(
        user_id=auth.user.id,
        ob=ob,
        storage_configured=storage.is_configured,
        request_id=request_id_ctx.get(),
    )
    return _to_status_response(snapshot=snapshot)


@router.post(
    "/brand/logo",
    response_model=StorageAssetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload validated PNG/JPEG/WebP brand logo (503 when storage unconfigured)",
)
async def upload_onboarding_brand_logo(
    file: UploadFile = File(...),  # noqa: B008
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    onboarding: OnboardingService = Depends(get_onboarding_service),  # noqa: B008
    storage: StorageProvider = Depends(get_storage_provider),  # noqa: B008
) -> StorageAssetResponse:
    # Read at most max_bytes + 1 so oversized payloads cannot exhaust memory.
    data = await file.read(settings.MAX_UPLOAD_BYTES + 1)
    asset = onboarding.attach_brand_logo(
        user_id=auth.user.id,
        storage=storage,
        filename=file.filename or "logo",
        content_type=file.content_type or "application/octet-stream",
        data=data,
        request_id=request_id_ctx.get(),
    )
    return StorageAssetResponse.model_validate(asset)


@router.post(
    "/branch",
    response_model=OnboardingStatusResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create or update the first restaurant venue / branch",
)
def configure_onboarding_branch(
    payload: OnboardingBranchRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    onboarding: OnboardingService = Depends(get_onboarding_service),  # noqa: B008
    storage: StorageProvider = Depends(get_storage_provider),  # noqa: B008
) -> OnboardingStatusResponse:
    ob, _branch = onboarding.create_or_update_branch(
        user_id=auth.user.id,
        payload=payload,
        request_id=request_id_ctx.get(),
    )
    snapshot = onboarding.build_status_snapshot(
        user_id=auth.user.id,
        ob=ob,
        storage_configured=storage.is_configured,
        request_id=request_id_ctx.get(),
    )
    return _to_status_response(snapshot=snapshot)


@router.put(
    "/venue",
    response_model=OnboardingStatusResponse,
    summary="Configure venue profile, operating hours, service modes, and policies",
)
def configure_onboarding_venue(
    payload: OnboardingVenuePayload,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    onboarding: OnboardingService = Depends(get_onboarding_service),  # noqa: B008
    storage: StorageProvider = Depends(get_storage_provider),  # noqa: B008
) -> OnboardingStatusResponse:
    ob = onboarding.configure_venue(
        user_id=auth.user.id,
        payload=payload,
        request_id=request_id_ctx.get(),
    )
    snapshot = onboarding.build_status_snapshot(
        user_id=auth.user.id,
        ob=ob,
        storage_configured=storage.is_configured,
        request_id=request_id_ctx.get(),
    )
    return _to_status_response(snapshot=snapshot)


@router.post(
    "/complete",
    response_model=OnboardingStatusResponse,
    summary="Confirm setup and activate the first restaurant venue",
)
def complete_onboarding(
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    onboarding: OnboardingService = Depends(get_onboarding_service),  # noqa: B008
    storage: StorageProvider = Depends(get_storage_provider),  # noqa: B008
) -> OnboardingStatusResponse:
    ob = onboarding.complete_onboarding(
        user_id=auth.user.id,
        request_id=request_id_ctx.get(),
    )
    snapshot = onboarding.build_status_snapshot(
        user_id=auth.user.id,
        ob=ob,
        storage_configured=storage.is_configured,
        request_id=request_id_ctx.get(),
    )
    return _to_status_response(snapshot=snapshot)
