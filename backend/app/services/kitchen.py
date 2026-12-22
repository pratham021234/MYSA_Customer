"""WHITE Kitchen Station Management, Deterministic Routing, Dispatch & KDS Service.

Key invariants:
- Station routing is strictly server-authoritative:
    active item-level assignment > active category-level assignment > branch default fallback
    > explicit 422 `no_station_configured` (never silently loses dispatched items).
- Dispatch is explicit, transactional, row-locked, idempotent (`idempotency_key`),
  refuses unconfirmed orders (`409 order_not_confirmed`), and refuses cancelled/duplicate
  quantities.
- KitchenTicket & KitchenTicketItem snapshot station/item/variant/modifier/allergen details
  so future routing/menu changes never rewrite kitchen history.
- Quantity conservation on `kitchen_ticket_items`:
    queued + preparing + ready + completed == dispatched.
- Real-time Redis Pub/Sub events are best-effort notifications; PostgreSQL is sole truth.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.realtime import (
    RealtimePublisher,
    guest_session_channel,
    staff_branch_channel,
    station_channel,
)
from app.core.tenant import TenantContext, apply_tenant_context
from app.models.kitchen import (
    KitchenStation,
    KitchenStationAssignment,
    KitchenTicket,
    KitchenTicketEvent,
    KitchenTicketItem,
)
from app.models.menu import MenuCategory, MenuItem
from app.models.order import Order, OrderEvent, OrderItem
from app.models.qr import DiningTable
from app.schemas.kitchen import (
    DispatchLineInput,
    KdsItemActionRequest,
    KitchenAssignmentCreateRequest,
    KitchenAssignmentResponse,
    KitchenStationCreateRequest,
    KitchenStationResponse,
    KitchenStationUpdateRequest,
    KitchenTicketItemResponse,
    KitchenTicketResponse,
    OrderDispatchRequest,
)
from app.services.audit import AuditService


def _db_utc_now(db: Session) -> datetime:
    now = db.execute(text("SELECT now()")).scalar_one()
    return now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)


def _compute_ticket_item_status(ti: KitchenTicketItem, *, recalled: bool = False) -> str:
    if recalled:
        return "recalled"
    if ti.quantity_completed >= ti.quantity_dispatched:
        return "completed"
    if ti.quantity_ready + ti.quantity_completed >= ti.quantity_dispatched:
        return "ready"
    if ti.quantity_ready > 0 or ti.quantity_completed > 0:
        return "partially_ready"
    if ti.quantity_preparing > 0:
        return "preparing"
    return "queued"


def _compute_ticket_status(items: list[KitchenTicketItem]) -> str:
    if not items:
        return "completed"
    statuses = [it.status for it in items]
    if all(s == "completed" for s in statuses):
        return "completed"
    if any(s == "recalled" for s in statuses):
        return "recalled"
    if all(s in {"ready", "completed"} for s in statuses):
        return "ready"
    if any(s in {"ready", "partially_ready", "completed"} for s in statuses):
        return "partially_ready"
    if any(s == "preparing" for s in statuses):
        return "preparing"
    return "queued"


def _sync_order_status_from_items(order: Order, items: list[OrderItem]) -> None:
    if not items:
        return
    # Compute effective non-cancelled quantities preserving historical `quantity_dispatched`.
    eff_items = [
        (
            it,
            max(
                0,
                it.quantity_ordered
                - it.quantity_cancelled
                - it.quantity_post_dispatch_cancelled,
            ),
        )
        for it in items
    ]
    if all(it.status == "pending_confirmation" for it in items):
        order.status = "awaiting_confirmation"
        return
    if all(eff == 0 for _, eff in eff_items):
        order.status = "cancelled"
        return
    active = [(it, eff) for it, eff in eff_items if eff > 0]
    if all(it.status == "completed" for it, _ in active):
        order.status = "completed"
    elif all(it.status in {"ready", "completed"} for it, _ in active):
        order.status = "ready"
    elif any(it.status in {"ready", "partially_ready"} for it, _ in active):
        order.status = "partially_ready"
    elif any(it.status == "preparing" for it, _ in active):
        order.status = "preparing"
    elif all(
        (it.quantity_dispatched - it.quantity_post_dispatch_cancelled) >= eff for it, eff in active
    ):
        order.status = "dispatched"
    elif any(it.quantity_dispatched > 0 for it, _ in active):
        order.status = "partially_dispatched"
    elif any(it.quantity_cancelled > 0 or it.quantity_post_dispatch_cancelled > 0 for it in items):
        order.status = "partially_cancelled"
    else:
        order.status = "confirmed"


class KitchenService:
    """Manages branch stations, deterministic routing, explicit dispatch & KDS transitions."""

    def __init__(self, *, session: Session, publisher: RealtimePublisher | None = None) -> None:
        self._db = session
        self._audit = AuditService(session)
        self._pub = publisher

    # --- Helpers ---

    def _emit(
        self,
        *,
        org_id: uuid.UUID,
        branch_id: uuid.UUID,
        event_type: str,
        payload: dict[str, Any],
        station_ids: set[uuid.UUID] | None = None,
        guest_session_id: uuid.UUID | None = None,
    ) -> None:
        if self._pub is None:
            return
        self._pub.publish(
            staff_branch_channel(org_id, branch_id),
            event_type=event_type,
            payload=payload,
        )
        for sid in station_ids or set():
            self._pub.publish(
                station_channel(org_id, branch_id, sid),
                event_type=event_type,
                payload=payload,
            )
        if guest_session_id is not None:
            self._pub.publish(
                guest_session_channel(guest_session_id),
                event_type=event_type,
                payload={"event": event_type, "status": payload.get("status")},
            )

    def _hydrate_tickets(
        self, *, organization_id: uuid.UUID, branch_id: uuid.UUID, tickets: list[KitchenTicket]
    ) -> list[KitchenTicketResponse]:
        if not tickets:
            return []
        tids = [t.id for t in tickets]
        t_items = (
            self._db.execute(
                select(KitchenTicketItem)
                .where(
                    KitchenTicketItem.organization_id == organization_id,
                    KitchenTicketItem.branch_id == branch_id,
                    KitchenTicketItem.ticket_id.in_(tids),
                )
                .order_by(KitchenTicketItem.created_at.asc())
            )
            .scalars()
            .all()
        )
        by_ticket: dict[uuid.UUID, list[KitchenTicketItemResponse]] = {}
        for ti in t_items:
            by_ticket.setdefault(ti.ticket_id, []).append(
                KitchenTicketItemResponse.model_validate(ti)
            )
        out: list[KitchenTicketResponse] = []
        for t in tickets:
            resp = KitchenTicketResponse.model_validate(t)
            resp.items = by_ticket.get(t.id, [])
            out.append(resp)
        return out

    def _resolve_station_for_order_item(
        self,
        *,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        order_item: OrderItem,
    ) -> KitchenStation:
        """Deterministic routing: item > category > branch default fallback > explicit 422."""
        if order_item.menu_item_id is not None:
            item_assign = self._db.execute(
                select(KitchenStation)
                .join(
                    KitchenStationAssignment,
                    KitchenStationAssignment.station_id == KitchenStation.id,
                )
                .where(
                    KitchenStationAssignment.organization_id == organization_id,
                    KitchenStationAssignment.branch_id == branch_id,
                    KitchenStationAssignment.menu_item_id == order_item.menu_item_id,
                    KitchenStation.is_active.is_(True),
                )
            ).scalar_one_or_none()
            if item_assign is not None:
                return item_assign

            cat_id = self._db.execute(
                select(MenuItem.category_id).where(MenuItem.id == order_item.menu_item_id)
            ).scalar_one_or_none()
            if cat_id is not None:
                cat_assign = self._db.execute(
                    select(KitchenStation)
                    .join(
                        KitchenStationAssignment,
                        KitchenStationAssignment.station_id == KitchenStation.id,
                    )
                    .where(
                        KitchenStationAssignment.organization_id == organization_id,
                        KitchenStationAssignment.branch_id == branch_id,
                        KitchenStationAssignment.menu_category_id == cat_id,
                        KitchenStation.is_active.is_(True),
                    )
                ).scalar_one_or_none()
                if cat_assign is not None:
                    return cat_assign

        fallback = self._db.execute(
            select(KitchenStation).where(
                KitchenStation.organization_id == organization_id,
                KitchenStation.branch_id == branch_id,
                KitchenStation.is_default_fallback.is_(True),
                KitchenStation.is_active.is_(True),
            )
        ).scalar_one_or_none()
        if fallback is not None:
            return fallback

        raise AppError(
            code="no_station_configured",
            message=(
                f"No active kitchen station is assigned for '{order_item.item_name_snapshot}' "
                "and no default fallback station is configured for this branch."
            ),
            status_code=422,
        )

    # --- Stations CRUD ---

    def list_stations(
        self, *, context: TenantContext, organization_id: uuid.UUID, branch_id: uuid.UUID
    ) -> list[KitchenStationResponse]:
        apply_tenant_context(self._db, context)
        rows = (
            self._db.execute(
                select(KitchenStation)
                .where(
                    KitchenStation.organization_id == organization_id,
                    KitchenStation.branch_id == branch_id,
                )
                .order_by(KitchenStation.display_order.asc(), KitchenStation.name.asc())
            )
            .scalars()
            .all()
        )
        return [KitchenStationResponse.model_validate(r) for r in rows]

    def create_station(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        payload: KitchenStationCreateRequest,
    ) -> KitchenStationResponse:
        apply_tenant_context(self._db, context)
        if payload.is_default_fallback:
            existing_fb = self._db.execute(
                select(KitchenStation).where(
                    KitchenStation.branch_id == branch_id,
                    KitchenStation.is_default_fallback.is_(True),
                    KitchenStation.is_active.is_(True),
                )
            ).scalar_one_or_none()
            if existing_fb is not None:
                existing_fb.is_default_fallback = False
                self._db.flush()

        st = KitchenStation(
            organization_id=organization_id,
            branch_id=branch_id,
            code=payload.code.strip(),
            name=payload.name,
            station_type=payload.station_type,
            is_default_fallback=payload.is_default_fallback,
            is_active=True,
            display_order=payload.display_order,
        )
        self._db.add(st)
        try:
            self._db.flush()
        except IntegrityError as exc:
            self._db.rollback()
            raise ConflictError("A kitchen station with this code already exists.") from exc

        self._audit.record(
            context=context,
            action="kitchen.station_created",
            entity_type="kitchen_station",
            entity_id=st.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"code": st.code, "name": st.name, "fallback": st.is_default_fallback},
        )
        self._db.flush()
        self._db.refresh(st)
        result = KitchenStationResponse.model_validate(st)
        self._db.commit()
        return result

    def update_station(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        station_id: uuid.UUID,
        payload: KitchenStationUpdateRequest,
    ) -> KitchenStationResponse:
        apply_tenant_context(self._db, context)
        st = self._db.execute(
            select(KitchenStation)
            .where(
                KitchenStation.id == station_id,
                KitchenStation.organization_id == organization_id,
                KitchenStation.branch_id == branch_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if st is None:
            raise NotFoundError("Kitchen station was not found.")

        fields = payload.model_fields_set
        if "is_default_fallback" in fields and payload.is_default_fallback:
            other_fb = self._db.execute(
                select(KitchenStation).where(
                    KitchenStation.branch_id == branch_id,
                    KitchenStation.is_default_fallback.is_(True),
                    KitchenStation.is_active.is_(True),
                    KitchenStation.id != station_id,
                )
            ).scalar_one_or_none()
            if other_fb is not None:
                other_fb.is_default_fallback = False
                self._db.flush()

        for field in ("name", "station_type", "is_default_fallback", "is_active", "display_order"):
            if field in fields and getattr(payload, field) is not None:
                setattr(st, field, getattr(payload, field))
        if not st.is_active:
            st.is_default_fallback = False

        self._db.flush()
        self._audit.record(
            context=context,
            action="kitchen.station_updated",
            entity_type="kitchen_station",
            entity_id=st.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"changed_fields": sorted(fields), "is_active": st.is_active},
        )
        self._db.flush()
        self._db.refresh(st)
        result = KitchenStationResponse.model_validate(st)
        self._db.commit()
        return result

    def deactivate_station(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        station_id: uuid.UUID,
    ) -> KitchenStationResponse:
        return self.update_station(
            context=context,
            organization_id=organization_id,
            branch_id=branch_id,
            station_id=station_id,
            payload=KitchenStationUpdateRequest(is_active=False, is_default_fallback=False),
        )

    # --- Routing Assignments ---

    def list_assignments(
        self, *, context: TenantContext, organization_id: uuid.UUID, branch_id: uuid.UUID
    ) -> list[KitchenAssignmentResponse]:
        apply_tenant_context(self._db, context)
        rows = (
            self._db.execute(
                select(KitchenStationAssignment).where(
                    KitchenStationAssignment.organization_id == organization_id,
                    KitchenStationAssignment.branch_id == branch_id,
                )
            )
            .scalars()
            .all()
        )
        return [KitchenAssignmentResponse.model_validate(r) for r in rows]

    def create_assignment(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        payload: KitchenAssignmentCreateRequest,
    ) -> KitchenAssignmentResponse:
        apply_tenant_context(self._db, context)
        st = self._db.execute(
            select(KitchenStation).where(
                KitchenStation.id == payload.station_id,
                KitchenStation.organization_id == organization_id,
                KitchenStation.branch_id == branch_id,
            )
        ).scalar_one_or_none()
        if st is None:
            raise NotFoundError("Kitchen station was not found in this branch.")

        if payload.menu_category_id is not None:
            cat = self._db.execute(
                select(MenuCategory).where(
                    MenuCategory.id == payload.menu_category_id,
                    MenuCategory.organization_id == organization_id,
                )
            ).scalar_one_or_none()
            if cat is None:
                raise NotFoundError("Menu category was not found in this organization.")
            existing = self._db.execute(
                select(KitchenStationAssignment).where(
                    KitchenStationAssignment.branch_id == branch_id,
                    KitchenStationAssignment.menu_category_id == payload.menu_category_id,
                )
            ).scalar_one_or_none()
        else:
            item = self._db.execute(
                select(MenuItem).where(
                    MenuItem.id == payload.menu_item_id,
                    MenuItem.organization_id == organization_id,
                )
            ).scalar_one_or_none()
            if item is None:
                raise NotFoundError("Menu item was not found in this organization.")
            existing = self._db.execute(
                select(KitchenStationAssignment).where(
                    KitchenStationAssignment.branch_id == branch_id,
                    KitchenStationAssignment.menu_item_id == payload.menu_item_id,
                )
            ).scalar_one_or_none()

        if existing is not None:
            existing.station_id = payload.station_id
            assign = existing
        else:
            assign = KitchenStationAssignment(
                organization_id=organization_id,
                branch_id=branch_id,
                station_id=payload.station_id,
                menu_category_id=payload.menu_category_id,
                menu_item_id=payload.menu_item_id,
            )
            self._db.add(assign)

        self._db.flush()
        self._audit.record(
            context=context,
            action="kitchen.routing_assigned",
            entity_type="kitchen_station_assignment",
            entity_id=assign.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"station_id": str(payload.station_id)},
        )
        self._db.flush()
        self._db.refresh(assign)
        result = KitchenAssignmentResponse.model_validate(assign)
        self._db.commit()
        return result

    def delete_assignment(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        assignment_id: uuid.UUID,
    ) -> None:
        apply_tenant_context(self._db, context)
        row = self._db.execute(
            select(KitchenStationAssignment).where(
                KitchenStationAssignment.id == assignment_id,
                KitchenStationAssignment.organization_id == organization_id,
                KitchenStationAssignment.branch_id == branch_id,
            )
        ).scalar_one_or_none()
        if row is None:
            raise NotFoundError("Routing assignment was not found.")
        self._db.delete(row)
        self._audit.record(
            context=context,
            action="kitchen.routing_removed",
            entity_type="kitchen_station_assignment",
            entity_id=assignment_id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={},
        )
        self._db.commit()

    # --- Explicit Order Dispatch -> Kitchen Tickets ---

    def dispatch_order(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        order_id: uuid.UUID,
        payload: OrderDispatchRequest,
    ) -> list[KitchenTicketResponse]:
        """Atomically route confirmed order items to stations & create immutable KDS tickets."""
        apply_tenant_context(self._db, context)
        order = self._db.execute(
            select(Order)
            .where(
                Order.id == order_id,
                Order.organization_id == organization_id,
                Order.branch_id == branch_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if order is None:
            raise NotFoundError("Order was not found.")

        # Idempotent retry check: return already-created tickets for this dispatch key.
        existing_tickets = list(
            self._db.execute(
                select(KitchenTicket).where(
                    KitchenTicket.order_id == order.id,
                    KitchenTicket.idempotency_key == payload.idempotency_key,
                )
            )
            .scalars()
            .all()
        )
        if existing_tickets:
            return self._hydrate_tickets(
                organization_id=organization_id,
                branch_id=branch_id,
                tickets=existing_tickets,
            )

        if order.status == "awaiting_confirmation":
            raise AppError(
                code="order_not_confirmed",
                message="Orders cannot be dispatched before explicit customer confirmation.",
                status_code=409,
            )
        if order.status == "cancelled":
            raise AppError(
                code="order_cancelled",
                message="Cancelled orders cannot be dispatched.",
                status_code=409,
            )

        all_items = list(
            self._db.execute(
                select(OrderItem).where(OrderItem.order_id == order.id).with_for_update()
            )
            .scalars()
            .all()
        )
        items_by_id = {it.id: it for it in all_items}

        # Determine requested dispatch lines (all remaining eligible if `lines` omitted).
        requested: list[DispatchLineInput]
        if payload.lines is None:
            requested = [
                DispatchLineInput(
                    order_item_id=it.id,
                    quantity=it.quantity_ordered - it.quantity_cancelled - it.quantity_dispatched,
                )
                for it in all_items
                if (it.quantity_ordered - it.quantity_cancelled - it.quantity_dispatched) > 0
            ]
            if not requested:
                raise AppError(
                    code="nothing_to_dispatch",
                    message="No eligible undispatched quantities remain on this order.",
                    status_code=409,
                )
        else:
            if not payload.lines:
                raise AppError(
                    code="nothing_to_dispatch",
                    message="Provide at least one item line to dispatch.",
                    status_code=422,
                )
            requested = payload.lines

        # Group validated lines by server-authoritative routed station.
        grouped: dict[uuid.UUID, tuple[KitchenStation, list[tuple[OrderItem, int]]]] = {}
        for ln in requested:
            it = items_by_id.get(ln.order_item_id)
            if it is None:
                raise NotFoundError("One or more order items were not found on this order.")
            dispatchable = it.quantity_ordered - it.quantity_cancelled - it.quantity_dispatched
            if ln.quantity > dispatchable:
                raise AppError(
                    code="quantity_not_dispatchable",
                    message=(
                        f"Only {dispatchable} unit(s) of '{it.item_name_snapshot}' "
                        "can be dispatched."
                    ),
                    status_code=409,
                )
            station = self._resolve_station_for_order_item(
                organization_id=organization_id,
                branch_id=branch_id,
                order_item=it,
            )
            entry = grouped.setdefault(station.id, (station, []))
            entry[1].append((it, ln.quantity))

        table_label: str | None = None
        if order.table_id is not None:
            table_label = self._db.execute(
                select(DiningTable.label).where(DiningTable.id == order.table_id)
            ).scalar_one_or_none()

        now = _db_utc_now(self._db)
        created_tickets: list[KitchenTicket] = []
        station_ids_notified: set[uuid.UUID] = set()

        for st_id, (station, line_pairs) in grouped.items():
            tkt = KitchenTicket(
                organization_id=organization_id,
                branch_id=branch_id,
                order_id=order.id,
                station_id=st_id,
                ticket_number=f"{order.order_number}-{station.code.upper()}",
                idempotency_key=payload.idempotency_key,
                order_number_snapshot=order.order_number,
                table_label_snapshot=table_label,
                station_code_snapshot=station.code,
                station_name_snapshot=station.name,
                customer_note_snapshot=order.customer_note,
                status="queued",
                dispatched_at=now,
                dispatched_by_user_id=context.user_id,
            )
            self._db.add(tkt)
            self._db.flush()

            for order_item, qty in line_pairs:
                prev_item_status = order_item.status
                order_item.quantity_dispatched += qty
                remaining_after = (
                    order_item.quantity_ordered
                    - order_item.quantity_cancelled
                    - order_item.quantity_dispatched
                )
                order_item.status = "dispatched" if remaining_after == 0 else "partially_dispatched"

                tkt_item = KitchenTicketItem(
                    organization_id=organization_id,
                    branch_id=branch_id,
                    ticket_id=tkt.id,
                    order_item_id=order_item.id,
                    item_name_snapshot=order_item.item_name_snapshot,
                    variant_name_snapshot=order_item.variant_name_snapshot,
                    modifier_snapshots=order_item.modifier_snapshots,
                    dietary_labels_snapshot=order_item.dietary_labels_snapshot,
                    allergen_status_snapshot=order_item.allergen_status_snapshot,
                    allergen_codes_snapshot=order_item.allergen_codes_snapshot,
                    item_note_snapshot=order_item.item_note,
                    quantity_dispatched=qty,
                    quantity_queued=qty,
                    quantity_preparing=0,
                    quantity_ready=0,
                    quantity_completed=0,
                    post_dispatch_cancelled_qty=0,
                    status="queued",
                )
                self._db.add(tkt_item)
                self._db.flush()

                self._db.add(
                    KitchenTicketEvent(
                        organization_id=organization_id,
                        branch_id=branch_id,
                        ticket_id=tkt.id,
                        ticket_item_id=tkt_item.id,
                        event_type="kitchen_item.queued",
                        previous_state=None,
                        new_state="queued",
                        actor_user_id=context.user_id,
                        reason=payload.reason,
                        event_metadata={"quantity_dispatched": qty},
                    )
                )
                self._db.add(
                    OrderEvent(
                        organization_id=organization_id,
                        branch_id=branch_id,
                        order_id=order.id,
                        order_item_id=order_item.id,
                        event_type="order_item.dispatched",
                        previous_state=prev_item_status,
                        new_state=order_item.status,
                        actor_type="user",
                        actor_id=str(context.user_id) if context.user_id else context.actor_id,
                        reason=payload.reason,
                        event_metadata={
                            "quantity_dispatched": qty,
                            "station_code": station.code,
                            "ticket_id": str(tkt.id),
                        },
                        idempotency_key=payload.idempotency_key,
                    )
                )

            created_tickets.append(tkt)
            station_ids_notified.add(st_id)

        _sync_order_status_from_items(order, all_items)
        order.version += 1
        self._audit.record(
            context=context,
            action="order.dispatched",
            entity_type="order",
            entity_id=order.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={
                "ticket_count": len(created_tickets),
                "station_ids": [str(s) for s in station_ids_notified],
                "order_status": order.status,
            },
        )
        self._db.flush()
        result = self._hydrate_tickets(
            organization_id=organization_id, branch_id=branch_id, tickets=created_tickets
        )
        guest_sid = order.guest_session_id
        order_status = order.status
        order_num = order.order_number
        self._db.commit()

        self._emit(
            org_id=organization_id,
            branch_id=branch_id,
            event_type="order.dispatched",
            payload={"order_number": order_num, "status": order_status},
            station_ids=station_ids_notified,
            guest_session_id=guest_sid,
        )
        return result

    # --- KDS Ticket Listing & Quantity-Level Transitions ---

    def list_kds_tickets(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        station_id: uuid.UUID | None = None,
        status_filter: str | None = None,
    ) -> list[KitchenTicketResponse]:
        apply_tenant_context(self._db, context)
        stmt = select(KitchenTicket).where(
            KitchenTicket.organization_id == organization_id,
            KitchenTicket.branch_id == branch_id,
        )
        if station_id is not None:
            stmt = stmt.where(KitchenTicket.station_id == station_id)
        if status_filter:
            stmt = stmt.where(KitchenTicket.status == status_filter)
        stmt = stmt.order_by(KitchenTicket.dispatched_at.asc())
        tickets = list(self._db.execute(stmt).scalars().all())
        return self._hydrate_tickets(
            organization_id=organization_id, branch_id=branch_id, tickets=tickets
        )

    def perform_kds_action(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        ticket_id: uuid.UUID,
        ticket_item_id: uuid.UUID,
        payload: KdsItemActionRequest,
    ) -> KitchenTicketResponse:
        apply_tenant_context(self._db, context)
        tkt = self._db.execute(
            select(KitchenTicket)
            .where(
                KitchenTicket.id == ticket_id,
                KitchenTicket.organization_id == organization_id,
                KitchenTicket.branch_id == branch_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if tkt is None:
            raise NotFoundError("Kitchen ticket was not found.")

        ti = self._db.execute(
            select(KitchenTicketItem)
            .where(
                KitchenTicketItem.id == ticket_item_id,
                KitchenTicketItem.ticket_id == tkt.id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if ti is None:
            raise NotFoundError("Kitchen ticket item was not found.")

        now = _db_utc_now(self._db)
        prev_ti_status = ti.status
        action = payload.action
        recalled_flag = False

        if action == "start":
            avail = ti.quantity_queued
            qty = payload.quantity if payload.quantity is not None else avail
            if qty < 1 or qty > avail:
                raise AppError(
                    code="invalid_kds_quantity",
                    message=f"Only {avail} queued unit(s) can be started.",
                    status_code=409,
                )
            ti.quantity_queued -= qty
            ti.quantity_preparing += qty
            if ti.started_at is None:
                ti.started_at = now
        elif action == "ready":
            avail = ti.quantity_preparing + ti.quantity_queued
            qty = payload.quantity if payload.quantity is not None else avail
            if qty < 1 or qty > avail:
                raise AppError(
                    code="invalid_kds_quantity",
                    message=f"Only {avail} unit(s) can be marked ready.",
                    status_code=409,
                )
            from_prep = min(qty, ti.quantity_preparing)
            from_queue = qty - from_prep
            ti.quantity_preparing -= from_prep
            ti.quantity_queued -= from_queue
            ti.quantity_ready += qty
            ti.ready_at = now
            if ti.started_at is None:
                ti.started_at = now
        elif action == "recall":
            if not payload.reason or len(payload.reason.strip()) < 3:
                raise AppError(
                    code="reason_required",
                    message="Provide a reason when recalling a ready item.",
                    status_code=422,
                )
            avail = ti.quantity_ready
            qty = payload.quantity if payload.quantity is not None else avail
            if qty < 1 or qty > avail:
                raise AppError(
                    code="invalid_kds_quantity",
                    message=f"Only {avail} ready unit(s) can be recalled.",
                    status_code=409,
                )
            ti.quantity_ready -= qty
            ti.quantity_preparing += qty
            recalled_flag = True
        elif action == "complete":
            avail = ti.quantity_ready
            qty = payload.quantity if payload.quantity is not None else avail
            if qty < 1 or qty > avail:
                raise AppError(
                    code="invalid_kds_quantity",
                    message=f"Only {avail} ready unit(s) can be completed/handed over.",
                    status_code=409,
                )
            ti.quantity_ready -= qty
            ti.quantity_completed += qty
            if ti.quantity_completed >= ti.quantity_dispatched:
                ti.completed_at = now
        elif action == "delay":
            ti.delay_reported = True
            ti.delay_note = (payload.note or payload.reason or "Delayed").strip()[:300]
        elif action == "note":
            ti.operational_note = (payload.note or "").strip()[:300] or None

        if action in {"start", "ready", "recall", "complete"}:
            ti.status = _compute_ticket_item_status(ti, recalled=recalled_flag)

        self._db.add(
            KitchenTicketEvent(
                organization_id=organization_id,
                branch_id=branch_id,
                ticket_id=tkt.id,
                ticket_item_id=ti.id,
                event_type=f"kitchen_item.{action}",
                previous_state=prev_ti_status,
                new_state=ti.status,
                actor_user_id=context.user_id,
                reason=payload.reason or payload.note,
                event_metadata={"quantity": payload.quantity},
            )
        )

        # Recompute parent ticket status.
        all_t_items = list(
            self._db.execute(
                select(KitchenTicketItem)
                .where(KitchenTicketItem.ticket_id == tkt.id)
                .with_for_update()
            )
            .scalars()
            .all()
        )
        tkt.status = _compute_ticket_status(all_t_items)

        # Sync aggregate preparation counts back to order_item & order status!
        order_item = self._db.execute(
            select(OrderItem).where(OrderItem.id == ti.order_item_id).with_for_update()
        ).scalar_one()
        all_for_oi = list(
            self._db.execute(
                select(KitchenTicketItem).where(KitchenTicketItem.order_item_id == order_item.id)
            )
            .scalars()
            .all()
        )
        tot_ready = sum(x.quantity_ready for x in all_for_oi)
        tot_comp = sum(x.quantity_completed for x in all_for_oi)
        tot_prep = sum(x.quantity_preparing for x in all_for_oi)
        order_item.quantity_prepared = tot_ready + tot_comp

        eff_oi = max(
            0,
            order_item.quantity_ordered
            - order_item.quantity_cancelled
            - order_item.quantity_post_dispatch_cancelled,
        )
        if eff_oi == 0:
            order_item.status = "cancelled"
        elif tot_comp >= eff_oi:
            order_item.status = "completed"
        elif tot_ready + tot_comp >= eff_oi:
            order_item.status = "ready"
        elif tot_ready + tot_comp > 0:
            order_item.status = "partially_ready"
        elif tot_prep > 0:
            order_item.status = "preparing"
        else:
            order_item.status = (
                "dispatched"
                if order_item.quantity_dispatched >= eff_oi
                else "partially_dispatched"
            )

        order = self._db.execute(
            select(Order).where(Order.id == tkt.order_id).with_for_update()
        ).scalar_one()
        all_o_items = list(
            self._db.execute(
                select(OrderItem).where(OrderItem.order_id == order.id).with_for_update()
            )
            .scalars()
            .all()
        )
        _sync_order_status_from_items(order, all_o_items)
        order.version += 1

        self._db.add(
            OrderEvent(
                organization_id=organization_id,
                branch_id=branch_id,
                order_id=order.id,
                order_item_id=order_item.id,
                event_type=f"kds.{action}",
                previous_state=prev_ti_status,
                new_state=order_item.status,
                actor_type="user",
                actor_id=str(context.user_id) if context.user_id else context.actor_id,
                reason=payload.reason or payload.note,
                event_metadata={"ticket_id": str(tkt.id), "quantity": payload.quantity},
            )
        )
        self._audit.record(
            context=context,
            action=f"kds.{action}",
            entity_type="kitchen_ticket_item",
            entity_id=ti.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"order_id": str(order.id), "new_status": ti.status},
        )
        self._db.flush()
        result = self._hydrate_tickets(
            organization_id=organization_id, branch_id=branch_id, tickets=[tkt]
        )[0]
        guest_sid = order.guest_session_id
        order_status = order.status
        order_num = order.order_number
        station_id = tkt.station_id
        self._db.commit()

        self._emit(
            org_id=organization_id,
            branch_id=branch_id,
            event_type=f"kds.{action}",
            payload={
                "order_number": order_num,
                "status": order_status,
                "ticket_status": result.status,
            },
            station_ids={station_id},
            guest_session_id=guest_sid,
        )
        return result
