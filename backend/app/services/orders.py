"""Transactional WHITE cart validation, ordering engine, and lifecycle state machine.

Key invariants:
- Server-side authoritative pricing using Python Decimal & PostgreSQL NUMERIC(12, 2).
- Published `menu_versions.snapshot` + live `menu_item_branch_overrides` determine item,
  variant, modifier, and availability rules; client totals/prices are never accepted.
- Taxes/service charges are NOT hardcoded; unconfigured venues emit `tax_amount = 0.00`
  with `tax_configured = False` and explicit disclosure text.
- Explicit customer confirmation separates `awaiting_confirmation` from `confirmed`.
  Confirmation NEVER dispatches to the kitchen automatically.
- Direct customer cancellation is enforced against server DB UTC `cancellation_deadline_at`
  (`confirmed_at + 120 seconds`) and rejects dispatched quantities.
- Historical orders keep immutable snapshots and append-only `order_events`.
"""

from __future__ import annotations

import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.catalog_ref import catalog_ref
from app.core.exceptions import AppError, NotFoundError
from app.core.realtime import RealtimePublisher, guest_session_channel, staff_branch_channel
from app.core.security import hash_token
from app.core.tenant import TenantContext, apply_tenant_context
from app.models.kitchen import KitchenTicketItem
from app.models.menu import Menu, MenuBranchAssignment, MenuItemBranchOverride, MenuVersion
from app.models.order import Order, OrderCancellation, OrderEvent, OrderItem, OrderSequence
from app.models.qr import DiningTable, QrIdentity
from app.schemas.order import (
    CartLineInput,
    CartValidateRequest,
    CartValidateResponse,
    OrderItemCancellationRequestCreate,
    OrderItemCancelRequest,
    OrderSubmitRequest,
    PublicCancellationRecord,
    PublicOrderItemResponse,
    PublicOrderResponse,
    StaffCancellationReviewRequest,
    StaffDispatchItemRequest,
    StaffOrderItemResponse,
    StaffOrderResponse,
    ValidatedCartLine,
    ValidatedModifierSnapshot,
)
from app.services.audit import AuditService

DIRECT_CANCEL_WINDOW_SECONDS = 120
TAX_DISCLOSURE = (
    "Taxes and service charges are not configured for this venue. "
    "Final billing integration will apply applicable statutory charges."
)


