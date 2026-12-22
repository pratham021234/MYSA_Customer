"""Admin table/QR management routes and rate-limited public QR/customer menu routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import (
    get_app_settings,
    get_authorization_service,
    get_current_session,
    get_qr_service,
    get_rate_limiter,
)
from app.core.config import Settings
from app.core.exceptions import ForbiddenError
from app.core.logging import request_id_ctx
from app.core.rate_limit import PUBLIC_QR_RATE_LIMITS, RateLimiter
from app.core.security import (
    CSRF_HEADER_NAME,
    GUEST_CSRF_COOKIE,
    GUEST_SESSION_COOKIE,
    constant_time_equals,
    generate_csrf_token,
)
from app.schemas.qr import (
    DiningTableCreateRequest,
    DiningTableResponse,
    DiningTableUpdateRequest,
    PublicCustomerMenuResponse,
    PublicQrResolveResponse,
    QrIdentityCreateRequest,
    QrIdentityIssuedResponse,
    QrIdentityResponse,
    QrIdentityStatusUpdateRequest,
)
from app.services.auth import AuthenticatedSession
from app.services.authorization import AuthorizationService
from app.services.qr import QrService

admin_router = APIRouter(
    prefix="/organizations/{organization_id}/branches/{branch_id}",
    tags=["tables-qr"],
)
public_router = APIRouter(prefix="/public", tags=["public-menu"])


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _set_guest_cookies(
    response: Response,
    *,
    settings: Settings,
    session_token: str,
) -> None:
    max_age = settings.GUEST_SESSION_TTL_SECONDS
    response.set_cookie(
        key=GUEST_SESSION_COOKIE,
        value=session_token,
        httponly=True,
        secure=settings.effective_cookie_secure,
        samesite=settings.COOKIE_SAMESITE,
        max_age=max_age,
        path="/",
        domain=settings.COOKIE_DOMAIN,
    )
    response.set_cookie(
        key=GUEST_CSRF_COOKIE,
        value=generate_csrf_token(),
        httponly=False,
        secure=settings.effective_cookie_secure,
        samesite=settings.COOKIE_SAMESITE,
        max_age=max_age,
        path="/",
        domain=settings.COOKIE_DOMAIN,
    )


def _clear_guest_cookies(response: Response, *, settings: Settings) -> None:
    for name in (GUEST_SESSION_COOKIE, GUEST_CSRF_COOKIE):
        response.delete_cookie(
            key=name,
            path="/",
            domain=settings.COOKIE_DOMAIN,
        )


# --- Admin: Dining Tables ---


@admin_router.get("/tables", response_model=list[DiningTableResponse])
def list_tables(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    include_archived: bool = False,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    qr_service: QrService = Depends(get_qr_service),  # noqa: B008
) -> list[DiningTableResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="table.read",
        request_id=request_id_ctx.get(),
    )
    return qr_service.list_tables(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        include_archived=include_archived,
    )


@admin_router.post(
    "/tables",
    response_model=DiningTableResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_table(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: DiningTableCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    qr_service: QrService = Depends(get_qr_service),  # noqa: B008
) -> DiningTableResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="table.create",
        request_id=request_id_ctx.get(),
    )
    return qr_service.create_table(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        payload=payload,
    )


@admin_router.patch("/tables/{table_id}", response_model=DiningTableResponse)
def update_table(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    table_id: uuid.UUID,
    payload: DiningTableUpdateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    qr_service: QrService = Depends(get_qr_service),  # noqa: B008
) -> DiningTableResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="table.update",
        request_id=request_id_ctx.get(),
    )
    return qr_service.update_table(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        table_id=table_id,
        payload=payload,
    )


@admin_router.post("/tables/{table_id}/deactivate", response_model=DiningTableResponse)
def deactivate_table(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    table_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    qr_service: QrService = Depends(get_qr_service),  # noqa: B008
) -> DiningTableResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="table.deactivate",
        request_id=request_id_ctx.get(),
    )
    return qr_service.deactivate_table(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        table_id=table_id,
    )


# --- Admin: QR Credentials ---


@admin_router.get("/qr-codes", response_model=list[QrIdentityResponse])
def list_qrs(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    qr_service: QrService = Depends(get_qr_service),  # noqa: B008
) -> list[QrIdentityResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="qr.read",
        request_id=request_id_ctx.get(),
    )
    return qr_service.list_qrs(
        context=ctx, organization_id=organization_id, branch_id=branch_id
    )


@admin_router.post(
    "/qr-codes",
    response_model=QrIdentityIssuedResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_qr(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: QrIdentityCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    qr_service: QrService = Depends(get_qr_service),  # noqa: B008
) -> QrIdentityIssuedResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="qr.create",
        request_id=request_id_ctx.get(),
    )
    return qr_service.create_qr(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        payload=payload,
    )


@admin_router.get("/qr-codes/{qr_id}", response_model=QrIdentityResponse)
def get_qr(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    qr_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    qr_service: QrService = Depends(get_qr_service),  # noqa: B008
) -> QrIdentityResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="qr.read",
        request_id=request_id_ctx.get(),
    )
    return qr_service.get_qr(
        context=ctx, organization_id=organization_id, branch_id=branch_id, qr_id=qr_id
    )


@admin_router.patch("/qr-codes/{qr_id}/status", response_model=QrIdentityResponse)
def update_qr_status(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    qr_id: uuid.UUID,
    payload: QrIdentityStatusUpdateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    qr_service: QrService = Depends(get_qr_service),  # noqa: B008
) -> QrIdentityResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="qr.revoke",
        request_id=request_id_ctx.get(),
    )
    return qr_service.set_qr_status(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        qr_id=qr_id,
        status=payload.status,
    )


@admin_router.post("/qr-codes/{qr_id}/revoke", response_model=QrIdentityResponse)
def revoke_qr(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    qr_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    qr_service: QrService = Depends(get_qr_service),  # noqa: B008
) -> QrIdentityResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="qr.revoke",
        request_id=request_id_ctx.get(),
    )
    return qr_service.revoke_qr(
        context=ctx, organization_id=organization_id, branch_id=branch_id, qr_id=qr_id
    )


@admin_router.post("/qr-codes/{qr_id}/rotate", response_model=QrIdentityIssuedResponse)
def rotate_qr(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    qr_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    qr_service: QrService = Depends(get_qr_service),  # noqa: B008
) -> QrIdentityIssuedResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="qr.rotate",
        request_id=request_id_ctx.get(),
    )
    return qr_service.rotate_qr(
        context=ctx, organization_id=organization_id, branch_id=branch_id, qr_id=qr_id
    )


# --- Public Anonymous Customer Routes (Rate-Limited, No Admin Exposure) ---


@public_router.post("/qr/{qr_token}/resolve", response_model=PublicQrResolveResponse)
def resolve_public_qr(
    qr_token: str,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    qr_service: QrService = Depends(get_qr_service),  # noqa: B008
) -> PublicQrResolveResponse:
    limiter.enforce(PUBLIC_QR_RATE_LIMITS["qr_resolve"], _client_ip(request))
    existing = request.cookies.get(GUEST_SESSION_COOKIE)
    result, new_cookie_token = qr_service.resolve_qr(
        raw_token=qr_token,
        existing_session_token=existing,
    )
    if new_cookie_token is not None:
        _set_guest_cookies(response, settings=settings, session_token=new_cookie_token)
    return result


@public_router.get("/menu/{public_reference}", response_model=PublicCustomerMenuResponse)
def get_public_customer_menu(
    public_reference: str,
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    qr_service: QrService = Depends(get_qr_service),  # noqa: B008
) -> PublicCustomerMenuResponse:
    limiter.enforce(PUBLIC_QR_RATE_LIMITS["public_menu"], _client_ip(request))
    session_token = request.cookies.get(GUEST_SESSION_COOKIE)
    return qr_service.get_public_menu(
        public_reference=public_reference,
        session_cookie_token=session_token,
    )


@public_router.post("/session/end", status_code=status.HTTP_204_NO_CONTENT)
def end_public_guest_session(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    qr_service: QrService = Depends(get_qr_service),  # noqa: B008
) -> Response:
    limiter.enforce(PUBLIC_QR_RATE_LIMITS["session_end"], _client_ip(request))
    session_token = request.cookies.get(GUEST_SESSION_COOKIE)
    if session_token:
        csrf_cookie = request.cookies.get(GUEST_CSRF_COOKIE, "")
        csrf_header = request.headers.get(CSRF_HEADER_NAME, "")
        if (
            not csrf_cookie
            or not csrf_header
            or not constant_time_equals(csrf_cookie, csrf_header)
        ):
            raise ForbiddenError(
                message="Invalid or missing guest CSRF token.",
                code="csrf_validation_failed",
            )
    qr_service.end_guest_session(session_cookie_token=session_token)
    out = Response(status_code=status.HTTP_204_NO_CONTENT)
    _clear_guest_cookies(out, settings=settings)
    return out
