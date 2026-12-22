"""Payment intents, signed webhook settlement, cash confirmations, refunds & reports."""

from __future__ import annotations

import hashlib
import secrets
import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.realtime import RealtimePublisher, guest_session_channel, staff_branch_channel
from app.core.security import hash_token
from app.core.tenant import TenantContext, apply_tenant_context
from app.models.billing import (
    Bill,
    BillLineItem,
    BillOrder,
    BillSplit,
    CashPayment,
    FinancialLedgerEntry,
    PaymentAllocation,
    PaymentIntent,
    PaymentProviderConfiguration,
    PaymentTransaction,
    PaymentWebhookEvent,
    Receipt,
    ReconciliationRecord,
    Refund,
    Tip,
)
from app.models.order import Order
from app.schemas.billing import (
    BillLineItemResponse,
    BillSplitResponse,
    CashPaymentCreateRequest,
    FinancialOverviewResponse,
    GuestPaymentIntentCreateRequest,
    LedgerEntryResponse,
    PaymentIntentResponse,
    PaymentProviderConfigResponse,
    PaymentProviderConfigUpdateRequest,
    PaymentTransactionResponse,
    PublicBillResponse,
    ReceiptResponse,
    ReconciliationCreateRequest,
    ReconciliationResponse,
    RefundCreateRequest,
    RefundResponse,
    RefundReviewRequest,
)
from app.services.audit import AuditService
from app.services.billing import LedgerService, db_utc_now, issue_receipt, to_receipt_dto
from app.services.payment_provider import PaymentProvider
from app.services.tax_engine import money_str, round_money, to_decimal