def _money(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'))}"


def _db_utc_now(db: Session) -> datetime:
    """Return PostgreSQL transaction UTC timestamp so client clocks are never trusted."""
    now = db.execute(text("SELECT now()")).scalar_one()
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def _compute_item_status(qty_ordered: int, qty_cancelled: int, qty_dispatched: int) -> str:
    if qty_cancelled >= qty_ordered:
        return "cancelled"
    if qty_dispatched >= qty_ordered:
        return "dispatched"
    if qty_cancelled > 0 and qty_dispatched == 0:
        return "partially_cancelled"
    if qty_dispatched > 0:
        return "partially_dispatched"
    return "confirmed"


def _compute_order_status(items: list[OrderItem]) -> str:
    if not items:
        return "cancelled"
    statuses = [it.status for it in items]
    if all(s == "pending_confirmation" for s in statuses):
        return "awaiting_confirmation"
    if all(s == "cancelled" for s in statuses):
        return "cancelled"
    active = [it for it in items if it.status != "cancelled"]
    if all(
        it.quantity_dispatched >= (it.quantity_ordered - it.quantity_cancelled) for it in active
    ):
        return "dispatched"
    if any(it.quantity_dispatched > 0 for it in active):
        return "partially_dispatched"
    if any(it.quantity_cancelled > 0 for it in items):
        return "partially_cancelled"
    return "confirmed"


@dataclass(frozen=True)
class _ResolvedGuestContext:
    session_id: uuid.UUID
    organization_id: uuid.UUID
    branch_id: uuid.UUID
    table_id: uuid.UUID | None
    qr_identity_id: uuid.UUID
    tenant_ctx: TenantContext


@dataclass(frozen=True)
class _ResolvedLine:
    menu_item_id: uuid.UUID | None
    item_ref: str
    item_name: str
    variant_ref: str | None
    variant_name: str | None
    modifiers: list[dict[str, str]]
    dietary_labels: list[str]
    allergen_status: str
    allergen_codes: list[str]
    branch_override_applied: bool
    unit_price: Decimal
    quantity: int
    line_subtotal: Decimal
    note: str | None


class OrderService:
    """Authoritative ordering, confirmation, cancellation, and staff transition service."""

    def __init__(self, session: Session, publisher: RealtimePublisher | None = None) -> None:
        self._db = session
        self._audit = AuditService(session)
        self._pub = publisher

    def _emit_order_event(
        self,
        *,
        org_id: uuid.UUID,
        branch_id: uuid.UUID,
        guest_session_id: uuid.UUID | None,
        event_type: str,
        order_number: str,
        status: str,
    ) -> None:
        if self._pub is None:
            return
        self._pub.publish(
            staff_branch_channel(org_id, branch_id),
            event_type=event_type,
            payload={"order_number": order_number, "status": status},
        )
        if guest_session_id is not None:
            self._pub.publish(
                guest_session_channel(guest_session_id),
                event_type=event_type,
                payload={"event": event_type, "status": status},
            )

    # --- Guest session verification ---

    def _resolve_guest_session(
        self, *, session_cookie_token: str | None
    ) -> _ResolvedGuestContext:
        if not session_cookie_token:
            raise AppError(
                code="guest_session_required",
                message="Please scan a valid venue QR code to order.",
                status_code=401,
            )
        sess = (
            self._db.execute(
                text("SELECT * FROM public.mysa_lookup_guest_session_by_hash(:h)"),
                {"h": hash_token(session_cookie_token)},
            )
            .mappings()
            .first()
        )
        if sess is None:
            raise AppError(
                code="guest_session_invalid",
                message="Your guest session is invalid. Please scan the QR code again.",
                status_code=401,
            )
        now = _db_utc_now(self._db)
        if sess["status"] != "active" or sess["expires_at"] <= now:
            raise AppError(
                code="guest_session_expired",
                message="Your guest session has expired. Please scan the QR code again.",
                status_code=401,
            )

        org_id: uuid.UUID = sess["organization_id"]
        branch_id: uuid.UUID = sess["branch_id"]
        session_id: uuid.UUID = sess["session_id"]
        ctx = TenantContext.for_branch(
            org_id,
            branch_id,
            actor_type="guest",
            actor_id=f"guest_session:{session_id}",
        )
        apply_tenant_context(self._db, ctx)

        qr_row = self._db.execute(
            select(QrIdentity).where(QrIdentity.id == sess["qr_identity_id"])
        ).scalar_one_or_none()
        if qr_row is None or qr_row.status == "revoked":
            raise AppError(
                code="qr_revoked",
                message="This QR code has been revoked. Please contact staff.",
                status_code=410,
            )

        table_id: uuid.UUID | None = sess["table_id"]
        if table_id is not None:
            tbl = self._db.execute(
                select(DiningTable).where(
                    DiningTable.id == table_id,
                    DiningTable.organization_id == org_id,
                    DiningTable.branch_id == branch_id,
                )
            ).scalar_one_or_none()
            if tbl is None or tbl.status != "active":
                raise AppError(
                    code="table_inactive",
                    message="This table is currently inactive.",
                    status_code=410,
                )

        return _ResolvedGuestContext(
            session_id=session_id,
            organization_id=org_id,
            branch_id=branch_id,
            table_id=table_id,
            qr_identity_id=sess["qr_identity_id"],
            tenant_ctx=ctx,
        )

    # --- Published menu lookup & authoritative line pricing ---

    def _active_published_menu(
        self, *, organization_id: uuid.UUID, branch_id: uuid.UUID
    ) -> tuple[Menu, MenuVersion]:
        row = (
            self._db.execute(
                select(Menu, MenuVersion)
                .join(
                    MenuBranchAssignment,
                    (MenuBranchAssignment.menu_id == Menu.id)
                    & (MenuBranchAssignment.organization_id == Menu.organization_id),
                )
                .join(MenuVersion, MenuVersion.id == Menu.current_published_version_id)
                .where(
                    MenuBranchAssignment.organization_id == organization_id,
                    MenuBranchAssignment.branch_id == branch_id,
                    MenuBranchAssignment.is_active.is_(True),
                    Menu.status == "published",
                    Menu.archived_at.is_(None),
                    Menu.current_published_version_id.is_not(None),
                )
                .order_by(
                    MenuBranchAssignment.display_order.asc(),
                    Menu.display_order.asc(),
                    text("CASE WHEN menus.menu_type = 'all_day' THEN 0 ELSE 1 END ASC"),
                    Menu.updated_at.desc(),
                    Menu.id.asc(),
                )
                .limit(1)
            )
            .first()
        )
        if row is None:
            raise AppError(
                code="no_published_menu",
                message="No published menu is currently available for ordering at this venue.",
                status_code=409,
            )
        return row[0], row[1]

    def _validate_and_price_lines(
        self,
        *,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        expected_menu_version_number: int,
        lines: list[CartLineInput],
    ) -> tuple[Menu, MenuVersion, list[_ResolvedLine], Decimal]:
        menu, version = self._active_published_menu(
            organization_id=organization_id, branch_id=branch_id
        )
        if version.version_number != expected_menu_version_number:
            raise AppError(
                code="stale_menu_version",
                message=(
                    f"Menu has updated to v{version.version_number} "
                    f"(cart used v{expected_menu_version_number}). Please refresh the menu."
                ),
                status_code=409,
            )

        overrides = {
            str(o.item_id): o
            for o in self._db.execute(
                select(MenuItemBranchOverride).where(
                    MenuItemBranchOverride.organization_id == organization_id,
                    MenuItemBranchOverride.branch_id == branch_id,
                )
            )
            .scalars()
            .all()
        }

        snap_items_by_ref: dict[str, dict[str, Any]] = {}
        for cat in version.snapshot.get("categories", []):
            for it in cat.get("items", []):
                ref = catalog_ref(version.id, "item", str(it.get("id", "")))
                snap_items_by_ref[ref] = it

        resolved: list[_ResolvedLine] = []
        subtotal = Decimal("0.00")

        for line in lines:
            it = snap_items_by_ref.get(line.item_ref)
            if it is None:
                raise AppError(
                    code="invalid_cart_item",
                    message="One or more cart items are no longer on the published menu.",
                    status_code=422,
                )

            item_id_str = str(it.get("id", ""))
            ovr = overrides.get(item_id_str)
            if ovr is not None and ovr.is_visible_override is False:
                raise AppError(
                    code="item_unavailable",
                    message=f"'{it['name']}' is not currently visible at this branch.",
                    status_code=422,
                )

            avail = ovr.availability_status if ovr else str(it.get("availability_status"))
            if avail == "temporarily_unavailable":
                raise AppError(
                    code="item_unavailable",
                    message=f"'{it['name']}' is currently unavailable.",
                    status_code=422,
                )

            has_variants = bool(it.get("has_variants", False))
            override_applied = False
            variant_name: str | None = None
            variant_ref_out: str | None = None

            if has_variants:
                if not line.variant_ref:
                    raise AppError(
                        code="variant_required",
                        message=f"Please choose a size/variant for '{it['name']}'.",
                        status_code=422,
                    )
                var_match = None
                for v in it.get("variants", []):
                    vref = catalog_ref(version.id, "variant", str(v.get("id", "")))
                    if vref == line.variant_ref:
                        var_match = (vref, v)
                        break
                if var_match is None:
                    raise AppError(
                        code="invalid_variant",
                        message=f"Selected variant is invalid for '{it['name']}'.",
                        status_code=422,
                    )
                variant_ref_out = var_match[0]
                variant_name = str(var_match[1]["name"])
                unit_base = Decimal(str(var_match[1]["price"]))
            else:
                if line.variant_ref is not None:
                    raise AppError(
                        code="invalid_variant",
                        message=f"'{it['name']}' does not use variants.",
                        status_code=422,
                    )
                if ovr is not None and ovr.price_override is not None:
                    unit_base = ovr.price_override
                    override_applied = True
                else:
                    unit_base = Decimal(str(it["base_price"]))

            # Validate modifier options strictly against item's modifier groups.
            requested_opt_refs = line.modifier_option_refs
            if len(set(requested_opt_refs)) != len(requested_opt_refs):
                raise AppError(
                    code="duplicate_modifier",
                    message=f"Duplicate modifier option selected for '{it['name']}'.",
                    status_code=422,
                )

            option_lookup: dict[str, tuple[str, dict[str, Any], dict[str, Any]]] = {}
            for grp in it.get("modifier_groups", []):
                gid = str(grp.get("id", ""))
                for opt in grp.get("options", []):
                    oref = catalog_ref(version.id, "option", str(opt.get("id", "")))
                    option_lookup[oref] = (gid, grp, opt)

            unknown_refs = [r for r in requested_opt_refs if r not in option_lookup]
            if unknown_refs:
                raise AppError(
                    code="invalid_modifier",
                    message=f"Selected modifier option is invalid for '{it['name']}'.",
                    status_code=422,
                )

            chosen_by_group: dict[str, list[dict[str, Any]]] = {}
            modifier_snaps: list[dict[str, str]] = []
            modifier_total = Decimal("0.00")

            for oref in requested_opt_refs:
                gid, grp, opt = option_lookup[oref]
                chosen_by_group.setdefault(gid, []).append(opt)
                adj = Decimal(str(opt.get("price_adjustment", "0.00")))
                modifier_total += adj
                modifier_snaps.append(
                    {
                        "group_name": str(grp["name"]),
                        "option_name": str(opt["name"]),
                        "price_adjustment": _money(adj),
                    }
                )

            for grp in it.get("modifier_groups", []):
                gid = str(grp.get("id", ""))
                count = len(chosen_by_group.get(gid, []))
                min_sel = int(grp.get("min_selections", 0))
                max_sel = int(grp.get("max_selections", 1))
                if grp.get("is_required") and count < max(1, min_sel):
                    raise AppError(
                        code="modifier_required",
                        message=(
                            f"Select at least {max(1, min_sel)} option(s) for "
                            f"'{grp['name']}' on '{it['name']}'."
                        ),
                        status_code=422,
                    )
                if count < min_sel or count > max_sel:
                    raise AppError(
                        code="modifier_selection_invalid",
                        message=(
                            f"'{grp['name']}' on '{it['name']}' allows between "
                            f"{min_sel} and {max_sel} selection(s)."
                        ),
                        status_code=422,
                    )

            unit_price = (unit_base + modifier_total).quantize(Decimal("0.01"))
            if unit_price < Decimal("0.00"):
                raise AppError(
                    code="invalid_price",
                    message=f"Calculated price for '{it['name']}' cannot be negative.",
                    status_code=422,
                )
            line_sub = (unit_price * line.quantity).quantize(Decimal("0.01"))
            subtotal += line_sub

            parsed_item_uuid: uuid.UUID | None = None
            try:
                parsed_item_uuid = uuid.UUID(item_id_str)
            except ValueError:
                parsed_item_uuid = None

            resolved.append(
                _ResolvedLine(
                    menu_item_id=parsed_item_uuid,
                    item_ref=line.item_ref,
                    item_name=str(it["name"]),
                    variant_ref=variant_ref_out,
                    variant_name=variant_name,
                    modifiers=modifier_snaps,
                    dietary_labels=list(it.get("dietary_labels", [])),
                    allergen_status=str(it.get("allergen_status", "unknown")),
                    allergen_codes=list(it.get("allergen_codes", [])),
                    branch_override_applied=override_applied,
                    unit_price=unit_price,
                    quantity=line.quantity,
                    line_subtotal=line_sub,
                    note=line.note,
                )
            )

        return menu, version, resolved, subtotal.quantize(Decimal("0.01"))

    def _next_order_number(self, *, organization_id: uuid.UUID, branch_id: uuid.UUID) -> str:
        seq = self._db.execute(
            select(OrderSequence).where(OrderSequence.branch_id == branch_id).with_for_update()
        ).scalar_one_or_none()
        if seq is None:
            seq = OrderSequence(
                branch_id=branch_id,
                organization_id=organization_id,
                last_value=1,
            )
            self._db.add(seq)
            self._db.flush()
            return f"ORD-{seq.last_value:06d}"
        seq.last_value += 1
        self._db.flush()
        return f"ORD-{seq.last_value:06d}"

    def _record_event(
        self,
        *,
        order: Order,
        event_type: str,
        previous_state: str | None,
        new_state: str | None,
        actor_type: str,
        actor_id: str | None,
        order_item_id: uuid.UUID | None = None,
        reason: str | None = None,
        metadata: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> None:
        self._db.add(
            OrderEvent(
                organization_id=order.organization_id,
                branch_id=order.branch_id,
                order_id=order.id,
                order_item_id=order_item_id,
                event_type=event_type,
                previous_state=previous_state,
                new_state=new_state,
                actor_type=actor_type,
                actor_id=actor_id,
                reason=reason,
                event_metadata=metadata or {},
                idempotency_key=idempotency_key,
            )
        )

    def _recalculate_order_totals(self, order: Order, items: list[OrderItem]) -> None:
        subtotal = Decimal("0.00")
        for it in items:
            active_qty = (
                it.quantity_ordered
                - it.quantity_cancelled
                - it.quantity_post_dispatch_cancelled
            )
            active_qty = max(0, active_qty)
            new_line = (it.unit_price * active_qty).quantize(Decimal("0.01"))
            it.line_subtotal = new_line
            subtotal += new_line
        order.subtotal_amount = subtotal.quantize(Decimal("0.01"))
        order.total_amount = (order.subtotal_amount + order.tax_amount).quantize(Decimal("0.01"))

    def _to_public_order(self, order: Order) -> PublicOrderResponse:
        now = _db_utc_now(self._db)
        items = list(
            self._db.execute(
                select(OrderItem)
                .where(OrderItem.order_id == order.id)
                .order_by(OrderItem.created_at.asc(), OrderItem.item_ref.asc())
            )
            .scalars()
            .all()
        )
        cancellations = list(
            self._db.execute(
                select(OrderCancellation)
                .where(OrderCancellation.order_id == order.id)
                .order_by(OrderCancellation.requested_at.desc())
            )
            .scalars()
            .all()
        )
        cancels_by_item: dict[uuid.UUID, list[PublicCancellationRecord]] = {}
        for c in cancellations:
            cancels_by_item.setdefault(c.order_item_id, []).append(
                PublicCancellationRecord(
                    cancellation_type=c.cancellation_type,
                    status=c.status,
                    quantity_requested=c.quantity_requested,
                    quantity_approved=c.quantity_approved,
                    reason=c.reason,
                    financial_adjustment_amount=_money(c.financial_adjustment_amount),
                    requested_at=c.requested_at,
                    reviewed_at=c.reviewed_at,
                    review_note=c.review_note,
                )
            )

        table_label: str | None = None
        if order.table_id is not None:
            tbl = self._db.execute(
                select(DiningTable.label).where(DiningTable.id == order.table_id)
            ).scalar_one_or_none()
            table_label = tbl

        pub_items: list[PublicOrderItemResponse] = []
        for it in items:
            cancellable = 0
            if (
                it.cancellation_deadline_at is not None
                and now <= it.cancellation_deadline_at
                and it.status != "cancelled"
            ):
                cancellable = max(
                    0, it.quantity_ordered - it.quantity_cancelled - it.quantity_dispatched
                )
            pub_items.append(
                PublicOrderItemResponse(
                    item_ref=it.item_ref,
                    item_name=it.item_name_snapshot,
                    variant_name=it.variant_name_snapshot,
                    modifiers=[
                        ValidatedModifierSnapshot(**m) for m in (it.modifier_snapshots or [])
                    ],
                    dietary_labels=list(it.dietary_labels_snapshot or []),
                    allergen_status=it.allergen_status_snapshot,
                    allergen_codes=list(it.allergen_codes_snapshot or []),
                    unit_price=_money(it.unit_price),
                    quantity_ordered=it.quantity_ordered,
                    quantity_cancelled=it.quantity_cancelled,
                    quantity_dispatched=it.quantity_dispatched,
                    quantity_post_dispatch_cancelled=it.quantity_post_dispatch_cancelled,
                    quantity_prepared=it.quantity_prepared,
                    quantity_cancellable=cancellable,
                    line_subtotal=_money(it.line_subtotal),
                    status=it.status,
                    item_note=it.item_note,
                    cancellation_deadline_at=it.cancellation_deadline_at,
                    cancellations=cancels_by_item.get(it.id, []),
                )
            )

        return PublicOrderResponse(
            order_ref=order.order_ref,
            order_number=order.order_number,
            status=order.status,
            menu_version_number=order.menu_version_number,
            currency_code=order.currency_code,
            subtotal_amount=_money(order.subtotal_amount),
            tax_amount=_money(order.tax_amount),
            tax_configured=order.tax_configured,
            tax_disclosure=TAX_DISCLOSURE,
            total_amount=_money(order.total_amount),
            customer_note=order.customer_note,
            table_label=table_label,
            submitted_at=order.submitted_at,
            confirmed_at=order.confirmed_at,
            cancellation_deadline_at=order.cancellation_deadline_at,
            server_now=now,
            items=pub_items,
        )

    def _to_staff_order(self, order: Order) -> StaffOrderResponse:
        items = list(
            self._db.execute(
                select(OrderItem)
                .where(OrderItem.order_id == order.id)
                .order_by(OrderItem.created_at.asc(), OrderItem.item_ref.asc())
            )
            .scalars()
            .all()
        )
        events = list(
            self._db.execute(
                select(OrderEvent)
                .where(OrderEvent.order_id == order.id)
                .order_by(OrderEvent.created_at.desc())
                .limit(50)
            )
            .scalars()
            .all()
        )
        cancels = list(
            self._db.execute(
                select(OrderCancellation)
                .where(OrderCancellation.order_id == order.id)
                .order_by(OrderCancellation.requested_at.desc())
            )
            .scalars()
            .all()
        )
        table_label: str | None = None
        if order.table_id is not None:
            table_label = self._db.execute(
                select(DiningTable.label).where(DiningTable.id == order.table_id)
            ).scalar_one_or_none()
        pending_count = sum(1 for c in cancels if c.status == "pending_review")

        return StaffOrderResponse(
            id=order.id,
            organization_id=order.organization_id,
            branch_id=order.branch_id,
            table_id=order.table_id,
            table_label=table_label,
            order_number=order.order_number,
            order_ref=order.order_ref,
            status=order.status,
            menu_version_number=order.menu_version_number,
            currency_code=order.currency_code,
            subtotal_amount=_money(order.subtotal_amount),
            tax_amount=_money(order.tax_amount),
            tax_configured=order.tax_configured,
            total_amount=_money(order.total_amount),
            customer_note=order.customer_note,
            submitted_at=order.submitted_at,
            confirmed_at=order.confirmed_at,
            cancellation_deadline_at=order.cancellation_deadline_at,
            version=order.version,
            pending_cancellation_count=pending_count,
            items=[
                StaffOrderItemResponse(
                    id=it.id,
                    item_ref=it.item_ref,
                    item_name_snapshot=it.item_name_snapshot,
                    variant_name_snapshot=it.variant_name_snapshot,
                    modifier_snapshots=[
                        ValidatedModifierSnapshot(**m) for m in (it.modifier_snapshots or [])
                    ],
                    dietary_labels_snapshot=list(it.dietary_labels_snapshot or []),
                    allergen_status_snapshot=it.allergen_status_snapshot,
                    allergen_codes_snapshot=list(it.allergen_codes_snapshot or []),
                    unit_price=_money(it.unit_price),
                    quantity_ordered=it.quantity_ordered,
                    quantity_cancelled=it.quantity_cancelled,
                    quantity_dispatched=it.quantity_dispatched,
                    quantity_post_dispatch_cancelled=it.quantity_post_dispatch_cancelled,
                    quantity_prepared=it.quantity_prepared,
                    line_subtotal=_money(it.line_subtotal),
                    status=it.status,
                    item_note=it.item_note,
                )
                for it in items
            ],
            events=[
                {
                    "id": str(ev.id),
                    "event_type": ev.event_type,
                    "previous_state": ev.previous_state,
                    "new_state": ev.new_state,
                    "actor_type": ev.actor_type,
                    "reason": ev.reason,
                    "created_at": ev.created_at.isoformat(),
                }
                for ev in events
            ],
            cancellations=[
                {
                    "id": str(c.id),
                    "order_item_id": str(c.order_item_id),
                    "cancellation_type": c.cancellation_type,
                    "status": c.status,
                    "quantity_requested": c.quantity_requested,
                    "quantity_approved": c.quantity_approved,
                    "reason": c.reason,
                    "related_dispatch_state": c.related_dispatch_state,
                    "financial_adjustment_amount": _money(c.financial_adjustment_amount),
                    "requested_at": c.requested_at.isoformat(),
                    "reviewed_at": c.reviewed_at.isoformat() if c.reviewed_at else None,
                    "review_note": c.review_note,
                }
                for c in cancels
            ],
        )

    # --- Public Guest Endpoints ---

    def validate_cart(
        self,
        *,
        session_cookie_token: str | None,
        payload: CartValidateRequest,
    ) -> CartValidateResponse:
        gctx = self._resolve_guest_session(session_cookie_token=session_cookie_token)
        menu, version, lines, subtotal = self._validate_and_price_lines(
            organization_id=gctx.organization_id,
            branch_id=gctx.branch_id,
            expected_menu_version_number=payload.expected_menu_version_number,
            lines=payload.lines,
        )
        return CartValidateResponse(
            menu_version_number=version.version_number,
            currency_code=menu.currency_code,
            lines=[
                ValidatedCartLine(
                    item_ref=ln.item_ref,
                    item_name=ln.item_name,
                    variant_ref=ln.variant_ref,
                    variant_name=ln.variant_name,
                    modifiers=[ValidatedModifierSnapshot(**m) for m in ln.modifiers],
                    unit_price=_money(ln.unit_price),
                    quantity=ln.quantity,
                    line_subtotal=_money(ln.line_subtotal),
                    note=ln.note,
                    branch_override_applied=ln.branch_override_applied,
                )
                for ln in lines
            ],
            subtotal_amount=_money(subtotal),
            tax_amount="0.00",
            tax_configured=False,
            tax_disclosure=TAX_DISCLOSURE,
            total_amount=_money(subtotal),
        )

    def submit_order(
        self,
        *,
        session_cookie_token: str | None,
        payload: OrderSubmitRequest,
    ) -> PublicOrderResponse:
        gctx = self._resolve_guest_session(session_cookie_token=session_cookie_token)

        # Idempotent retry check scoped strictly to caller's guest session.
        existing = self._db.execute(
            select(Order).where(
                Order.guest_session_id == gctx.session_id,
                Order.idempotency_key == payload.idempotency_key,
            )
        ).scalar_one_or_none()
        if existing is not None:
            return self._to_public_order(existing)

        menu, version, lines, subtotal = self._validate_and_price_lines(
            organization_id=gctx.organization_id,
            branch_id=gctx.branch_id,
            expected_menu_version_number=payload.expected_menu_version_number,
            lines=payload.lines,
        )
        order_number = self._next_order_number(
            organization_id=gctx.organization_id, branch_id=gctx.branch_id
        )
        order = Order(
            organization_id=gctx.organization_id,
            branch_id=gctx.branch_id,
            table_id=gctx.table_id,
            guest_session_id=gctx.session_id,
            order_number=order_number,
            order_ref=secrets.token_urlsafe(18),
            idempotency_key=payload.idempotency_key,
            status="awaiting_confirmation",
            menu_id=menu.id,
            menu_version_id=version.id,
            menu_version_number=version.version_number,
            currency_code=menu.currency_code,
            subtotal_amount=subtotal,
            tax_amount=Decimal("0.00"),
            tax_configured=False,
            tax_snapshot={"configured": False, "note": TAX_DISCLOSURE},
            total_amount=subtotal,
            customer_note=payload.customer_note,
            version=1,
        )
        self._db.add(order)
        self._db.flush()

        for idx, ln in enumerate(lines):
            self._db.add(
                OrderItem(
                    organization_id=gctx.organization_id,
                    branch_id=gctx.branch_id,
                    order_id=order.id,
                    item_ref=f"ln{idx + 1}-{ln.item_ref[:10]}",
                    menu_item_id=ln.menu_item_id,
                    item_name_snapshot=ln.item_name,
                    variant_name_snapshot=ln.variant_name,
                    modifier_snapshots=ln.modifiers,
                    dietary_labels_snapshot=ln.dietary_labels,
                    allergen_status_snapshot=ln.allergen_status,
                    allergen_codes_snapshot=ln.allergen_codes,
                    branch_override_applied=ln.branch_override_applied,
                    unit_price=ln.unit_price,
                    quantity_ordered=ln.quantity,
                    quantity_cancelled=0,
                    quantity_dispatched=0,
                    quantity_prepared=0,
                    line_subtotal=ln.line_subtotal,
                    status="pending_confirmation",
                    item_note=ln.note,
                )
            )
        self._db.flush()
        self._record_event(
            order=order,
            event_type="order.submitted",
            previous_state=None,
            new_state="awaiting_confirmation",
            actor_type="guest",
            actor_id=f"guest_session:{gctx.session_id}",
            metadata={"line_count": len(lines), "subtotal": _money(subtotal)},
            idempotency_key=payload.idempotency_key,
        )
        self._audit.record(
            context=gctx.tenant_ctx,
            action="order.submitted",
            entity_type="order",
            entity_id=order.id,
            organization_id=gctx.organization_id,
            branch_id=gctx.branch_id,
            metadata={"order_number": order.order_number, "menu_version": version.version_number},
        )
        self._db.flush()
        self._db.refresh(order)
        result = self._to_public_order(order)
        self._db.commit()
        return result

    def confirm_order(
        self,
        *,
        session_cookie_token: str | None,
        order_ref: str,
    ) -> PublicOrderResponse:
        """Explicit customer confirmation: sets server UTC 2-minute cancellation deadline."""
        gctx = self._resolve_guest_session(session_cookie_token=session_cookie_token)
        order = self._db.execute(
            select(Order)
            .where(Order.order_ref == order_ref, Order.guest_session_id == gctx.session_id)
            .with_for_update()
        ).scalar_one_or_none()
        if order is None:
            raise NotFoundError("Order was not found.")

        if order.status == "confirmed":
            return self._to_public_order(order)
        if order.status != "awaiting_confirmation":
            raise AppError(
                code="invalid_order_transition",
                message=f"Order in state '{order.status}' cannot be confirmed.",
                status_code=409,
            )

        now = _db_utc_now(self._db)
        deadline = now + timedelta(seconds=DIRECT_CANCEL_WINDOW_SECONDS)
        order.status = "confirmed"
        order.confirmed_at = now
        order.cancellation_deadline_at = deadline
        order.version += 1

        items = list(
            self._db.execute(
                select(OrderItem).where(OrderItem.order_id == order.id).with_for_update()
            )
            .scalars()
            .all()
        )
        for it in items:
            it.status = "confirmed"
            it.cancellation_deadline_at = deadline

        self._record_event(
            order=order,
            event_type="order.confirmed",
            previous_state="awaiting_confirmation",
            new_state="confirmed",
            actor_type="guest",
            actor_id=f"guest_session:{gctx.session_id}",
            metadata={"cancellation_deadline_at": deadline.isoformat()},
        )
        self._audit.record(
            context=gctx.tenant_ctx,
            action="order.confirmed",
            entity_type="order",
            entity_id=order.id,
            organization_id=gctx.organization_id,
            branch_id=gctx.branch_id,
            metadata={"order_number": order.order_number},
        )
        self._db.flush()
        self._db.refresh(order)
        result = self._to_public_order(order)
        self._db.commit()
        self._emit_order_event(
            org_id=gctx.organization_id,
            branch_id=gctx.branch_id,
            guest_session_id=gctx.session_id,
            event_type="order.confirmed",
            order_number=result.order_number,
            status=result.status,
        )
        return result

    def list_guest_orders(self, *, session_cookie_token: str | None) -> list[PublicOrderResponse]:
        gctx = self._resolve_guest_session(session_cookie_token=session_cookie_token)
        orders = (
            self._db.execute(
                select(Order)
                .where(Order.guest_session_id == gctx.session_id)
                .order_by(Order.created_at.desc())
            )
            .scalars()
            .all()
        )
        return [self._to_public_order(o) for o in orders]

    def get_guest_order(
        self, *, session_cookie_token: str | None, order_ref: str
    ) -> PublicOrderResponse:
        gctx = self._resolve_guest_session(session_cookie_token=session_cookie_token)
        order = self._db.execute(
            select(Order).where(
                Order.order_ref == order_ref, Order.guest_session_id == gctx.session_id
            )
        ).scalar_one_or_none()
        if order is None:
            raise NotFoundError("Order was not found.")
        return self._to_public_order(order)

    def cancel_order_item_direct(
        self,
        *,
        session_cookie_token: str | None,
        order_ref: str,
        item_ref: str,
        payload: OrderItemCancelRequest,
    ) -> PublicOrderResponse:
        """Direct customer cancellation within 2-min server-UTC window before dispatch."""
        gctx = self._resolve_guest_session(session_cookie_token=session_cookie_token)
        order = self._db.execute(
            select(Order)
            .where(Order.order_ref == order_ref, Order.guest_session_id == gctx.session_id)
            .with_for_update()
        ).scalar_one_or_none()
        if order is None:
            raise NotFoundError("Order was not found.")

        # Idempotency guard prevents double-cancellation on retries.
        dup = self._db.execute(
            select(OrderCancellation).where(
                OrderCancellation.order_id == order.id,
                OrderCancellation.idempotency_key == payload.idempotency_key,
            )
        ).scalar_one_or_none()
        if dup is not None:
            return self._to_public_order(order)

        item = self._db.execute(
            select(OrderItem)
            .where(OrderItem.order_id == order.id, OrderItem.item_ref == item_ref)
            .with_for_update()
        ).scalar_one_or_none()
        if item is None:
            raise NotFoundError("Order item was not found.")

        if order.status == "awaiting_confirmation":
            # Allow direct cancellation prior to confirmation with no dispatch.
            pass
        else:
            now = _db_utc_now(self._db)
            if (
                item.cancellation_deadline_at is None
                or now > item.cancellation_deadline_at
            ):
                raise AppError(
                    code="cancellation_window_expired",
                    message=(
                        "The 2-minute direct cancellation window has expired. "
                        "You may submit a cancellation request for staff review."
                    ),
                    status_code=409,
                )

        cancellable = item.quantity_ordered - item.quantity_cancelled - item.quantity_dispatched
        if cancellable <= 0:
            if item.quantity_dispatched > 0:
                raise AppError(
                    code="item_already_dispatched",
                    message=(
                        "This item has already been dispatched. "
                        "Submit a cancellation request for staff review instead."
                    ),
                    status_code=409,
                )
            raise AppError(
                code="quantity_not_cancellable",
                message="No remaining quantity is eligible for cancellation.",
                status_code=409,
            )
        if payload.quantity > cancellable:
            raise AppError(
                code="quantity_not_cancellable",
                message=f"Only {cancellable} unit(s) can be cancelled directly.",
                status_code=409,
            )

        prev_item_state = item.status
        prev_order_state = order.status
        item.quantity_cancelled += payload.quantity
        if order.status == "awaiting_confirmation":
            item.status = (
                "cancelled"
                if item.quantity_cancelled >= item.quantity_ordered
                else "pending_confirmation"
            )
        else:
            item.status = _compute_item_status(
                item.quantity_ordered, item.quantity_cancelled, item.quantity_dispatched
            )

        fin_adj = (item.unit_price * payload.quantity).quantize(Decimal("0.01"))
        self._db.add(
            OrderCancellation(
                organization_id=order.organization_id,
                branch_id=order.branch_id,
                order_id=order.id,
                order_item_id=item.id,
                guest_session_id=gctx.session_id,
                idempotency_key=payload.idempotency_key,
                cancellation_type="customer_direct_pre_dispatch",
                status="applied",
                quantity_requested=payload.quantity,
                quantity_approved=payload.quantity,
                reason=payload.reason,
                related_dispatch_state=prev_item_state,
                financial_adjustment_amount=fin_adj,
                requested_by_actor_type="guest",
                requested_by_actor_id=f"guest_session:{gctx.session_id}",
            )
        )

        all_items = list(
            self._db.execute(
                select(OrderItem).where(OrderItem.order_id == order.id).with_for_update()
            )
            .scalars()
            .all()
        )
        self._recalculate_order_totals(order, all_items)
        order.status = _compute_order_status(all_items)
        order.version += 1

        self._record_event(
            order=order,
            order_item_id=item.id,
            event_type="order_item.cancelled_direct",
            previous_state=prev_item_state,
            new_state=item.status,
            actor_type="guest",
            actor_id=f"guest_session:{gctx.session_id}",
            reason=payload.reason,
            metadata={
                "quantity_cancelled": payload.quantity,
                "financial_adjustment": _money(fin_adj),
                "order_previous_state": prev_order_state,
                "order_new_state": order.status,
            },
            idempotency_key=payload.idempotency_key,
        )
        self._audit.record(
            context=gctx.tenant_ctx,
            action="order_item.cancelled_direct",
            entity_type="order",
            entity_id=order.id,
            organization_id=gctx.organization_id,
            branch_id=gctx.branch_id,
            metadata={"item_ref": item_ref, "quantity": payload.quantity},
        )
        self._db.flush()
        self._db.refresh(order)
        result = self._to_public_order(order)
        self._db.commit()
        return result

    def submit_post_dispatch_cancellation_request(
        self,
        *,
        session_cookie_token: str | None,
        order_ref: str,
        item_ref: str,
        payload: OrderItemCancellationRequestCreate,
    ) -> PublicOrderResponse:
        """Create a staff-review cancellation request WITHOUT altering live order quantities."""
        gctx = self._resolve_guest_session(session_cookie_token=session_cookie_token)
        order = self._db.execute(
            select(Order)
            .where(Order.order_ref == order_ref, Order.guest_session_id == gctx.session_id)
            .with_for_update()
        ).scalar_one_or_none()
        if order is None:
            raise NotFoundError("Order was not found.")

        dup = self._db.execute(
            select(OrderCancellation).where(
                OrderCancellation.order_id == order.id,
                OrderCancellation.idempotency_key == payload.idempotency_key,
            )
        ).scalar_one_or_none()
        if dup is not None:
            return self._to_public_order(order)

        item = self._db.execute(
            select(OrderItem)
            .where(OrderItem.order_id == order.id, OrderItem.item_ref == item_ref)
            .with_for_update()
        ).scalar_one_or_none()
        if item is None:
            raise NotFoundError("Order item was not found.")

        remaining = (
            item.quantity_ordered
            - item.quantity_cancelled
            - item.quantity_post_dispatch_cancelled
        )
        if payload.quantity > remaining:
            raise AppError(
                code="quantity_exceeds_remaining",
                message=f"Only {remaining} active unit(s) remain on this item.",
                status_code=422,
            )

        self._db.add(
            OrderCancellation(
                organization_id=order.organization_id,
                branch_id=order.branch_id,
                order_id=order.id,
                order_item_id=item.id,
                guest_session_id=gctx.session_id,
                idempotency_key=payload.idempotency_key,
                cancellation_type="customer_post_dispatch_request",
                status="pending_review",
                quantity_requested=payload.quantity,
                quantity_approved=0,
                reason=payload.reason,
                related_dispatch_state=item.status,
                financial_adjustment_amount=Decimal("0.00"),
                requested_by_actor_type="guest",
                requested_by_actor_id=f"guest_session:{gctx.session_id}",
            )
        )
        self._record_event(
            order=order,
            order_item_id=item.id,
            event_type="order_item.cancellation_requested",
            previous_state=item.status,
            new_state=item.status,
            actor_type="guest",
            actor_id=f"guest_session:{gctx.session_id}",
            reason=payload.reason,
            metadata={"quantity_requested": payload.quantity},
            idempotency_key=payload.idempotency_key,
        )
        self._audit.record(
            context=gctx.tenant_ctx,
            action="order_item.cancellation_requested",
            entity_type="order",
            entity_id=order.id,
            organization_id=gctx.organization_id,
            branch_id=gctx.branch_id,
            metadata={"item_ref": item_ref, "quantity": payload.quantity},
        )
        self._db.flush()
        self._db.refresh(order)
        result = self._to_public_order(order)
        self._db.commit()
        return result

    # --- Staff Transition Foundations (RBAC-only, Step 8 UI deferred) ---

    def list_branch_orders(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        status_filter: str | None = None,
        search: str | None = None,
        sort: str = "newest",
    ) -> list[StaffOrderResponse]:
        apply_tenant_context(self._db, context)
        stmt = select(Order).where(
            Order.organization_id == organization_id,
            Order.branch_id == branch_id,
        )
        if status_filter:
            stmt = stmt.where(Order.status == status_filter)
        if search and search.strip():
            like = f"%{search.strip()}%"
            stmt = stmt.where(Order.order_number.ilike(like) | Order.customer_note.ilike(like))
        if sort == "oldest":
            stmt = stmt.order_by(Order.created_at.asc())
        elif sort == "priority":
            stmt = stmt.order_by(
                text(
                    "CASE status "
                    "WHEN 'confirmed' THEN 1 "
                    "WHEN 'partially_dispatched' THEN 2 "
                    "WHEN 'preparing' THEN 3 "
                    "WHEN 'partially_ready' THEN 4 "
                    "WHEN 'ready' THEN 5 "
                    "WHEN 'awaiting_confirmation' THEN 6 "
                    "ELSE 7 END ASC"
                ),
                Order.created_at.asc(),
            )
        else:
            stmt = stmt.order_by(Order.created_at.desc())
        orders = self._db.execute(stmt.limit(100)).scalars().all()
        return [self._to_staff_order(o) for o in orders]

    def get_branch_order(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        order_id: uuid.UUID,
    ) -> StaffOrderResponse:
        apply_tenant_context(self._db, context)
        order = self._db.execute(
            select(Order).where(
                Order.id == order_id,
                Order.organization_id == organization_id,
                Order.branch_id == branch_id,
            )
        ).scalar_one_or_none()
        if order is None:
            raise NotFoundError("Order was not found.")
        return self._to_staff_order(order)

    def dispatch_order_item(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        order_id: uuid.UUID,
        order_item_id: uuid.UUID,
        payload: StaffDispatchItemRequest,
    ) -> StaffOrderResponse:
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
        if order.status == "awaiting_confirmation":
            raise AppError(
                code="order_not_confirmed",
                message="Orders cannot be dispatched before explicit customer confirmation.",
                status_code=409,
            )

        item = self._db.execute(
            select(OrderItem)
            .where(OrderItem.id == order_item_id, OrderItem.order_id == order.id)
            .with_for_update()
        ).scalar_one_or_none()
        if item is None:
            raise NotFoundError("Order item was not found.")

        dispatchable = item.quantity_ordered - item.quantity_cancelled - item.quantity_dispatched
        if payload.quantity > dispatchable:
            raise AppError(
                code="quantity_not_dispatchable",
                message=f"Only {dispatchable} unit(s) remain to dispatch.",
                status_code=409,
            )

        prev_item = item.status
        item.quantity_dispatched += payload.quantity
        item.status = _compute_item_status(
            item.quantity_ordered, item.quantity_cancelled, item.quantity_dispatched
        )

        all_items = list(
            self._db.execute(
                select(OrderItem).where(OrderItem.order_id == order.id).with_for_update()
            )
            .scalars()
            .all()
        )
        order.status = _compute_order_status(all_items)
        order.version += 1

        self._record_event(
            order=order,
            order_item_id=item.id,
            event_type="order_item.dispatched",
            previous_state=prev_item,
            new_state=item.status,
            actor_type="user",
            actor_id=str(context.user_id) if context.user_id else context.actor_id,
            reason=payload.reason,
            metadata={"quantity_dispatched": payload.quantity},
        )
        self._audit.record(
            context=context,
            action="order_item.dispatched",
            entity_type="order",
            entity_id=order.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"order_item_id": str(item.id), "quantity": payload.quantity},
        )
        self._db.flush()
        self._db.refresh(order)
        result = self._to_staff_order(order)
        self._db.commit()
        return result

    def review_cancellation_request(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        order_id: uuid.UUID,
        cancellation_id: uuid.UUID,
        payload: StaffCancellationReviewRequest,
    ) -> StaffOrderResponse:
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

        req = self._db.execute(
            select(OrderCancellation)
            .where(
                OrderCancellation.id == cancellation_id,
                OrderCancellation.order_id == order.id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if req is None:
            raise NotFoundError("Cancellation request was not found.")
        if req.status != "pending_review":
            raise AppError(
                code="cancellation_already_reviewed",
                message="This cancellation request has already been reviewed.",
                status_code=409,
            )

        now = _db_utc_now(self._db)
        req.reviewed_by_user_id = context.user_id
        req.reviewed_at = now
        req.review_note = payload.review_note

        item = self._db.execute(
            select(OrderItem)
            .where(OrderItem.id == req.order_item_id, OrderItem.order_id == order.id)
            .with_for_update()
        ).scalar_one()

        if payload.decision == "reject":
            req.status = "rejected"
            req.quantity_approved = 0
            event_type = "order_item.cancellation_rejected"
        else:
            qty = (
                payload.quantity_approved
                if payload.quantity_approved is not None
                else req.quantity_requested
            )
            if qty < 1 or qty > req.quantity_requested:
                raise AppError(
                    code="invalid_approval_quantity",
                    message="Approved quantity must be between 1 and requested quantity.",
                    status_code=422,
                )
            remaining = (
                item.quantity_ordered
                - item.quantity_cancelled
                - item.quantity_post_dispatch_cancelled
            )
            if qty > remaining:
                raise AppError(
                    code="quantity_exceeds_remaining",
                    message=f"Only {remaining} unit(s) remain active.",
                    status_code=409,
                )
            req.status = "approved"
            req.quantity_approved = qty
            req.financial_adjustment_amount = (item.unit_price * qty).quantize(Decimal("0.01"))

            # Preserve historical `quantity_dispatched` IMMUTABLY!
            # Allocate undispatched portion to `quantity_cancelled` and any dispatched
            # portion to `quantity_post_dispatch_cancelled` without erasing dispatch history.
            undispatched_avail = max(
                0, item.quantity_ordered - item.quantity_cancelled - item.quantity_dispatched
            )
            pre_dispatch_part = min(qty, undispatched_avail)
            post_dispatch_part = qty - pre_dispatch_part
            item.quantity_cancelled += pre_dispatch_part
            item.quantity_post_dispatch_cancelled += post_dispatch_part

            # Annotate dispatched kitchen ticket items without altering their dispatch count.
            if post_dispatch_part > 0:
                left_to_flag = post_dispatch_part
                t_items = (
                    self._db.execute(
                        select(KitchenTicketItem)
                        .where(KitchenTicketItem.order_item_id == item.id)
                        .order_by(KitchenTicketItem.created_at.desc())
                        .with_for_update()
                    )
                    .scalars()
                    .all()
                )
                for ti in t_items:
                    if left_to_flag <= 0:
                        break
                    room = ti.quantity_dispatched - ti.post_dispatch_cancelled_qty
                    if room > 0:
                        delta = min(left_to_flag, room)
                        ti.post_dispatch_cancelled_qty += delta
                        left_to_flag -= delta

            eff_rem = (
                item.quantity_ordered
                - item.quantity_cancelled
                - item.quantity_post_dispatch_cancelled
            )
            if eff_rem <= 0:
                item.status = "cancelled"
            elif pre_dispatch_part > 0 or post_dispatch_part > 0:
                item.status = (
                    "partially_cancelled"
                    if item.quantity_dispatched == 0
                    else item.status
                )

            all_items = list(
                self._db.execute(
                    select(OrderItem).where(OrderItem.order_id == order.id).with_for_update()
                )
                .scalars()
                .all()
            )
            self._recalculate_order_totals(order, all_items)
            from app.services.kitchen import _sync_order_status_from_items

            _sync_order_status_from_items(order, all_items)
            order.version += 1
            event_type = "order_item.cancellation_approved"

        self._record_event(
            order=order,
            order_item_id=item.id,
            event_type=event_type,
            previous_state=req.related_dispatch_state,
            new_state=item.status,
            actor_type="user",
            actor_id=str(context.user_id) if context.user_id else context.actor_id,
            reason=payload.review_note,
            metadata={"decision": payload.decision, "quantity_approved": req.quantity_approved},
        )
        self._audit.record(
            context=context,
            action=event_type,
            entity_type="order_cancellation",
            entity_id=req.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"order_id": str(order.id), "decision": payload.decision},
        )
        self._db.flush()
        self._db.refresh(order)
        result = self._to_staff_order(order)
        self._db.commit()
        return result
