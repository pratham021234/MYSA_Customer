"""Kitchen stations, routing assignments, explicit dispatch, KDS & authenticated SSE streams."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import text

from app.api.deps import (
    get_app_settings,
    get_authorization_service,
    get_current_session,
    get_db,
    get_kitchen_service,
    get_order_service,
)
from app.core.config import Settings
from app.core.exceptions import AppError
from app.core.logging import request_id_ctx
from app.core.realtime import guest_session_channel as guest_channel
from app.core.realtime import sse_event_generator, staff_branch_channel, station_channel
from app.core.security import GUEST_SESSION_COOKIE, hash_token
from app.schemas.kitchen import (
    KdsItemActionRequest,
    KitchenAssignmentCreateRequest,
    KitchenAssignmentResponse,
    KitchenStationCreateRequest,
    KitchenStationResponse,
    KitchenStationUpdateRequest,
    KitchenTicketResponse,
    OrderDispatchRequest,
)
from app.schemas.order import StaffOrderResponse
from app.services.auth import AuthenticatedSession
from app.services.authorization import AuthorizationService
from app.services.kitchen import KitchenService
from app.services.orders import OrderService

router = APIRouter(
    prefix="/organizations/{organization_id}/branches/{branch_id}",
    tags=["staff-kitchen-kds"],
)
public_stream_router = APIRouter(prefix="/public/orders", tags=["public-orders"])


# --- Rich Staff Order Inbox & Full/Partial Dispatch ---


@router.get("/orders/detail/{order_id}", response_model=StaffOrderResponse)
def get_branch_order_detail(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    order_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    order_service: OrderService = Depends(get_order_service),  # noqa: B008
) -> StaffOrderResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="order.read",
        request_id=request_id_ctx.get(),
    )
    return order_service.get_branch_order(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        order_id=order_id,
    )


@router.post(
    "/orders/{order_id}/dispatch",
    response_model=list[KitchenTicketResponse],
    status_code=status.HTTP_201_CREATED,
)
def dispatch_order_to_kitchen(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    order_id: uuid.UUID,
    payload: OrderDispatchRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    kitchen_service: KitchenService = Depends(get_kitchen_service),  # noqa: B008
) -> list[KitchenTicketResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="order.dispatch",
        request_id=request_id_ctx.get(),
    )
    return kitchen_service.dispatch_order(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        order_id=order_id,
        payload=payload,
    )


# --- Kitchen Stations & Deterministic Routing ---


@router.get("/kitchen/stations", response_model=list[KitchenStationResponse])
def list_kitchen_stations(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    kitchen_service: KitchenService = Depends(get_kitchen_service),  # noqa: B008
) -> list[KitchenStationResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="kds.view",
        request_id=request_id_ctx.get(),
    )
    return kitchen_service.list_stations(
        context=ctx, organization_id=organization_id, branch_id=branch_id
    )


@router.post(
    "/kitchen/stations",
    response_model=KitchenStationResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_kitchen_station(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: KitchenStationCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    kitchen_service: KitchenService = Depends(get_kitchen_service),  # noqa: B008
) -> KitchenStationResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="kitchen.station.manage",
        request_id=request_id_ctx.get(),
    )
    return kitchen_service.create_station(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        payload=payload,
    )


@router.patch("/kitchen/stations/{station_id}", response_model=KitchenStationResponse)
def update_kitchen_station(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    station_id: uuid.UUID,
    payload: KitchenStationUpdateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    kitchen_service: KitchenService = Depends(get_kitchen_service),  # noqa: B008
) -> KitchenStationResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="kitchen.station.manage",
        request_id=request_id_ctx.get(),
    )
    return kitchen_service.update_station(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        station_id=station_id,
        payload=payload,
    )


@router.post("/kitchen/stations/{station_id}/deactivate", response_model=KitchenStationResponse)
def deactivate_kitchen_station(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    station_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    kitchen_service: KitchenService = Depends(get_kitchen_service),  # noqa: B008
) -> KitchenStationResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="kitchen.station.manage",
        request_id=request_id_ctx.get(),
    )
    return kitchen_service.deactivate_station(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        station_id=station_id,
    )


@router.get("/kitchen/assignments", response_model=list[KitchenAssignmentResponse])
def list_kitchen_assignments(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    kitchen_service: KitchenService = Depends(get_kitchen_service),  # noqa: B008
) -> list[KitchenAssignmentResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="kds.view",
        request_id=request_id_ctx.get(),
    )
    return kitchen_service.list_assignments(
        context=ctx, organization_id=organization_id, branch_id=branch_id
    )


@router.post(
    "/kitchen/assignments",
    response_model=KitchenAssignmentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_kitchen_assignment(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: KitchenAssignmentCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    kitchen_service: KitchenService = Depends(get_kitchen_service),  # noqa: B008
) -> KitchenAssignmentResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="kitchen.station.manage",
        request_id=request_id_ctx.get(),
    )
    return kitchen_service.create_assignment(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        payload=payload,
    )


@router.delete(
    "/kitchen/assignments/{assignment_id}", status_code=status.HTTP_204_NO_CONTENT
)
def delete_kitchen_assignment(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    assignment_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    kitchen_service: KitchenService = Depends(get_kitchen_service),  # noqa: B008
) -> Response:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="kitchen.station.manage",
        request_id=request_id_ctx.get(),
    )
    kitchen_service.delete_assignment(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        assignment_id=assignment_id,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- KDS Ticket Queue & Item-Level Transitions ---


@router.get("/kds/tickets", response_model=list[KitchenTicketResponse])
def list_kds_tickets(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    station_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    status_filter: str | None = Query(default=None, alias="status"),
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    kitchen_service: KitchenService = Depends(get_kitchen_service),  # noqa: B008
) -> list[KitchenTicketResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="kds.view",
        request_id=request_id_ctx.get(),
    )
    return kitchen_service.list_kds_tickets(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        station_id=station_id,
        status_filter=status_filter,
    )


@router.post(
    "/kds/tickets/{ticket_id}/items/{ticket_item_id}/action",
    response_model=KitchenTicketResponse,
)
def perform_kds_item_action(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    ticket_id: uuid.UUID,
    ticket_item_id: uuid.UUID,
    payload: KdsItemActionRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    kitchen_service: KitchenService = Depends(get_kitchen_service),  # noqa: B008
) -> KitchenTicketResponse:
    perm_map = {
        "start": "kds.prepare",
        "ready": "kds.prepare",
        "delay": "kds.prepare",
        "note": "kds.prepare",
        "recall": "kds.recall",
        "complete": "kds.complete",
    }
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission=perm_map[payload.action],
        request_id=request_id_ctx.get(),
    )
    return kitchen_service.perform_kds_action(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        ticket_id=ticket_id,
        ticket_item_id=ticket_item_id,
        payload=payload,
    )


# --- Authenticated Real-Time SSE Streams ---


@router.get("/events/stream")
async def stream_branch_events(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    station_id: uuid.UUID | None = Query(default=None),  # noqa: B008
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
) -> StreamingResponse:
    perm = "kds.view" if station_id is not None else "order.read"
    authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission=perm,
        request_id=request_id_ctx.get(),
    )
    channels = (
        [station_channel(organization_id, branch_id, station_id)]
        if station_id is not None
        else [staff_branch_channel(organization_id, branch_id)]
    )
    return StreamingResponse(
        sse_event_generator(settings=settings, channels=channels),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@public_stream_router.get("/stream")
async def stream_guest_order_events(
    request: Request,
    db=Depends(get_db),  # noqa: B008, ANN001
    settings: Settings = Depends(get_app_settings),  # noqa: B008
) -> StreamingResponse:
    token = request.cookies.get(GUEST_SESSION_COOKIE)
    if not token:
        raise AppError(
            code="guest_session_required",
            message="Guest session cookie is required for live updates.",
            status_code=401,
        )
    sess = (
        db.execute(
            text("SELECT * FROM public.mysa_lookup_guest_session_by_hash(:h)"),
            {"h": hash_token(token)},
        )
        .mappings()
        .first()
    )
    if sess is None or sess["status"] != "active":
        raise AppError(
            code="guest_session_invalid",
            message="Guest session is invalid or inactive.",
            status_code=401,
        )
    session_id: uuid.UUID = sess["session_id"]
    return StreamingResponse(
        sse_event_generator(settings=settings, channels=[guest_channel(session_id)]),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