class PaymentService:
    """Authoritative payment processing, webhook settlement, refunds, and financial reports."""

    def __init__(
        self,
        session: Session,
        provider: PaymentProvider,
        publisher: RealtimePublisher | None = None,
    ) -> None:
        self._db = session
        self._provider = provider
        self._audit = AuditService(session)
        self._ledger = LedgerService(session)
        self._pub = publisher

    # --- Helpers ---

    def _emit_billing_event(
        self,
        *,
        org_id: uuid.UUID,
        branch_id: uuid.UUID,
        guest_session_id: uuid.UUID | None,
        event_type: str,
        bill_number: str,
        status: str,
    ) -> None:
        if self._pub is None:
            return
        self._pub.publish(
            staff_branch_channel(org_id, branch_id),
            event_type=event_type,
            payload={"bill_number": bill_number, "status": status},
        )
        if guest_session_id is not None:
            self._pub.publish(
                guest_session_channel(guest_session_id),
                event_type=event_type,
                payload={"event": event_type, "status": status},
            )

    def _resolve_guest_session(
        self, *, session_cookie_token: str | None
    ) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID | None, TenantContext]:
        if not session_cookie_token:
            raise AppError(
                code="guest_session_required",
                message="Please scan your table QR code to view your bill.",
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
        if sess is None or sess["status"] != "active":
            raise AppError(
                code="guest_session_invalid",
                message="Your guest session is invalid or inactive.",
                status_code=401,
            )
        now = db_utc_now(self._db)
        if sess["expires_at"] <= now:
            raise AppError(
                code="guest_session_expired",
                message="Your guest session has expired.",
                status_code=401,
            )
        org_id: uuid.UUID = sess["organization_id"]
        branch_id: uuid.UUID = sess["branch_id"]
        session_id: uuid.UUID = sess["session_id"]
        table_id: uuid.UUID | None = sess["table_id"]
        ctx = TenantContext.for_branch(
            org_id,
            branch_id,
            actor_type="guest",
            actor_id=f"guest_session:{session_id}",
        )
        apply_tenant_context(self._db, ctx)
        return session_id, org_id, branch_id, table_id, ctx

    def _get_provider_cfg_row(
        self, *, organization_id: uuid.UUID, branch_id: uuid.UUID
    ) -> PaymentProviderConfiguration | None:
        return self._db.execute(
            select(PaymentProviderConfiguration).where(
                PaymentProviderConfiguration.organization_id == organization_id,
                PaymentProviderConfiguration.branch_id == branch_id,
            )
        ).scalar_one_or_none()

    def _txn_to_dto(self, t: PaymentTransaction) -> PaymentTransactionResponse:
        return PaymentTransactionResponse(
            id=t.id,
            transaction_ref=t.transaction_ref,
            bill_id=t.bill_id,
            payment_intent_id=t.payment_intent_id,
            provider_code=t.provider_code,
            provider_transaction_id=t.provider_transaction_id,
            payment_method=t.payment_method,
            currency_code=t.currency_code,
            amount=money_str(t.amount),
            tip_amount=money_str(t.tip_amount),
            total_amount=money_str(t.total_amount),
            refunded_amount=money_str(t.refunded_amount),
            status=t.status,
            verified_by_type=t.verified_by_type,
            verified_at=t.verified_at,
            created_at=t.created_at,
        )

    def _intent_to_dto(self, pi: PaymentIntent, bill_ref: str) -> PaymentIntentResponse:
        return PaymentIntentResponse(
            id=pi.id,
            intent_ref=pi.intent_ref,
            bill_id=pi.bill_id,
            bill_ref=bill_ref,
            bill_split_id=pi.bill_split_id,
            provider_code=pi.provider_code,
            provider_intent_id=pi.provider_intent_id,
            payment_method=pi.payment_method,
            currency_code=pi.currency_code,
            amount=money_str(pi.amount),
            tip_amount=money_str(pi.tip_amount),
            total_charge_amount=money_str(pi.total_charge_amount),
            status=pi.status,
            client_action_url=pi.client_action_url,
            failure_reason=pi.failure_reason,
            expires_at=pi.expires_at,
            created_at=pi.created_at,
        )

    def _refund_to_dto(self, rf: Refund) -> RefundResponse:
        return RefundResponse(
            id=rf.id,
            refund_ref=rf.refund_ref,
            bill_id=rf.bill_id,
            payment_transaction_id=rf.payment_transaction_id,
            refund_type=rf.refund_type,
            method=rf.method,
            currency_code=rf.currency_code,
            amount=money_str(rf.amount),
            tip_refund_amount=money_str(rf.tip_refund_amount),
            reason=rf.reason,
            status=rf.status,
            provider_refund_id=rf.provider_refund_id,
            failure_reason=rf.failure_reason,
            review_note=rf.review_note,
            processed_at=rf.processed_at,
            created_at=rf.created_at,
        )

    def _update_bill_and_split_after_payment(
        self,
        *,
        bill: Bill,
        split_id: uuid.UUID | None,
        amount_applied: Decimal,
        tip_amount: Decimal,
        now: Any,
    ) -> None:
        bill.paid_amount = round_money(bill.paid_amount + amount_applied)
        bill.tip_amount = round_money(bill.tip_amount + tip_amount)
        bill.outstanding_amount = max(
            round_money(bill.grand_total_amount - bill.paid_amount), Decimal("0.00")
        )
        if bill.outstanding_amount == Decimal("0.00"):
            bill.status = "paid"
            bill.paid_at = now
        else:
            bill.status = "partially_paid"
        bill.version += 1

        if split_id is not None:
            sp = self._db.execute(
                select(BillSplit).where(BillSplit.id == split_id).with_for_update()
            ).scalar_one_or_none()
            if sp is not None:
                sp.paid_amount = round_money(sp.paid_amount + amount_applied)
                sp.status = (
                    "paid" if sp.paid_amount >= sp.allocated_amount else "partially_paid"
                )
        self._db.flush()

    # --- Provider Configuration ---

    def get_provider_config(
        self, *, context: TenantContext, organization_id: uuid.UUID, branch_id: uuid.UUID
    ) -> PaymentProviderConfigResponse:
        apply_tenant_context(self._db, context)
        cfg = self._get_provider_cfg_row(
            organization_id=organization_id, branch_id=branch_id
        )
        return PaymentProviderConfigResponse(
            provider_code=cfg.provider_code if cfg else self._provider.provider_code,
            environment_provider_code=self._provider.provider_code,
            environment_configured=self._provider.is_configured,
            enabled=cfg.enabled if cfg else self._provider.is_configured,
            allowed_methods=(
                list(cfg.allowed_methods_json)
                if cfg
                else (["cash", "upi", "card"] if self._provider.is_configured else ["cash"])
            ),
            allow_overpayment=cfg.allow_overpayment if cfg else False,
        )

    def update_provider_config(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        payload: PaymentProviderConfigUpdateRequest,
    ) -> PaymentProviderConfigResponse:
        apply_tenant_context(self._db, context)
        cfg = self._get_provider_cfg_row(
            organization_id=organization_id, branch_id=branch_id
        )
        if cfg is None:
            cfg = PaymentProviderConfiguration(
                organization_id=organization_id,
                branch_id=branch_id,
                provider_code=payload.provider_code,
                enabled=payload.enabled,
                allowed_methods_json=list(payload.allowed_methods),
                allow_overpayment=payload.allow_overpayment,
                updated_by_user_id=context.user_id,
            )
            self._db.add(cfg)
        else:
            cfg.provider_code = payload.provider_code
            cfg.enabled = payload.enabled
            cfg.allowed_methods_json = list(payload.allowed_methods)
            cfg.allow_overpayment = payload.allow_overpayment
            cfg.updated_by_user_id = context.user_id
        self._db.flush()
        self._audit.record(
            context=context,
            action="billing.provider_config.updated",
            entity_type="payment_provider_configuration",
            entity_id=cfg.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={
                "provider_code": cfg.provider_code,
                "enabled": cfg.enabled,
                "allowed_methods": list(cfg.allowed_methods_json),
            },
        )
        resp = PaymentProviderConfigResponse(
            provider_code=cfg.provider_code,
            environment_provider_code=self._provider.provider_code,
            environment_configured=self._provider.is_configured,
            enabled=cfg.enabled,
            allowed_methods=list(cfg.allowed_methods_json),
            allow_overpayment=cfg.allow_overpayment,
        )
        self._db.commit()
        return resp

    # --- Staff Cash Payment Confirmation ---

    def record_cash_payment(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        bill_id: uuid.UUID,
        payload: CashPaymentCreateRequest,
    ) -> tuple[PaymentTransactionResponse, ReceiptResponse]:
        apply_tenant_context(self._db, context)
        if context.user_id is None:
            raise AppError(
                code="staff_user_required",
                message="Cash confirmation requires an authenticated staff member.",
                status_code=403,
            )

        # Idempotent retry check
        existing = self._db.execute(
            select(PaymentTransaction).where(
                PaymentTransaction.organization_id == organization_id,
                PaymentTransaction.branch_id == branch_id,
                PaymentTransaction.provider_code == "cash",
                PaymentTransaction.provider_event_id == payload.idempotency_key,
            )
        ).scalar_one_or_none()
        if existing is not None:
            rcpt = self._db.execute(
                select(Receipt)
                .where(Receipt.payment_transaction_id == existing.id)
                .limit(1)
            ).scalar_one()
            return self._txn_to_dto(existing), to_receipt_dto(rcpt)

        bill = self._db.execute(
            select(Bill)
            .where(
                Bill.id == bill_id,
                Bill.organization_id == organization_id,
                Bill.branch_id == branch_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if bill is None:
            raise NotFoundError("Bill not found.")
        if bill.status not in {"finalized", "partially_paid"}:
            raise ConflictError(
                f"Cash payments can only be recorded on finalized/partially_paid bills "
                f"(current: '{bill.status}')."
            )

        applied = round_money(to_decimal(payload.amount_applied, field_name="amount_applied"))
        tendered = round_money(to_decimal(payload.amount_tendered, field_name="amount_tendered"))
        tip = round_money(to_decimal(payload.tip_amount, field_name="tip_amount"))
        if applied <= Decimal("0.00"):
            raise AppError(
                code="invalid_amount",
                message="amount_applied must be greater than 0.",
                status_code=422,
            )
        if tip < Decimal("0.00"):
            raise AppError(
                code="invalid_tip",
                message="Tip amount cannot be negative.",
                status_code=422,
            )
        if applied > bill.outstanding_amount:
            raise ConflictError(
                f"Payment amount ({applied}) exceeds outstanding balance "
                f"({bill.outstanding_amount})."
            )
        if payload.bill_split_id is not None:
            sp = self._db.execute(
                select(BillSplit)
                .where(
                    BillSplit.id == payload.bill_split_id,
                    BillSplit.bill_id == bill.id,
                )
                .with_for_update()
            ).scalar_one_or_none()
            if sp is None:
                raise NotFoundError("Bill split not found.")
            remaining_split = sp.allocated_amount - sp.paid_amount
            if applied > remaining_split:
                raise ConflictError(
                    f"Payment amount ({applied}) exceeds split remaining balance "
                    f"({remaining_split})."
                )
        total_due = applied + tip
        if tendered < total_due:
            raise AppError(
                code="insufficient_cash_tendered",
                message=f"amount_tendered ({tendered}) must cover bill + tip ({total_due}).",
                status_code=422,
            )
        change = round_money(tendered - total_due)
        now = db_utc_now(self._db)

        txn = PaymentTransaction(
            organization_id=organization_id,
            branch_id=branch_id,
            bill_id=bill.id,
            guest_session_id=bill.guest_session_id,
            transaction_ref=f"TXN-{secrets.token_urlsafe(10)}",
            provider_code="cash",
            provider_transaction_id=None,
            provider_event_id=payload.idempotency_key,
            payment_method="cash",
            currency_code=bill.currency_code,
            amount=applied,
            tip_amount=tip,
            total_amount=total_due,
            status="succeeded",
            verified_by_type="staff_cash",
            verified_by_user_id=context.user_id,
            verified_at=now,
            metadata_json={"note": payload.note} if payload.note else {},
        )
        self._db.add(txn)
        self._db.flush()

        self._db.add(
            PaymentAllocation(
                organization_id=organization_id,
                branch_id=branch_id,
                payment_transaction_id=txn.id,
                bill_id=bill.id,
                bill_split_id=payload.bill_split_id,
                allocated_amount=applied,
                tip_amount=tip,
            )
        )
        self._db.add(
            CashPayment(
                organization_id=organization_id,
                branch_id=branch_id,
                payment_transaction_id=txn.id,
                bill_id=bill.id,
                bill_split_id=payload.bill_split_id,
                amount_tendered=tendered,
                amount_applied=applied,
                tip_amount=tip,
                change_returned=change,
                confirmed_by_user_id=context.user_id,
                note=payload.note.strip() if payload.note else None,
            )
        )
        if tip > Decimal("0.00"):
            self._db.add(
                Tip(
                    organization_id=organization_id,
                    branch_id=branch_id,
                    bill_id=bill.id,
                    bill_split_id=payload.bill_split_id,
                    payment_transaction_id=txn.id,
                    guest_session_id=bill.guest_session_id,
                    amount=tip,
                    currency_code=bill.currency_code,
                    allocation_policy=str(
                        bill.tax_policy_snapshot.get(
                            "tip_allocation_policy", "staff_pool_record_only"
                        )
                    ),
                    status="recorded",
                )
            )

        self._update_bill_and_split_after_payment(
            bill=bill,
            split_id=payload.bill_split_id,
            amount_applied=applied,
            tip_amount=tip,
            now=now,
        )

        # Balanced double-entry ledger: DR cash_on_hand, CR accounts_receivable & tips_payable
        self._ledger.post_balanced_group(
            organization_id=organization_id,
            branch_id=branch_id,
            entry_type="payment_cash",
            currency_code=bill.currency_code,
            idempotency_prefix=f"pay_cash:{txn.id}",
            lines=[
                (
                    "asset:cash_on_hand",
                    total_due,
                    Decimal("0.00"),
                    f"Cash confirmed for {bill.bill_number}",
                ),
                (
                    "asset:accounts_receivable",
                    Decimal("0.00"),
                    applied,
                    f"Cash applied to {bill.bill_number}",
                ),
                (
                    "liability:tips_payable",
                    Decimal("0.00"),
                    tip,
                    f"Tip collected (cash) on {bill.bill_number}",
                ),
            ],
            actor_type="user",
            actor_id=str(context.user_id),
            bill_id=bill.id,
            payment_transaction_id=txn.id,
            metadata={"change_returned": money_str(change)},
        )

        rcpt_type = "paid_final" if bill.status == "paid" else "partial_payment"
        rcpt = issue_receipt(
            self._db,
            bill=bill,
            receipt_type=rcpt_type,
            payment_transaction_id=txn.id,
            guest_session_id=bill.guest_session_id,
            payment_summary={
                "transaction_ref": txn.transaction_ref,
                "payment_method": "cash",
                "amount_applied": money_str(applied),
                "tip_amount": money_str(tip),
                "amount_tendered": money_str(tendered),
                "change_returned": money_str(change),
                "verified_by": "staff_cash",
            },
        )
        self._audit.record(
            context=context,
            action="billing.cash_payment.recorded",
            entity_type="payment_transaction",
            entity_id=txn.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={
                "bill_number": bill.bill_number,
                "amount_applied": money_str(applied),
                "tip_amount": money_str(tip),
                "bill_status": bill.status,
            },
        )
        txn_dto = self._txn_to_dto(txn)
        rcpt_dto = to_receipt_dto(rcpt)
        self._db.commit()
        self._emit_billing_event(
            org_id=organization_id,
            branch_id=branch_id,
            guest_session_id=bill.guest_session_id,
            event_type="bill.payment_updated",
            bill_number=bill.bill_number,
            status=bill.status,
        )
        return txn_dto, rcpt_dto

    # --- Public Guest Billing (Session-Scoped & Privacy-Safe) ---

    def _visible_guest_bills(
        self, *, org_id: uuid.UUID, branch_id: uuid.UUID, session_id: uuid.UUID
    ) -> list[Bill]:
        order_ids = list(
            self._db.execute(
                select(Order.id).where(
                    Order.organization_id == org_id,
                    Order.branch_id == branch_id,
                    Order.guest_session_id == session_id,
                )
            )
            .scalars()
            .all()
        )
        if not order_ids:
            return []
        bill_ids = list(
            self._db.execute(
                select(BillOrder.bill_id).where(
                    BillOrder.order_id.in_(order_ids),
                    BillOrder.is_active.is_(True),
                )
            )
            .scalars()
            .all()
        )
        if not bill_ids:
            return []
        return list(
            self._db.execute(
                select(Bill)
                .where(
                    Bill.id.in_(bill_ids),
                    Bill.status != "voided",
                )
                .order_by(Bill.created_at.desc())
            )
            .scalars()
            .all()
        )

    def _to_public_bill_dto(self, bill: Bill, session_id: uuid.UUID) -> PublicBillResponse:
        lines = list(
            self._db.execute(
                select(BillLineItem)
                .where(BillLineItem.bill_id == bill.id)
                .order_by(BillLineItem.created_at.asc())
            )
            .scalars()
            .all()
        )
        splits = list(
            self._db.execute(
                select(BillSplit)
                .where(BillSplit.bill_id == bill.id)
                .order_by(BillSplit.split_index.asc())
            )
            .scalars()
            .all()
        )
        # Only expose split rows belonging to this guest OR unassigned table shares (never other
        # guests' private identifiers).
        visible_splits = [
            s
            for s in splits
            if s.guest_session_id is None or s.guest_session_id == session_id
        ]
        cfg = self._get_provider_cfg_row(
            organization_id=bill.organization_id, branch_id=bill.branch_id
        )
        allowed = (
            list(cfg.allowed_methods_json)
            if cfg
            else (["cash", "upi", "card"] if self._provider.is_configured else ["cash"])
        )
        digital_available = bool(
            self._provider.is_configured
            and (cfg is None or (cfg.enabled and cfg.provider_code == self._provider.provider_code))
        )
        return PublicBillResponse(
            bill_ref=bill.bill_ref,
            bill_number=bill.bill_number,
            bill_scope=bill.bill_scope,
            status=bill.status,
            venue_name_snapshot=bill.venue_name_snapshot,
            branch_name_snapshot=bill.branch_name_snapshot,
            branch_address_snapshot=bill.branch_address_snapshot,
            tax_registration_snapshot=bill.tax_registration_snapshot,
            currency_code=bill.currency_code,
            tax_configured=bill.tax_configured,
            pricing_mode_snapshot=bill.pricing_mode_snapshot,
            tax_breakdown=list(bill.tax_breakdown_json),
            subtotal_amount=money_str(bill.subtotal_amount),
            discount_amount=money_str(bill.discount_amount),
            taxable_amount=money_str(bill.taxable_amount),
            tax_amount=money_str(bill.tax_amount),
            service_charge_enabled=bill.service_charge_enabled,
            service_charge_label=bill.service_charge_label,
            service_charge_amount=money_str(bill.service_charge_amount),
            tip_amount=money_str(bill.tip_amount),
            grand_total_amount=money_str(bill.grand_total_amount),
            paid_amount=money_str(bill.paid_amount),
            outstanding_amount=money_str(bill.outstanding_amount),
            tip_suggestions_percent=list(
                bill.tax_policy_snapshot.get("tip_suggestions_percent", ["5", "10", "15"])
            ),
            payment_provider_code=self._provider.provider_code,
            digital_payments_available=digital_available,
            allowed_methods=allowed,
            finalized_at=bill.finalized_at,
            paid_at=bill.paid_at,
            lines=[
                BillLineItemResponse(
                    id=ln.id,
                    order_id=ln.order_id,
                    order_number_snapshot=ln.order_number_snapshot,
                    item_name_snapshot=ln.item_name_snapshot,
                    variant_name_snapshot=ln.variant_name_snapshot,
                    modifier_snapshots=list(ln.modifier_snapshots),
                    tax_category_code=ln.tax_category_code,
                    tax_components=list(ln.tax_components_json),
                    unit_price=money_str(ln.unit_price),
                    quantity_ordered_snapshot=ln.quantity_ordered_snapshot,
                    quantity_cancelled_pre_dispatch=ln.quantity_cancelled_pre_dispatch,
                    quantity_post_dispatch_cancelled=ln.quantity_post_dispatch_cancelled,
                    quantity_billed=ln.quantity_billed,
                    line_subtotal=money_str(ln.line_subtotal),
                    discount_amount=money_str(ln.discount_amount),
                    taxable_amount=money_str(ln.taxable_amount),
                    tax_amount=money_str(ln.tax_amount),
                    line_total=money_str(ln.line_total),
                )
                for ln in lines
            ],
            splits=[
                BillSplitResponse(
                    id=s.id,
                    split_mode=s.split_mode,
                    split_index=s.split_index,
                    label=s.label,
                    allocated_amount=money_str(s.allocated_amount),
                    paid_amount=money_str(s.paid_amount),
                    remaining_amount=money_str(
                        max(s.allocated_amount - s.paid_amount, Decimal("0.00"))
                    ),
                    status=s.status,
                    items=list(s.items_json),
                )
                for s in visible_splits
            ],
        )

    def list_guest_bills(self, *, session_cookie_token: str | None) -> list[PublicBillResponse]:
        session_id, org_id, branch_id, _table_id, _ctx = self._resolve_guest_session(
            session_cookie_token=session_cookie_token
        )
        bills = self._visible_guest_bills(
            org_id=org_id, branch_id=branch_id, session_id=session_id
        )
        return [self._to_public_bill_dto(b, session_id) for b in bills]

    def get_guest_bill(
        self, *, session_cookie_token: str | None, bill_ref: str
    ) -> PublicBillResponse:
        session_id, org_id, branch_id, _table_id, _ctx = self._resolve_guest_session(
            session_cookie_token=session_cookie_token
        )
        bills = self._visible_guest_bills(
            org_id=org_id, branch_id=branch_id, session_id=session_id
        )
        bill = next((b for b in bills if b.bill_ref == bill_ref), None)
        if bill is None:
            raise NotFoundError("Bill not found for your session.")
        return self._to_public_bill_dto(bill, session_id)

    def create_guest_payment_intent(
        self,
        *,
        session_cookie_token: str | None,
        bill_ref: str,
        payload: GuestPaymentIntentCreateRequest,
    ) -> PaymentIntentResponse:
        session_id, org_id, branch_id, _table_id, ctx = self._resolve_guest_session(
            session_cookie_token=session_cookie_token
        )
        visible = self._visible_guest_bills(
            org_id=org_id, branch_id=branch_id, session_id=session_id
        )
        bill = next((b for b in visible if b.bill_ref == bill_ref), None)
        if bill is None:
            raise NotFoundError("Bill not found for your session.")
        if bill.status not in {"finalized", "partially_paid"}:
            raise ConflictError(
                "Digital payments can only be initiated for finalized bills "
                f"(current: '{bill.status}')."
            )

        existing = self._db.execute(
            select(PaymentIntent).where(
                PaymentIntent.bill_id == bill.id,
                PaymentIntent.idempotency_key == payload.idempotency_key,
            )
        ).scalar_one_or_none()
        if existing is not None:
            return self._intent_to_dto(existing, bill.bill_ref)

        # Ensure digital payments are actually configured on this environment & branch
        cfg = self._get_provider_cfg_row(organization_id=org_id, branch_id=branch_id)
        if cfg is not None and not cfg.enabled:
            raise AppError(
                code="digital_payments_disabled",
                message="Digital payments are disabled for this venue.",
                status_code=503,
            )

        # Compute authoritative payable share
        if payload.bill_split_id is not None:
            sp = self._db.execute(
                select(BillSplit).where(
                    BillSplit.id == payload.bill_split_id,
                    BillSplit.bill_id == bill.id,
                )
            ).scalar_one_or_none()
            if sp is None:
                raise NotFoundError("Bill split not found.")
            if sp.guest_session_id is not None and sp.guest_session_id != session_id:
                raise AppError(
                    code="forbidden_split_access",
                    message="This split belongs to another guest.",
                    status_code=403,
                )
            max_amount = max(sp.allocated_amount - sp.paid_amount, Decimal("0.00"))
        else:
            max_amount = bill.outstanding_amount

        amount = (
            round_money(to_decimal(payload.amount, field_name="amount"))
            if payload.amount is not None
            else max_amount
        )
        if amount <= Decimal("0.00"):
            raise AppError(
                code="invalid_amount",
                message="Payment amount must be greater than zero.",
                status_code=422,
            )
        if amount > max_amount:
            raise ConflictError(
                f"Requested payment amount ({amount}) exceeds remaining payable balance "
                f"({max_amount})."
            )
        tip = round_money(to_decimal(payload.tip_amount, field_name="tip_amount"))
        if tip < Decimal("0.00"):
            raise AppError(
                code="invalid_tip",
                message="Tip cannot be negative.",
                status_code=422,
            )

        intent_ref = f"PI-{secrets.token_urlsafe(10)}"
        # Calls real provider adapter (raises 503 if PAYMENT_PROVIDER=none!)
        prov_res = self._provider.create_intent(
            intent_ref=intent_ref,
            amount=amount,
            tip_amount=tip,
            currency_code=bill.currency_code,
            payment_method=payload.payment_method,
            idempotency_key=payload.idempotency_key,
        )

        from datetime import timedelta

        now = db_utc_now(self._db)
        pi = PaymentIntent(
            organization_id=org_id,
            branch_id=branch_id,
            bill_id=bill.id,
            bill_split_id=payload.bill_split_id,
            guest_session_id=session_id,
            intent_ref=intent_ref,
            idempotency_key=payload.idempotency_key,
            provider_code=prov_res.provider_code,
            provider_intent_id=prov_res.provider_intent_id,
            payment_method=payload.payment_method,
            currency_code=bill.currency_code,
            amount=amount,
            tip_amount=tip,
            total_charge_amount=amount + tip,
            status=prov_res.status,
            client_action_url=prov_res.client_action_url,
            expires_at=now + timedelta(minutes=15),
        )
        self._db.add(pi)
        self._db.flush()
        self._audit.record(
            context=ctx,
            action="billing.payment_intent.created",
            entity_type="payment_intent",
            entity_id=pi.id,
            organization_id=org_id,
            branch_id=branch_id,
            metadata={
                "bill_number": bill.bill_number,
                "method": pi.payment_method,
                "amount": money_str(pi.amount),
                "tip_amount": money_str(pi.tip_amount),
                "provider_code": pi.provider_code,
            },
        )
        dto = self._intent_to_dto(pi, bill.bill_ref)
        self._db.commit()
        return dto

    def list_guest_payments(
        self, *, session_cookie_token: str | None
    ) -> dict[str, list[Any]]:
        session_id, org_id, branch_id, _table_id, _ctx = self._resolve_guest_session(
            session_cookie_token=session_cookie_token
        )
        intents = list(
            self._db.execute(
                select(PaymentIntent)
                .where(
                    PaymentIntent.organization_id == org_id,
                    PaymentIntent.branch_id == branch_id,
                    PaymentIntent.guest_session_id == session_id,
                )
                .order_by(PaymentIntent.created_at.desc())
            )
            .scalars()
            .all()
        )
        bill_refs = {
            b.id: b.bill_ref
            for b in self._db.execute(
                select(Bill).where(Bill.id.in_({i.bill_id for i in intents}))
            )
            .scalars()
            .all()
        } if intents else {}
        txns = list(
            self._db.execute(
                select(PaymentTransaction)
                .where(
                    PaymentTransaction.organization_id == org_id,
                    PaymentTransaction.branch_id == branch_id,
                    PaymentTransaction.guest_session_id == session_id,
                )
                .order_by(PaymentTransaction.created_at.desc())
            )
            .scalars()
            .all()
        )
        return {
            "intents": [self._intent_to_dto(i, bill_refs.get(i.bill_id, "")) for i in intents],
            "transactions": [self._txn_to_dto(t) for t in txns],
        }

    def list_guest_receipts(
        self, *, session_cookie_token: str | None
    ) -> list[ReceiptResponse]:
        session_id, org_id, branch_id, _table_id, _ctx = self._resolve_guest_session(
            session_cookie_token=session_cookie_token
        )
        rows = list(
            self._db.execute(
                select(Receipt)
                .where(
                    Receipt.organization_id == org_id,
                    Receipt.branch_id == branch_id,
                    Receipt.guest_session_id == session_id,
                )
                .order_by(Receipt.issued_at.desc())
            )
            .scalars()
            .all()
        )
        return [to_receipt_dto(r) for r in rows]

    # --- Verified Webhook Settlement ---

    def process_webhook(
        self, *, provider_code: str, raw_body: bytes, signature: str | None
    ) -> dict[str, Any]:
        payload_hash = hashlib.sha256(raw_body).hexdigest()
        if provider_code != self._provider.provider_code:
            raise AppError(
                code="provider_mismatch",
                message=f"Provider '{provider_code}' is not active in this environment.",
                status_code=400,
            )

        try:
            event = self._provider.verify_webhook(raw_body=raw_body, signature=signature)
        except AppError as exc:
            self._db.add(
                PaymentWebhookEvent(
                    provider_code=provider_code,
                    provider_event_id="unverified",
                    event_type="invalid_signature",
                    signature_valid=False,
                    payload_sha256=payload_hash,
                    processing_status="rejected",
                    error_message=exc.message[:400],
                )
            )
            self._db.commit()
            raise

        # Narrow SECURITY DEFINER lookup (does NOT disable FORCE RLS!)
        pi_row = (
            self._db.execute(
                text(
                    "SELECT * FROM public.mysa_lookup_payment_intent_by_provider_ref(:pc, :pid)"
                ),
                {"pc": event.provider_code, "pid": event.provider_intent_id},
            )
            .mappings()
            .first()
        )
        if pi_row is None:
            self._db.add(
                PaymentWebhookEvent(
                    provider_code=event.provider_code,
                    provider_event_id=event.provider_event_id,
                    event_type=event.event_type,
                    signature_valid=True,
                    payload_sha256=payload_hash,
                    processing_status="ignored",
                    error_message="Unknown provider_intent_id",
                )
            )
            self._db.commit()
            return {"status": "ignored", "reason": "unknown_intent"}

        org_id: uuid.UUID = pi_row["organization_id"]
        branch_id: uuid.UUID = pi_row["branch_id"]
        intent_id: uuid.UUID = pi_row["intent_id"]
        ctx = TenantContext.for_branch(
            org_id,
            branch_id,
            actor_type="webhook",
            actor_id=f"provider:{event.provider_code}",
        )
        apply_tenant_context(self._db, ctx)

        # Deduplicate by (provider_code, provider_event_id)
        dup_txn = self._db.execute(
            select(PaymentTransaction).where(
                PaymentTransaction.provider_code == event.provider_code,
                PaymentTransaction.provider_event_id == event.provider_event_id,
            )
        ).scalar_one_or_none()
        if dup_txn is not None:
            self._db.add(
                PaymentWebhookEvent(
                    provider_code=event.provider_code,
                    provider_event_id=event.provider_event_id,
                    event_type=event.event_type,
                    signature_valid=True,
                    payload_sha256=payload_hash,
                    processing_status="duplicate",
                )
            )
            self._db.commit()
            return {"status": "duplicate", "transaction_ref": dup_txn.transaction_ref}

        pi = self._db.execute(
            select(PaymentIntent).where(PaymentIntent.id == intent_id).with_for_update()
        ).scalar_one()
        bill = self._db.execute(
            select(Bill).where(Bill.id == pi.bill_id).with_for_update()
        ).scalar_one()
        now = db_utc_now(self._db)

        # Verify exact amount & currency match the server-created intent
        if (
            event.currency_code != pi.currency_code
            or round_money(event.amount) != pi.amount
            or round_money(event.tip_amount) != pi.tip_amount
        ):
            self._db.add(
                PaymentWebhookEvent(
                    provider_code=event.provider_code,
                    provider_event_id=event.provider_event_id,
                    event_type=event.event_type,
                    signature_valid=True,
                    payload_sha256=payload_hash,
                    processing_status="rejected",
                    error_message="Amount or currency mismatch against payment intent.",
                )
            )
            self._db.commit()
            raise AppError(
                code="webhook_amount_mismatch",
                message="Webhook amount or currency does not match payment intent.",
                status_code=400,
            )

        # Delayed webhook protection: never regress an already succeeded payment!
        if pi.status in {"succeeded", "partially_refunded", "refunded"}:
            self._db.add(
                PaymentWebhookEvent(
                    provider_code=event.provider_code,
                    provider_event_id=event.provider_event_id,
                    event_type=event.event_type,
                    signature_valid=True,
                    payload_sha256=payload_hash,
                    processing_status="duplicate",
                    error_message="Payment intent already settled; ignored late event.",
                )
            )
            self._db.commit()
            return {"status": "already_settled"}

        if event.event_type == "payment.failed":
            pi.status = "failed"
            pi.failure_reason = event.failure_reason or "Payment declined by provider."
            txn = PaymentTransaction(
                organization_id=org_id,
                branch_id=branch_id,
                bill_id=bill.id,
                payment_intent_id=pi.id,
                guest_session_id=pi.guest_session_id,
                transaction_ref=f"TXN-{secrets.token_urlsafe(10)}",
                provider_code=event.provider_code,
                provider_transaction_id=event.provider_transaction_id,
                provider_event_id=event.provider_event_id,
                payment_method=pi.payment_method,
                currency_code=pi.currency_code,
                amount=pi.amount,
                tip_amount=pi.tip_amount,
                total_amount=pi.total_charge_amount,
                status="failed",
                verified_by_type="webhook",
                verified_at=now,
                metadata_json={"failure_reason": pi.failure_reason},
            )
            self._db.add(txn)
            self._db.add(
                PaymentWebhookEvent(
                    provider_code=event.provider_code,
                    provider_event_id=event.provider_event_id,
                    event_type=event.event_type,
                    signature_valid=True,
                    payload_sha256=payload_hash,
                    processing_status="processed",
                )
            )
            self._audit.record(
                context=ctx,
                action="billing.payment.failed",
                entity_type="payment_intent",
                entity_id=pi.id,
                organization_id=org_id,
                branch_id=branch_id,
                metadata={"reason": pi.failure_reason},
            )
            self._db.commit()
            self._emit_billing_event(
                org_id=org_id,
                branch_id=branch_id,
                guest_session_id=pi.guest_session_id,
                event_type="bill.payment_updated",
                bill_number=bill.bill_number,
                status="failed",
            )
            return {"status": "failed", "bill_status": bill.status}

        if event.event_type == "payment.expired":
            pi.status = "expired"
            self._db.add(
                PaymentWebhookEvent(
                    provider_code=event.provider_code,
                    provider_event_id=event.provider_event_id,
                    event_type=event.event_type,
                    signature_valid=True,
                    payload_sha256=payload_hash,
                    processing_status="processed",
                )
            )
            self._db.commit()
            return {"status": "expired", "bill_status": bill.status}

        if event.event_type != "payment.succeeded":
            self._db.add(
                PaymentWebhookEvent(
                    provider_code=event.provider_code,
                    provider_event_id=event.provider_event_id,
                    event_type=event.event_type,
                    signature_valid=True,
                    payload_sha256=payload_hash,
                    processing_status="ignored",
                )
            )
            self._db.commit()
            return {"status": "ignored"}

        # Prevent overpayment against outstanding balance
        if pi.amount > bill.outstanding_amount:
            pi.status = "failed"
            pi.failure_reason = "Bill balance already covered by another payment."
            self._db.add(
                PaymentWebhookEvent(
                    provider_code=event.provider_code,
                    provider_event_id=event.provider_event_id,
                    event_type=event.event_type,
                    signature_valid=True,
                    payload_sha256=payload_hash,
                    processing_status="rejected",
                    error_message=pi.failure_reason,
                )
            )
            self._db.commit()
            return {"status": "rejected_overpayment"}

        pi.status = "succeeded"
        txn = PaymentTransaction(
            organization_id=org_id,
            branch_id=branch_id,
            bill_id=bill.id,
            payment_intent_id=pi.id,
            guest_session_id=pi.guest_session_id,
            transaction_ref=f"TXN-{secrets.token_urlsafe(10)}",
            provider_code=event.provider_code,
            provider_transaction_id=event.provider_transaction_id,
            provider_event_id=event.provider_event_id,
            payment_method=pi.payment_method,
            currency_code=pi.currency_code,
            amount=pi.amount,
            tip_amount=pi.tip_amount,
            total_amount=pi.total_charge_amount,
            status="succeeded",
            verified_by_type="webhook",
            verified_at=now,
            metadata_json=dict(event.raw_metadata),
        )
        self._db.add(txn)
        self._db.flush()

        self._db.add(
            PaymentAllocation(
                organization_id=org_id,
                branch_id=branch_id,
                payment_transaction_id=txn.id,
                bill_id=bill.id,
                bill_split_id=pi.bill_split_id,
                allocated_amount=pi.amount,
                tip_amount=pi.tip_amount,
            )
        )
        if pi.tip_amount > Decimal("0.00"):
            self._db.add(
                Tip(
                    organization_id=org_id,
                    branch_id=branch_id,
                    bill_id=bill.id,
                    bill_split_id=pi.bill_split_id,
                    payment_transaction_id=txn.id,
                    guest_session_id=pi.guest_session_id,
                    amount=pi.tip_amount,
                    currency_code=pi.currency_code,
                    allocation_policy=str(
                        bill.tax_policy_snapshot.get(
                            "tip_allocation_policy", "staff_pool_record_only"
                        )
                    ),
                    status="recorded",
                )
            )

        self._update_bill_and_split_after_payment(
            bill=bill,
            split_id=pi.bill_split_id,
            amount_applied=pi.amount,
            tip_amount=pi.tip_amount,
            now=now,
        )

        self._ledger.post_balanced_group(
            organization_id=org_id,
            branch_id=branch_id,
            entry_type="payment_digital",
            currency_code=bill.currency_code,
            idempotency_prefix=f"pay_digital:{txn.id}",
            lines=[
                (
                    "asset:gateway_clearing",
                    pi.total_charge_amount,
                    Decimal("0.00"),
                    f"Gateway settlement ({pi.payment_method}) for {bill.bill_number}",
                ),
                (
                    "asset:accounts_receivable",
                    Decimal("0.00"),
                    pi.amount,
                    f"Digital payment applied to {bill.bill_number}",
                ),
                (
                    "liability:tips_payable",
                    Decimal("0.00"),
                    pi.tip_amount,
                    f"Tip collected ({pi.payment_method}) on {bill.bill_number}",
                ),
            ],
            actor_type="webhook",
            actor_id=f"provider:{event.provider_code}",
            bill_id=bill.id,
            payment_transaction_id=txn.id,
            metadata={"provider_event_id": event.provider_event_id},
        )

        rcpt_type = "paid_final" if bill.status == "paid" else "partial_payment"
        rcpt = issue_receipt(
            self._db,
            bill=bill,
            receipt_type=rcpt_type,
            payment_transaction_id=txn.id,
            guest_session_id=pi.guest_session_id,
            payment_summary={
                "transaction_ref": txn.transaction_ref,
                "provider_code": txn.provider_code,
                "provider_transaction_id": txn.provider_transaction_id,
                "payment_method": txn.payment_method,
                "amount_applied": money_str(pi.amount),
                "tip_amount": money_str(pi.tip_amount),
                "total_charged": money_str(pi.total_charge_amount),
                "verified_by": "webhook",
            },
        )
        self._db.add(
            PaymentWebhookEvent(
                provider_code=event.provider_code,
                provider_event_id=event.provider_event_id,
                event_type=event.event_type,
                signature_valid=True,
                payload_sha256=payload_hash,
                processing_status="processed",
            )
        )
        self._audit.record(
            context=ctx,
            action="billing.payment.succeeded",
            entity_type="payment_transaction",
            entity_id=txn.id,
            organization_id=org_id,
            branch_id=branch_id,
            metadata={
                "bill_number": bill.bill_number,
                "amount": money_str(pi.amount),
                "tip_amount": money_str(pi.tip_amount),
                "bill_status": bill.status,
                "receipt_number": rcpt.receipt_number,
            },
        )
        txn_ref = txn.transaction_ref
        bill_status = bill.status
        rcpt_num = rcpt.receipt_number
        bill_num = bill.bill_number
        guest_sid = pi.guest_session_id
        self._db.commit()
        self._emit_billing_event(
            org_id=org_id,
            branch_id=branch_id,
            guest_session_id=guest_sid,
            event_type="bill.payment_updated",
            bill_number=bill_num,
            status=bill_status,
        )
        return {
            "status": "processed",
            "transaction_ref": txn_ref,
            "bill_status": bill_status,
            "receipt_number": rcpt_num,
        }

    # --- Staff Queries, Refunds, Ledger, Reconciliation & Owner Overview ---

    def list_bill_payments(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        bill_id: uuid.UUID,
    ) -> dict[str, list[Any]]:
        apply_tenant_context(self._db, context)
        bill = self._db.execute(
            select(Bill).where(
                Bill.id == bill_id,
                Bill.organization_id == organization_id,
                Bill.branch_id == branch_id,
            )
        ).scalar_one_or_none()
        if bill is None:
            raise NotFoundError("Bill not found.")
        intents = list(
            self._db.execute(
                select(PaymentIntent)
                .where(PaymentIntent.bill_id == bill.id)
                .order_by(PaymentIntent.created_at.desc())
            )
            .scalars()
            .all()
        )
        txns = list(
            self._db.execute(
                select(PaymentTransaction)
                .where(PaymentTransaction.bill_id == bill.id)
                .order_by(PaymentTransaction.created_at.desc())
            )
            .scalars()
            .all()
        )
        refunds = list(
            self._db.execute(
                select(Refund)
                .where(Refund.bill_id == bill.id)
                .order_by(Refund.created_at.desc())
            )
            .scalars()
            .all()
        )
        return {
            "intents": [self._intent_to_dto(i, bill.bill_ref) for i in intents],
            "transactions": [self._txn_to_dto(t) for t in txns],
            "refunds": [self._refund_to_dto(r) for r in refunds],
        }

    def list_bill_receipts(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        bill_id: uuid.UUID,
    ) -> list[ReceiptResponse]:
        apply_tenant_context(self._db, context)
        rows = list(
            self._db.execute(
                select(Receipt)
                .where(
                    Receipt.organization_id == organization_id,
                    Receipt.branch_id == branch_id,
                    Receipt.bill_id == bill_id,
                )
                .order_by(Receipt.issued_at.desc())
            )
            .scalars()
            .all()
        )
        return [to_receipt_dto(r) for r in rows]

    def initiate_refund(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        bill_id: uuid.UUID,
        payload: RefundCreateRequest,
    ) -> RefundResponse:
        apply_tenant_context(self._db, context)
        existing = self._db.execute(
            select(Refund).where(
                Refund.organization_id == organization_id,
                Refund.branch_id == branch_id,
                Refund.idempotency_key == payload.idempotency_key,
            )
        ).scalar_one_or_none()
        if existing is not None:
            return self._refund_to_dto(existing)

        txn = self._db.execute(
            select(PaymentTransaction)
            .where(
                PaymentTransaction.id == payload.payment_transaction_id,
                PaymentTransaction.bill_id == bill_id,
                PaymentTransaction.organization_id == organization_id,
                PaymentTransaction.branch_id == branch_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if txn is None:
            raise NotFoundError("Payment transaction not found for this bill.")
        if txn.status not in {"succeeded", "partially_refunded"}:
            raise ConflictError("Only succeeded transactions can be refunded.")

        amt = round_money(to_decimal(payload.amount, field_name="amount"))
        tip_amt = round_money(
            to_decimal(payload.tip_refund_amount, field_name="tip_refund_amount")
        )
        if amt < Decimal("0.00") or tip_amt < Decimal("0.00") or (amt + tip_amt) <= Decimal("0.00"):
            raise AppError(
                code="invalid_refund_amount",
                message="Refund total must be positive.",
                status_code=422,
            )
        refundable = round_money(txn.total_amount - txn.refunded_amount)
        if (amt + tip_amt) > refundable:
            raise ConflictError(
                f"Refund amount ({amt + tip_amt}) exceeds remaining refundable "
                f"amount ({refundable})."
            )

        rf = Refund(
            organization_id=organization_id,
            branch_id=branch_id,
            bill_id=bill_id,
            payment_transaction_id=txn.id,
            refund_ref=f"RF-{secrets.token_urlsafe(10)}",
            idempotency_key=payload.idempotency_key,
            refund_type=payload.refund_type,
            method=payload.method,
            currency_code=txn.currency_code,
            amount=amt,
            tip_refund_amount=tip_amt,
            reason=payload.reason.strip(),
            status="requested",
            requested_by_user_id=context.user_id,
        )
        self._db.add(rf)
        self._db.flush()
        self._audit.record(
            context=context,
            action="billing.refund.requested",
            entity_type="refund",
            entity_id=rf.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={
                "refund_ref": rf.refund_ref,
                "amount": money_str(amt),
                "tip_refund_amount": money_str(tip_amt),
                "reason": rf.reason,
            },
        )
        dto = self._refund_to_dto(rf)
        self._db.commit()
        return dto

    def review_refund(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        refund_id: uuid.UUID,
        payload: RefundReviewRequest,
    ) -> RefundResponse:
        apply_tenant_context(self._db, context)
        rf = self._db.execute(
            select(Refund)
            .where(
                Refund.id == refund_id,
                Refund.organization_id == organization_id,
                Refund.branch_id == branch_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if rf is None:
            raise NotFoundError("Refund request not found.")
        if rf.status != "requested":
            raise ConflictError(f"Refund is already in status '{rf.status}'.")

        now = db_utc_now(self._db)
        rf.approved_by_user_id = context.user_id
        rf.review_note = payload.review_note.strip() if payload.review_note else None

        if payload.decision == "reject":
            rf.status = "rejected"
            rf.processed_at = now
            self._audit.record(
                context=context,
                action="billing.refund.rejected",
                entity_type="refund",
                entity_id=rf.id,
                organization_id=organization_id,
                branch_id=branch_id,
                metadata={"refund_ref": rf.refund_ref, "note": rf.review_note},
            )
            dto = self._refund_to_dto(rf)
            self._db.commit()
            return dto

        txn = self._db.execute(
            select(PaymentTransaction)
            .where(PaymentTransaction.id == rf.payment_transaction_id)
            .with_for_update()
        ).scalar_one()
        bill = self._db.execute(
            select(Bill).where(Bill.id == rf.bill_id).with_for_update()
        ).scalar_one()

        total_rf = rf.amount + rf.tip_refund_amount
        if total_rf > round_money(txn.total_amount - txn.refunded_amount):
            raise ConflictError("Refund exceeds remaining refundable balance on transaction.")

        if rf.method == "provider":
            if not self._provider.is_configured or not txn.provider_transaction_id:
                rf.status = "failed"
                rf.failure_reason = "Digital refund provider is not configured."
                self._db.commit()
                return self._refund_to_dto(rf)
            prov_rf = self._provider.initiate_refund(
                provider_transaction_id=txn.provider_transaction_id,
                amount=total_rf,
                currency_code=rf.currency_code,
                idempotency_key=rf.idempotency_key,
            )
            if prov_rf.status != "succeeded":
                rf.status = "failed"
                rf.failure_reason = prov_rf.failure_reason or "Provider refund failed."
                self._db.commit()
                return self._refund_to_dto(rf)
            rf.provider_refund_id = prov_rf.provider_refund_id

        rf.status = "succeeded"
        rf.processed_at = now
        txn.refunded_amount = round_money(txn.refunded_amount + total_rf)
        txn.status = (
            "refunded" if txn.refunded_amount >= txn.total_amount else "partially_refunded"
        )
        bill.refunded_amount = round_money(bill.refunded_amount + rf.amount)

        clearing_acct = (
            "asset:cash_on_hand" if rf.method == "cash" else "asset:gateway_clearing"
        )
        self._ledger.post_balanced_group(
            organization_id=organization_id,
            branch_id=branch_id,
            entry_type="refund_issued",
            currency_code=rf.currency_code,
            idempotency_prefix=f"refund:{rf.id}",
            lines=[
                (
                    "contra:refunds",
                    rf.amount,
                    Decimal("0.00"),
                    f"Refund {rf.refund_ref} on {bill.bill_number}",
                ),
                (
                    "liability:tips_payable",
                    rf.tip_refund_amount,
                    Decimal("0.00"),
                    f"Tip refund {rf.refund_ref}",
                ),
                (
                    clearing_acct,
                    Decimal("0.00"),
                    total_rf,
                    f"Refund payout ({rf.method}) {rf.refund_ref}",
                ),
            ],
            actor_type="user",
            actor_id=str(context.user_id) if context.user_id else None,
            bill_id=bill.id,
            payment_transaction_id=txn.id,
            refund_id=rf.id,
            metadata={"reason": rf.reason},
        )
        issue_receipt(
            self._db,
            bill=bill,
            receipt_type="refund_note",
            payment_transaction_id=txn.id,
            guest_session_id=txn.guest_session_id,
            payment_summary={
                "refund_ref": rf.refund_ref,
                "method": rf.method,
                "amount": money_str(rf.amount),
                "tip_refund_amount": money_str(rf.tip_refund_amount),
                "reason": rf.reason,
            },
        )
        self._audit.record(
            context=context,
            action="billing.refund.succeeded",
            entity_type="refund",
            entity_id=rf.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={
                "refund_ref": rf.refund_ref,
                "amount": money_str(rf.amount),
                "method": rf.method,
            },
        )
        dto = self._refund_to_dto(rf)
        self._db.commit()
        return dto

    def list_ledger_entries(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        limit: int = 100,
    ) -> list[LedgerEntryResponse]:
        apply_tenant_context(self._db, context)
        rows = list(
            self._db.execute(
                select(FinancialLedgerEntry)
                .where(
                    FinancialLedgerEntry.organization_id == organization_id,
                    FinancialLedgerEntry.branch_id == branch_id,
                )
                .order_by(FinancialLedgerEntry.created_at.desc())
                .limit(min(max(limit, 1), 500))
            )
            .scalars()
            .all()
        )
        return [
            LedgerEntryResponse(
                id=e.id,
                entry_group_id=e.entry_group_id,
                bill_id=e.bill_id,
                payment_transaction_id=e.payment_transaction_id,
                refund_id=e.refund_id,
                entry_type=e.entry_type,
                account_code=e.account_code,
                currency_code=e.currency_code,
                debit_amount=money_str(e.debit_amount),
                credit_amount=money_str(e.credit_amount),
                description=e.description,
                actor_type=e.actor_type,
                entry_metadata=dict(e.entry_metadata),
                created_at=e.created_at,
            )
            for e in rows
        ]

    def run_reconciliation(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        payload: ReconciliationCreateRequest,
    ) -> ReconciliationResponse:
        apply_tenant_context(self._db, context)
        if payload.period_end < payload.period_start:
            raise AppError(
                code="invalid_period",
                message="period_end must be >= period_start.",
                status_code=422,
            )
        from app.models.organization import Branch

        branch = self._db.get(Branch, branch_id)
        assert branch is not None
        if payload.source_type == "cash_drawer":
            expected = self._db.execute(
                select(func.coalesce(func.sum(PaymentTransaction.total_amount), 0)).where(
                    PaymentTransaction.organization_id == organization_id,
                    PaymentTransaction.branch_id == branch_id,
                    PaymentTransaction.payment_method == "cash",
                    PaymentTransaction.status.in_(
                        ("succeeded", "partially_refunded", "refunded")
                    ),
                    PaymentTransaction.verified_at >= payload.period_start,
                    PaymentTransaction.verified_at <= payload.period_end,
                )
            ).scalar_one()
        elif payload.source_type == "provider":
            expected = self._db.execute(
                select(func.coalesce(func.sum(PaymentTransaction.total_amount), 0)).where(
                    PaymentTransaction.organization_id == organization_id,
                    PaymentTransaction.branch_id == branch_id,
                    PaymentTransaction.payment_method != "cash",
                    PaymentTransaction.status.in_(
                        ("succeeded", "partially_refunded", "refunded")
                    ),
                    PaymentTransaction.verified_at >= payload.period_start,
                    PaymentTransaction.verified_at <= payload.period_end,
                )
            ).scalar_one()
        else:
            expected = self._db.execute(
                select(
                    func.coalesce(func.sum(FinancialLedgerEntry.debit_amount), 0)
                    - func.coalesce(func.sum(FinancialLedgerEntry.credit_amount), 0)
                ).where(
                    FinancialLedgerEntry.organization_id == organization_id,
                    FinancialLedgerEntry.branch_id == branch_id,
                )
            ).scalar_one()

        exp_dec = round_money(Decimal(str(expected)))
        act_dec = round_money(to_decimal(payload.actual_amount, field_name="actual_amount"))
        diff = round_money(act_dec - exp_dec)
        status = "matched" if diff == Decimal("0.00") else "discrepancy"

        rec = ReconciliationRecord(
            organization_id=organization_id,
            branch_id=branch_id,
            source_type=payload.source_type,
            currency_code=branch.currency_code,
            period_start=payload.period_start,
            period_end=payload.period_end,
            expected_amount=exp_dec,
            actual_amount=act_dec,
            difference_amount=diff,
            status=status,
            notes=payload.notes.strip() if payload.notes else None,
            checked_by_user_id=context.user_id,
        )
        self._db.add(rec)
        self._db.flush()
        self._audit.record(
            context=context,
            action="billing.reconciliation.recorded",
            entity_type="reconciliation_record",
            entity_id=rec.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"source_type": rec.source_type, "status": status, "diff": money_str(diff)},
        )
        dto = ReconciliationResponse(
            id=rec.id,
            source_type=rec.source_type,
            currency_code=rec.currency_code,
            period_start=rec.period_start,
            period_end=rec.period_end,
            expected_amount=money_str(rec.expected_amount),
            actual_amount=money_str(rec.actual_amount),
            difference_amount=money_str(rec.difference_amount),
            status=rec.status,
            notes=rec.notes,
            created_at=rec.created_at,
        )
        self._db.commit()
        return dto

    def list_reconciliations(
        self, *, context: TenantContext, organization_id: uuid.UUID, branch_id: uuid.UUID
    ) -> list[ReconciliationResponse]:
        apply_tenant_context(self._db, context)
        rows = list(
            self._db.execute(
                select(ReconciliationRecord)
                .where(
                    ReconciliationRecord.organization_id == organization_id,
                    ReconciliationRecord.branch_id == branch_id,
                )
                .order_by(ReconciliationRecord.created_at.desc())
            )
            .scalars()
            .all()
        )
        return [
            ReconciliationResponse(
                id=r.id,
                source_type=r.source_type,
                currency_code=r.currency_code,
                period_start=r.period_start,
                period_end=r.period_end,
                expected_amount=money_str(r.expected_amount),
                actual_amount=money_str(r.actual_amount),
                difference_amount=money_str(r.difference_amount),
                status=r.status,
                notes=r.notes,
                created_at=r.created_at,
            )
            for r in rows
        ]

    def get_financial_overview(
        self, *, context: TenantContext, organization_id: uuid.UUID, branch_id: uuid.UUID
    ) -> FinancialOverviewResponse:
        apply_tenant_context(self._db, context)
        from app.models.organization import Branch

        branch = self._db.get(Branch, branch_id)
        assert branch is not None

        bills = list(
            self._db.execute(
                select(Bill).where(
                    Bill.organization_id == organization_id,
                    Bill.branch_id == branch_id,
                )
            )
            .scalars()
            .all()
        )
        billed_order_ids = {
            oid
            for oid in self._db.execute(
                select(BillOrder.order_id).where(
                    BillOrder.organization_id == organization_id,
                    BillOrder.branch_id == branch_id,
                    BillOrder.is_active.is_(True),
                )
            )
            .scalars()
            .all()
        }
        unbilled_orders = list(
            self._db.execute(
                select(Order).where(
                    Order.organization_id == organization_id,
                    Order.branch_id == branch_id,
                    Order.status.notin_(("awaiting_confirmation", "cancelled")),
                )
            )
            .scalars()
            .all()
        )
        ordered_not_billed = sum(
            (o.total_amount for o in unbilled_orders if o.id not in billed_order_ids),
            Decimal("0.00"),
        )

        active_bills = [b for b in bills if b.status in {"finalized", "partially_paid", "paid"}]
        gross_billed = sum((b.grand_total_amount for b in active_bills), Decimal("0.00"))
        discounts = sum((b.discount_amount for b in active_bills), Decimal("0.00"))
        tax_collected = sum((b.tax_amount for b in active_bills), Decimal("0.00"))
        service_charge = sum((b.service_charge_amount for b in active_bills), Decimal("0.00"))
        outstanding = sum((b.outstanding_amount for b in active_bills), Decimal("0.00"))

        txns = list(
            self._db.execute(
                select(PaymentTransaction).where(
                    PaymentTransaction.organization_id == organization_id,
                    PaymentTransaction.branch_id == branch_id,
                    PaymentTransaction.status.in_(
                        ("succeeded", "partially_refunded", "refunded")
                    ),
                )
            )
            .scalars()
            .all()
        )
        cash_collected = sum(
            (t.amount for t in txns if t.payment_method == "cash"), Decimal("0.00")
        )
        digital_collected = sum(
            (t.amount for t in txns if t.payment_method != "cash"), Decimal("0.00")
        )
        tips_collected = sum((t.tip_amount for t in txns), Decimal("0.00"))

        method_breakdown: dict[str, Decimal] = {}
        for t in txns:
            method_breakdown[t.payment_method] = (
                method_breakdown.get(t.payment_method, Decimal("0.00")) + t.amount
            )

        refunds_succeeded = self._db.execute(
            select(func.coalesce(func.sum(Refund.amount), 0)).where(
                Refund.organization_id == organization_id,
                Refund.branch_id == branch_id,
                Refund.status == "succeeded",
            )
        ).scalar_one()
        refunds_dec = round_money(Decimal(str(refunds_succeeded)))

        dr_sum, cr_sum = self._db.execute(
            select(
                func.coalesce(func.sum(FinancialLedgerEntry.debit_amount), 0),
                func.coalesce(func.sum(FinancialLedgerEntry.credit_amount), 0),
            ).where(
                FinancialLedgerEntry.organization_id == organization_id,
                FinancialLedgerEntry.branch_id == branch_id,
            )
        ).one()
        dr_dec = round_money(Decimal(str(dr_sum)))
        cr_dec = round_money(Decimal(str(cr_sum)))

        status_counts: dict[str, int] = {}
        for b in bills:
            status_counts[b.status] = status_counts.get(b.status, 0) + 1

        recon_counts: dict[str, int] = {}
        for st in self._db.execute(
            select(ReconciliationRecord.status).where(
                ReconciliationRecord.organization_id == organization_id,
                ReconciliationRecord.branch_id == branch_id,
            )
        ).scalars().all():
            recon_counts[st] = recon_counts.get(st, 0) + 1

        return FinancialOverviewResponse(
            currency_code=branch.currency_code,
            ordered_revenue_not_billed=money_str(ordered_not_billed),
            gross_billed_amount=money_str(gross_billed),
            discounts_total=money_str(discounts),
            tax_collected=money_str(tax_collected),
            service_charge_total=money_str(service_charge),
            tips_collected=money_str(tips_collected),
            cash_collected=money_str(cash_collected),
            digital_collected=money_str(digital_collected),
            refunds_total=money_str(refunds_dec),
            outstanding_balances=money_str(outstanding),
            net_collected_amount=money_str(cash_collected + digital_collected - refunds_dec),
            payment_method_breakdown={k: money_str(v) for k, v in method_breakdown.items()},
            bills_count_by_status=status_counts,
            reconciliation_status_counts=recon_counts,
            ledger_total_debits=money_str(dr_dec),
            ledger_total_credits=money_str(cr_dec),
            ledger_balanced=(dr_dec == cr_dec),
        )
