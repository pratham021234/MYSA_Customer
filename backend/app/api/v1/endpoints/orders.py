"""Guest-session customer ordering endpoints and RBAC-gated staff transition foundations."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, status

from app.api.deps import (
    get_authorization_service,
    get_current_session,
    get_order_service,
    get_rate_limiter,
)
from app.core.exceptions import ForbiddenError
from app.core.logging import request_id_ctx
from app.core.rate_limit import PUBLIC_ORDER_RATE_LIMITS, RateLimiter
from app.core.security import (
    CSRF_HEADER_NAME,
    GUEST_CSRF_COOKIE,
    GUEST_SESSION_COOKIE,
    constant_time_equals,
)
from app.schemas.order import (
    CartValidateRequest,
    CartValidateResponse,
    OrderItemCancellationRequestCreate,
    OrderItemCancelRequest,
    OrderSubmitRequest,
    PublicOrderResponse,
    StaffCancellationReviewRequest,
    StaffDispatchItemRequest,
    StaffOrderResponse,
)
from app.services.auth import AuthenticatedSession
from app.services.authorization import AuthorizationService
from app.services.orders import OrderService

public_router = APIRouter(prefix="/public/orders", tags=["public-orders"])
staff_router = APIRouter(
    prefix="/organizations/{organization_id}/branches/{branch_id}/orders",
    tags=["orders-staff-foundation"],
)


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _require_guest_csrf(request: Request) -> None:
    cookie_tok = request.cookies.get(GUEST_CSRF_COOKIE, "")
    header_tok = request.headers.get(CSRF_HEADER_NAME, "")
    if not cookie_tok or not header_tok or not constant_time_equals(cookie_tok, header_tok):
        raise ForbiddenError(
            message="Invalid or missing guest CSRF token.",
            code="csrf_validation_failed",
        )


# --- Public Anonymous Guest Ordering Endpoints ---


@public_router.post("/cart/validate", response_model=CartValidateResponse)
def validate_guest_cart(
    payload: CartValidateRequest,
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    order_service: OrderService = Depends(get_order_service),  # noqa: B008
) -> CartValidateResponse:
    limiter.enforce(PUBLIC_ORDER_RATE_LIMITS["cart_validate"], _client_ip(request))
    _require_guest_csrf(request)
    return order_service.validate_cart(
        session_cookie_token=request.cookies.get(GUEST_SESSION_COOKIE),
        payload=payload,
    )


@public_router.post("", response_model=PublicOrderResponse, status_code=status.HTTP_201_CREATED)
def submit_guest_order(
    payload: OrderSubmitRequest,
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    order_service: OrderService = Depends(get_order_service),  # noqa: B008
) -> PublicOrderResponse:
    limiter.enforce(PUBLIC_ORDER_RATE_LIMITS["order_submit"], _client_ip(request))
    _require_guest_csrf(request)
    return order_service.submit_order(
        session_cookie_token=request.cookies.get(GUEST_SESSION_COOKIE),
        payload=payload,
    )


@public_router.post("/{order_ref}/confirm", response_model=PublicOrderResponse)
def confirm_guest_order(
    order_ref: str,
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    order_service: OrderService = Depends(get_order_service),  # noqa: B008
) -> PublicOrderResponse:
    limiter.enforce(PUBLIC_ORDER_RATE_LIMITS["order_confirm"], _client_ip(request))
    _require_guest_csrf(request)
    return order_service.confirm_order(
        session_cookie_token=request.cookies.get(GUEST_SESSION_COOKIE),
        order_ref=order_ref,
    )


@public_router.get("", response_model=list[PublicOrderResponse])
def list_guest_orders(
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    order_service: OrderService = Depends(get_order_service),  # noqa: B008
) -> list[PublicOrderResponse]:
    limiter.enforce(PUBLIC_ORDER_RATE_LIMITS["order_read"], _client_ip(request))
    return order_service.list_guest_orders(
        session_cookie_token=request.cookies.get(GUEST_SESSION_COOKIE),
    )


@public_router.get("/{order_ref}", response_model=PublicOrderResponse)
def get_guest_order(
    order_ref: str,
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    order_service: OrderService = Depends(get_order_service),  # noqa: B008
) -> PublicOrderResponse:
    limiter.enforce(PUBLIC_ORDER_RATE_LIMITS["order_read"], _client_ip(request))
    return order_service.get_guest_order(
        session_cookie_token=request.cookies.get(GUEST_SESSION_COOKIE),
        order_ref=order_ref,
    )


@public_router.post(
    "/{order_ref}/items/{item_ref}/cancel", response_model=PublicOrderResponse
)
def cancel_guest_order_item(
    order_ref: str,
    item_ref: str,
    payload: OrderItemCancelRequest,
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    order_service: OrderService = Depends(get_order_service),  # noqa: B008
) -> PublicOrderResponse:
    limiter.enforce(PUBLIC_ORDER_RATE_LIMITS["order_cancel"], _client_ip(request))
    _require_guest_csrf(request)
    return order_service.cancel_order_item_direct(
        session_cookie_token=request.cookies.get(GUEST_SESSION_COOKIE),
        order_ref=order_ref,
        item_ref=item_ref,
        payload=payload,
    )


@public_router.post(
    "/{order_ref}/items/{item_ref}/cancellation-request",
    response_model=PublicOrderResponse,
)
def request_guest_post_dispatch_cancel(
    order_ref: str,
    item_ref: str,
    payload: OrderItemCancellationRequestCreate,
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    order_service: OrderService = Depends(get_order_service),  # noqa: B008
) -> PublicOrderResponse:
    limiter.enforce(PUBLIC_ORDER_RATE_LIMITS["order_cancel"], _client_ip(request))
    _require_guest_csrf(request)
    return order_service.submit_post_dispatch_cancellation_request(
        session_cookie_token=request.cookies.get(GUEST_SESSION_COOKIE),
        order_ref=order_ref,
        item_ref=item_ref,
        payload=payload,
    )


# --- Staff Backend Transition Foundations (RBAC-only; Step 8 UI deferred) ---


@staff_router.get("", response_model=list[StaffOrderResponse])
def staff_list_orders(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    status_filter: str | None = None,
    search: str | None = None,
    sort: str = "newest",
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    order_service: OrderService = Depends(get_order_service),  # noqa: B008
) -> list[StaffOrderResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="order.read",
        request_id=request_id_ctx.get(),
    )
    return order_service.list_branch_orders(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        status_filter=status_filter,
        search=search,
        sort=sort,
    )


@staff_router.post(
    "/{order_id}/items/{order_item_id}/dispatch", response_model=StaffOrderResponse
)
def staff_dispatch_item(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    order_id: uuid.UUID,
    order_item_id: uuid.UUID,
    payload: StaffDispatchItemRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    order_service: OrderService = Depends(get_order_service),  # noqa: B008
) -> StaffOrderResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="order.dispatch",
        request_id=request_id_ctx.get(),
    )
    return order_service.dispatch_order_item(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        order_id=order_id,
        order_item_id=order_item_id,
        payload=payload,
    )


@staff_router.post(
    "/{order_id}/cancellations/{cancellation_id}/review",
    response_model=StaffOrderResponse,
)
def staff_review_cancellation(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    order_id: uuid.UUID,
    cancellation_id: uuid.UUID,
    payload: StaffCancellationReviewRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    order_service: OrderService = Depends(get_order_service),  # noqa: B008
) -> StaffOrderResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="order.cancellation.review",
        request_id=request_id_ctx.get(),
    )
    return order_service.review_cancellation_request(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        order_id=order_id,
        cancellation_id=cancellation_id,
        payload=payload,
    )
