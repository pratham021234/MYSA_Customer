"""Tax policy management, immutable ledger, receipt issuance, and bill lifecycle services."""

from __future__ import annotations

import secrets
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.tenant import TenantContext, apply_tenant_context
from app.models.billing import (
    Bill,
    BillAdjustment,
    BillLineItem,
    BillOrder,
    BillSequence,
    BillSplit,
    FinancialLedgerEntry,
    Receipt,
    TaxCategory,
    TaxPolicy,
    TaxPolicyVersion,
)
from app.models.menu import MenuItem
from app.models.order import Order, OrderItem
from app.models.organization import Branch, Brand
from app.schemas.billing import (
    BillAdjustmentCreateRequest,
    BillAdjustmentResponse,
    BillGenerateRequest,
    BillLineItemResponse,
    BillResponse,
    BillSplitCreateRequest,
    BillSplitResponse,
    ReceiptResponse,
    TaxCategoryCreateRequest,
    TaxCategoryResponse,
    TaxPolicyCreateRequest,
    TaxPolicyResponse,
    TaxPolicyVersionCreateRequest,
    TaxPolicyVersionResponse,
)
from app.services.audit import AuditService
from app.services.tax_engine import (
    LineTaxInput,
    calculate_bill_taxes,
    money_str,
    parse_components,
    round_money,
    split_amount_equally,
    to_decimal,
)


def db_utc_now(db: Session) -> datetime:
    now = db.execute(text("SELECT now()")).scalar_one()
    if now.tzinfo is None:
        return now.replace(tzinfo=UTC)
    return now.astimezone(UTC)


def _next_bill_number(db: Session, org_id: uuid.UUID, branch_id: uuid.UUID) -> str:
    seq = db.execute(
        select(BillSequence)
        .where(BillSequence.branch_id == branch_id, BillSequence.organization_id == org_id)
        .with_for_update()
    ).scalar_one_or_none()
    if seq is None:
        seq = BillSequence(
            branch_id=branch_id,
            organization_id=org_id,
            last_bill_value=1,
            last_receipt_value=0,
        )
        db.add(seq)
        db.flush()
        return "BILL-000001"
    seq.last_bill_value += 1
    db.flush()
    return f"BILL-{seq.last_bill_value:06d}"


def _next_receipt_number(db: Session, org_id: uuid.UUID, branch_id: uuid.UUID) -> str:
    seq = db.execute(
        select(BillSequence)
        .where(BillSequence.branch_id == branch_id, BillSequence.organization_id == org_id)
        .with_for_update()
    ).scalar_one_or_none()
    if seq is None:
        seq = BillSequence(
            branch_id=branch_id,
            organization_id=org_id,
            last_bill_value=0,
            last_receipt_value=1,
        )
        db.add(seq)
        db.flush()
        return "RCPT-000001"
    seq.last_receipt_value += 1
    db.flush()
    return f"RCPT-{seq.last_receipt_value:06d}"


class TaxPolicyService:
    """Manages configurable, versioned branch tax policies (never hardcodes statutory rates)."""

    def __init__(self, session: Session) -> None:
        self._db = session
        self._audit = AuditService(session)

    def _to_ver_dto(self, ver: TaxPolicyVersion) -> TaxPolicyVersionResponse:
        return TaxPolicyVersionResponse(
            id=ver.id,
            version_number=ver.version_number,
            effective_from=ver.effective_from,
            effective_until=ver.effective_until,
            components=list(ver.components_json),
            category_overrides=dict(ver.category_overrides_json),
            service_charge_enabled=ver.service_charge_enabled,
            service_charge_label=ver.service_charge_label,
            service_charge_percent=f"{ver.service_charge_percent}",
            tip_suggestions_percent=list(ver.tip_suggestions_percent_json),
            tip_allocation_policy=ver.tip_allocation_policy,
            change_note=ver.change_note,
            created_at=ver.created_at,
        )

    def _to_policy_dto(self, policy: TaxPolicy) -> TaxPolicyResponse:
        versions = list(
            self._db.execute(
                select(TaxPolicyVersion)
                .where(
                    TaxPolicyVersion.tax_policy_id == policy.id,
                    TaxPolicyVersion.organization_id == policy.organization_id,
                    TaxPolicyVersion.branch_id == policy.branch_id,
                )
                .order_by(TaxPolicyVersion.version_number.desc())
            )
            .scalars()
            .all()
        )
        return TaxPolicyResponse(
            id=policy.id,
            name=policy.name,
            jurisdiction_code=policy.jurisdiction_code,
            currency_code=policy.currency_code,
            tax_registration_number=policy.tax_registration_number,
            pricing_mode=policy.pricing_mode,
            rounding_mode=policy.rounding_mode,
            is_active=policy.is_active,
            versions=[self._to_ver_dto(v) for v in versions],
        )

    def list_categories(
        self, *, context: TenantContext, organization_id: uuid.UUID, branch_id: uuid.UUID
    ) -> list[TaxCategoryResponse]:
        apply_tenant_context(self._db, context)
        rows = list(
            self._db.execute(
                select(TaxCategory)
                .where(
                    TaxCategory.organization_id == organization_id,
                    TaxCategory.branch_id == branch_id,
                )
                .order_by(TaxCategory.code.asc())
            )
            .scalars()
            .all()
        )
        return [
            TaxCategoryResponse(
                id=r.id,
                code=r.code,
                name=r.name,
                description=r.description,
                is_exempt=r.is_exempt,
                is_zero_rated=r.is_zero_rated,
                is_active=r.is_active,
            )
            for r in rows
        ]

    def create_category(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        payload: TaxCategoryCreateRequest,
    ) -> TaxCategoryResponse:
        apply_tenant_context(self._db, context)
        code = payload.code.strip().upper()
        cat = TaxCategory(
            organization_id=organization_id,
            branch_id=branch_id,
            code=code,
            name=payload.name.strip(),
            description=payload.description.strip() if payload.description else None,
            is_exempt=payload.is_exempt,
            is_zero_rated=payload.is_zero_rated,
        )
        self._db.add(cat)
        try:
            self._db.flush()
        except IntegrityError as exc:
            self._db.rollback()
            raise ConflictError(f"Tax category '{code}' already exists in this branch.") from exc

        self._audit.record(
            context=context,
            action="billing.tax_category.created",
            entity_type="tax_category",
            entity_id=cat.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"code": cat.code, "is_exempt": cat.is_exempt},
        )
        dto = TaxCategoryResponse(
            id=cat.id,
            code=cat.code,
            name=cat.name,
            description=cat.description,
            is_exempt=cat.is_exempt,
            is_zero_rated=cat.is_zero_rated,
            is_active=cat.is_active,
        )
        self._db.commit()
        return dto

    def list_policies(
        self, *, context: TenantContext, organization_id: uuid.UUID, branch_id: uuid.UUID
    ) -> list[TaxPolicyResponse]:
        apply_tenant_context(self._db, context)
        rows = list(
            self._db.execute(
                select(TaxPolicy)
                .where(
                    TaxPolicy.organization_id == organization_id,
                    TaxPolicy.branch_id == branch_id,
                )
                .order_by(TaxPolicy.created_at.desc())
            )
            .scalars()
            .all()
        )
        return [self._to_policy_dto(r) for r in rows]

    def _validate_version_fields(
        self,
        *,
        components_raw: list[dict[str, Any]],
        category_overrides_raw: dict[str, Any],
        service_charge_percent_str: str,
        tip_suggestions: list[str],
        effective_from: datetime,
        effective_until: datetime | None,
    ) -> tuple[list[dict[str, str]], dict[str, Any], Decimal, list[str]]:
        if effective_until is not None and effective_until <= effective_from:
            raise AppError(
                code="invalid_effective_window",
                message="effective_until must be after effective_from.",
                status_code=422,
            )
        comps = [c.to_dict() for c in parse_components(components_raw)]
        norm_overrides: dict[str, Any] = {}
        for k, v in category_overrides_raw.items():
            ck = k.strip().upper()
            ov_comps = [c.to_dict() for c in parse_components(v.get("components", []))]
            norm_overrides[ck] = {
                "is_exempt": bool(v.get("is_exempt", False)),
                "is_zero_rated": bool(v.get("is_zero_rated", False)),
                "components": ov_comps,
            }
        svc_pct = to_decimal(service_charge_percent_str, field_name="service_charge_percent")
        if svc_pct < Decimal("0") or svc_pct > Decimal("100"):
            raise AppError(
                code="invalid_service_charge_percent",
                message="service_charge_percent must be between 0 and 100.",
                status_code=422,
            )
        norm_tips: list[str] = []
        for t in tip_suggestions[:6]:
            tv = to_decimal(t, field_name="tip_suggestions_percent")
            if tv < Decimal("0") or tv > Decimal("100"):
                raise AppError(
                    code="invalid_tip_suggestion",
                    message="Tip suggestion percentages must be between 0 and 100.",
                    status_code=422,
                )
            norm_tips.append(f"{tv.normalize():f}")
        return comps, norm_overrides, svc_pct.quantize(Decimal("0.0001")), norm_tips

    def create_policy(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        payload: TaxPolicyCreateRequest,
    ) -> TaxPolicyResponse:
        apply_tenant_context(self._db, context)
        now = db_utc_now(self._db)
        eff_from = payload.effective_from or now
        comps, overrides, svc_pct, tips = self._validate_version_fields(
            components_raw=[c.model_dump() for c in payload.components],
            category_overrides_raw={
                k: v.model_dump() for k, v in payload.category_overrides.items()
            },
            service_charge_percent_str=payload.service_charge_percent,
            tip_suggestions=payload.tip_suggestions_percent,
            effective_from=eff_from,
            effective_until=payload.effective_until,
        )

        # Deactivate prior active policies in the same branch so selection is deterministic.
        prior_active = list(
            self._db.execute(
                select(TaxPolicy).where(
                    TaxPolicy.organization_id == organization_id,
                    TaxPolicy.branch_id == branch_id,
                    TaxPolicy.is_active.is_(True),
                )
            )
            .scalars()
            .all()
        )
        for p in prior_active:
            p.is_active = False

        policy = TaxPolicy(
            organization_id=organization_id,
            branch_id=branch_id,
            name=payload.name.strip(),
            jurisdiction_code=payload.jurisdiction_code.strip().upper(),
            currency_code=payload.currency_code.strip().upper(),
            tax_registration_number=(
                payload.tax_registration_number.strip()
                if payload.tax_registration_number
                else None
            ),
            pricing_mode=payload.pricing_mode,
            rounding_mode=payload.rounding_mode,
            is_active=True,
            created_by_user_id=context.user_id,
        )
        self._db.add(policy)
        self._db.flush()

        ver = TaxPolicyVersion(
            organization_id=organization_id,
            branch_id=branch_id,
            tax_policy_id=policy.id,
            version_number=1,
            effective_from=eff_from,
            effective_until=payload.effective_until,
            components_json=comps,
            category_overrides_json=overrides,
            service_charge_enabled=payload.service_charge_enabled,
            service_charge_label=payload.service_charge_label.strip(),
            service_charge_percent=svc_pct,
            tip_suggestions_percent_json=tips,
            tip_allocation_policy=payload.tip_allocation_policy.strip(),
            change_note=payload.change_note.strip() if payload.change_note else "Initial version",
            created_by_user_id=context.user_id,
        )
        self._db.add(ver)
        self._db.flush()

        self._audit.record(
            context=context,
            action="billing.tax_policy.created",
            entity_type="tax_policy",
            entity_id=policy.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={
                "version_number": 1,
                "pricing_mode": policy.pricing_mode,
                "jurisdiction": policy.jurisdiction_code,
            },
        )
        dto = self._to_policy_dto(policy)
        self._db.commit()
        return dto

    def add_policy_version(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        policy_id: uuid.UUID,
        payload: TaxPolicyVersionCreateRequest,
    ) -> TaxPolicyResponse:
        apply_tenant_context(self._db, context)
        policy = self._db.execute(
            select(TaxPolicy)
            .where(
                TaxPolicy.id == policy_id,
                TaxPolicy.organization_id == organization_id,
                TaxPolicy.branch_id == branch_id,
            )
            .with_for_update()
        ).scalar_one_or_none()
        if policy is None:
            raise NotFoundError("Tax policy not found.")

        now = db_utc_now(self._db)
        eff_from = payload.effective_from or now
        comps, overrides, svc_pct, tips = self._validate_version_fields(
            components_raw=[c.model_dump() for c in payload.components],
            category_overrides_raw={
                k: v.model_dump() for k, v in payload.category_overrides.items()
            },
            service_charge_percent_str=payload.service_charge_percent,
            tip_suggestions=payload.tip_suggestions_percent,
            effective_from=eff_from,
            effective_until=payload.effective_until,
        )

        max_ver = self._db.execute(
            select(func.coalesce(func.max(TaxPolicyVersion.version_number), 0)).where(
                TaxPolicyVersion.tax_policy_id == policy.id
            )
        ).scalar_one()
        next_ver = int(max_ver) + 1

        ver = TaxPolicyVersion(
            organization_id=organization_id,
            branch_id=branch_id,
            tax_policy_id=policy.id,
            version_number=next_ver,
            effective_from=eff_from,
            effective_until=payload.effective_until,
            components_json=comps,
            category_overrides_json=overrides,
            service_charge_enabled=payload.service_charge_enabled,
            service_charge_label=payload.service_charge_label.strip(),
            service_charge_percent=svc_pct,
            tip_suggestions_percent_json=tips,
            tip_allocation_policy=payload.tip_allocation_policy.strip(),
            change_note=payload.change_note.strip() if payload.change_note else None,
            created_by_user_id=context.user_id,
        )
        self._db.add(ver)
        self._db.flush()

        self._audit.record(
            context=context,
            action="billing.tax_policy_version.created",
            entity_type="tax_policy_version",
            entity_id=ver.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"tax_policy_id": str(policy.id), "version_number": next_ver},
        )
        dto = self._to_policy_dto(policy)
        self._db.commit()
        return dto

    def resolve_active_version(
        self, *, organization_id: uuid.UUID, branch_id: uuid.UUID, at_time: datetime
    ) -> tuple[TaxPolicy, TaxPolicyVersion] | None:
        policy = self._db.execute(
            select(TaxPolicy)
            .where(
                TaxPolicy.organization_id == organization_id,
                TaxPolicy.branch_id == branch_id,
                TaxPolicy.is_active.is_(True),
            )
            .order_by(TaxPolicy.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        if policy is None:
            return None
        ver = self._db.execute(
            select(TaxPolicyVersion)
            .where(
                TaxPolicyVersion.tax_policy_id == policy.id,
                TaxPolicyVersion.effective_from <= at_time,
                (
                    TaxPolicyVersion.effective_until.is_(None)
                    | (TaxPolicyVersion.effective_until > at_time)
                ),
            )
            .order_by(
                TaxPolicyVersion.effective_from.desc(),
                TaxPolicyVersion.version_number.desc(),
            )
            .limit(1)
        ).scalar_one_or_none()
        if ver is None:
            return None
        return policy, ver


class LedgerService:
    """Append-only double-entry balanced financial ledger poster."""

    def __init__(self, session: Session) -> None:
        self._db = session

    def post_balanced_group(
        self,
        *,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        entry_type: str,
        currency_code: str,
        idempotency_prefix: str,
        lines: list[tuple[str, Decimal, Decimal, str]],  # (account, debit, credit, desc)
        actor_type: str,
        actor_id: str | None,
        bill_id: uuid.UUID | None = None,
        payment_transaction_id: uuid.UUID | None = None,
        refund_id: uuid.UUID | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> uuid.UUID | None:
        non_zero = [
            (acct, round_money(dr), round_money(cr), desc)
            for acct, dr, cr, desc in lines
            if round_money(dr) > Decimal("0.00") or round_money(cr) > Decimal("0.00")
        ]
        if not non_zero:
            return None

        total_dr = sum((dr for _, dr, _, _ in non_zero), Decimal("0.00"))
        total_cr = sum((cr for _, _, cr, _ in non_zero), Decimal("0.00"))
        if total_dr != total_cr:
            raise AppError(
                code="unbalanced_ledger_entry",
                message=(
                    f"Ledger entry group '{idempotency_prefix}' is unbalanced: "
                    f"debit={total_dr} credit={total_cr}."
                ),
                status_code=500,
            )

        group_id = uuid.uuid4()
        meta = metadata or {}
        for idx, (acct, dr, cr, desc) in enumerate(non_zero):
            entry = FinancialLedgerEntry(
                organization_id=organization_id,
                branch_id=branch_id,
                entry_group_id=group_id,
                idempotency_key=f"{idempotency_prefix}:{idx}",
                bill_id=bill_id,
                payment_transaction_id=payment_transaction_id,
                refund_id=refund_id,
                entry_type=entry_type,
                account_code=acct,
                currency_code=currency_code,
                debit_amount=dr,
                credit_amount=cr,
                description=desc[:300],
                actor_type=actor_type,
                actor_id=actor_id,
                entry_metadata=meta,
            )
            self._db.add(entry)
        self._db.flush()
        return group_id


def issue_receipt(
    db: Session,
    *,
    bill: Bill,
    receipt_type: str,
    payment_transaction_id: uuid.UUID | None,
    guest_session_id: uuid.UUID | None,
    payment_summary: dict[str, Any],
    supersedes_receipt_id: uuid.UUID | None = None,
) -> Receipt:
    """Create an immutable append-only receipt snapshot after verified payment or refund."""
    rcpt_num = _next_receipt_number(db, bill.organization_id, bill.branch_id)
    lines = list(
        db.execute(
            select(BillLineItem)
            .where(BillLineItem.bill_id == bill.id)
            .order_by(BillLineItem.created_at.asc())
        )
        .scalars()
        .all()
    )
    snapshot = {
        "receipt_number": rcpt_num,
        "receipt_type": receipt_type,
        "bill_number": bill.bill_number,
        "bill_ref": bill.bill_ref,
        "venue_name": bill.venue_name_snapshot,
        "branch_name": bill.branch_name_snapshot,
        "branch_address": bill.branch_address_snapshot,
        "tax_registration": bill.tax_registration_snapshot,
        "currency_code": bill.currency_code,
        "subtotal_amount": money_str(bill.subtotal_amount),
        "discount_amount": money_str(bill.discount_amount),
        "taxable_amount": money_str(bill.taxable_amount),
        "tax_amount": money_str(bill.tax_amount),
        "tax_breakdown": list(bill.tax_breakdown_json),
        "service_charge_enabled": bill.service_charge_enabled,
        "service_charge_label": bill.service_charge_label,
        "service_charge_amount": money_str(bill.service_charge_amount),
        "tip_amount": money_str(bill.tip_amount),
        "grand_total_amount": money_str(bill.grand_total_amount),
        "paid_amount": money_str(bill.paid_amount),
        "refunded_amount": money_str(bill.refunded_amount),
        "outstanding_amount": money_str(bill.outstanding_amount),
        "payment": payment_summary,
        "items": [
            {
                "name": ln.item_name_snapshot,
                "variant": ln.variant_name_snapshot,
                "quantity_billed": ln.quantity_billed,
                "unit_price": money_str(ln.unit_price),
                "discount_amount": money_str(ln.discount_amount),
                "tax_amount": money_str(ln.tax_amount),
                "line_total": money_str(ln.line_total),
            }
            for ln in lines
            if ln.quantity_billed > 0
        ],
    }
    rcpt = Receipt(
        organization_id=bill.organization_id,
        branch_id=bill.branch_id,
        bill_id=bill.id,
        payment_transaction_id=payment_transaction_id,
        guest_session_id=guest_session_id,
        receipt_number=rcpt_num,
        receipt_ref=secrets.token_urlsafe(18),
        receipt_type=receipt_type,
        supersedes_receipt_id=supersedes_receipt_id,
        snapshot_json=snapshot,
    )
    db.add(rcpt)
    db.flush()
    return rcpt


def to_receipt_dto(r: Receipt) -> ReceiptResponse:
    return ReceiptResponse(
        id=r.id,
        receipt_number=r.receipt_number,
        receipt_ref=r.receipt_ref,
        bill_id=r.bill_id,
        payment_transaction_id=r.payment_transaction_id,
        receipt_type=r.receipt_type,
        snapshot_json=dict(r.snapshot_json),
        issued_at=r.issued_at,
    )


class BillingService:
    """Bill generation, recalculation, finalization, discounts, splits, and voiding."""

    def __init__(self, session: Session) -> None:
        self._db = session
        self._audit = AuditService(session)
        self._tax = TaxPolicyService(session)
        self._ledger = LedgerService(session)

    def _bill_to_dto(self, bill: Bill) -> BillResponse:
        order_ids = list(
            self._db.execute(
                select(BillOrder.order_id).where(BillOrder.bill_id == bill.id)
            )
            .scalars()
            .all()
        )
        lines = list(
            self._db.execute(
                select(BillLineItem)
                .where(BillLineItem.bill_id == bill.id)
                .order_by(BillLineItem.created_at.asc())
            )
            .scalars()
            .all()
        )
        adjs = list(
            self._db.execute(
                select(BillAdjustment)
                .where(BillAdjustment.bill_id == bill.id)
                .order_by(BillAdjustment.created_at.asc())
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
        tip_suggestions = list(
            bill.tax_policy_snapshot.get("tip_suggestions_percent", ["5", "10", "15"])
        )
        return BillResponse(
            id=bill.id,
            bill_number=bill.bill_number,
            bill_ref=bill.bill_ref,
            bill_scope=bill.bill_scope,
            status=bill.status,
            table_id=bill.table_id,
            guest_session_id=bill.guest_session_id,
            order_ids=order_ids,
            venue_name_snapshot=bill.venue_name_snapshot,
            branch_name_snapshot=bill.branch_name_snapshot,
            branch_address_snapshot=bill.branch_address_snapshot,
            tax_registration_snapshot=bill.tax_registration_snapshot,
            currency_code=bill.currency_code,
            tax_configured=bill.tax_configured,
            tax_policy_version_id=bill.tax_policy_version_id,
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
            rounding_adjustment=money_str(bill.rounding_adjustment),
            grand_total_amount=money_str(bill.grand_total_amount),
            paid_amount=money_str(bill.paid_amount),
            refunded_amount=money_str(bill.refunded_amount),
            outstanding_amount=money_str(bill.outstanding_amount),
            tip_suggestions_percent=tip_suggestions,
            version=bill.version,
            finalized_at=bill.finalized_at,
            paid_at=bill.paid_at,
            voided_at=bill.voided_at,
            void_reason=bill.void_reason,
            created_at=bill.created_at,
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
            adjustments=[
                BillAdjustmentResponse(
                    id=a.id,
                    adjustment_type=a.adjustment_type,
                    scope=a.scope,
                    bill_line_item_id=a.bill_line_item_id,
                    calc_mode=a.calc_mode,
                    input_value=f"{a.input_value}",
                    computed_amount=money_str(a.computed_amount),
                    before_total=money_str(a.before_total),
                    after_total=money_str(a.after_total),
                    reason=a.reason,
                    created_at=a.created_at,
                )
                for a in adjs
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
                for s in splits
            ],
        )

    def _compute_and_apply_totals(
        self,
        *,
        bill: Bill,
        lines: list[BillLineItem],
        policy_pair: tuple[TaxPolicy, TaxPolicyVersion] | None,
    ) -> None:
        # Read applied discounts from append-only bill_adjustments.
        adjs = list(
            self._db.execute(
                select(BillAdjustment)
                .where(BillAdjustment.bill_id == bill.id)
                .order_by(BillAdjustment.created_at.asc())
            )
            .scalars()
            .all()
        )
        item_disc_map: dict[uuid.UUID, Decimal] = {}
        bill_disc = Decimal("0.00")
        svc_override_enabled: bool | None = None
        for a in adjs:
            if a.adjustment_type == "item_discount" and a.bill_line_item_id is not None:
                item_disc_map[a.bill_line_item_id] = (
                    item_disc_map.get(a.bill_line_item_id, Decimal("0.00")) + a.computed_amount
                )
            elif a.adjustment_type in {"bill_discount", "manual_adjustment"}:
                bill_disc += a.computed_amount
            elif a.adjustment_type == "service_charge_override":
                svc_override_enabled = a.computed_amount > Decimal("0.00")

        tax_inputs = [
            LineTaxInput(
                line_key=str(ln.id),
                line_subtotal=ln.unit_price * Decimal(ln.quantity_billed),
                item_discount=item_disc_map.get(ln.id, Decimal("0.00")),
                tax_category_code=ln.tax_category_code,
            )
            for ln in lines
        ]

        if policy_pair is not None:
            policy, ver = policy_pair
            svc_enabled = (
                ver.service_charge_enabled
                if svc_override_enabled is None
                else svc_override_enabled
            )
            calc = calculate_bill_taxes(
                lines=tax_inputs,
                bill_discount=bill_disc,
                tax_configured=True,
                pricing_mode=policy.pricing_mode,
                rounding_mode=policy.rounding_mode,
                default_components_raw=list(ver.components_json),
                category_overrides_raw=dict(ver.category_overrides_json),
                service_charge_enabled=svc_enabled,
                service_charge_label=ver.service_charge_label,
                service_charge_percent=ver.service_charge_percent,
            )
            bill.tax_configured = True
            bill.tax_policy_version_id = ver.id
            bill.pricing_mode_snapshot = policy.pricing_mode
            bill.tax_registration_snapshot = policy.tax_registration_number
            bill.tax_policy_snapshot = {
                "policy_id": str(policy.id),
                "policy_name": policy.name,
                "jurisdiction_code": policy.jurisdiction_code,
                "version_number": ver.version_number,
                "pricing_mode": policy.pricing_mode,
                "rounding_mode": policy.rounding_mode,
                "components": list(ver.components_json),
                "service_charge_enabled": svc_enabled,
                "service_charge_label": ver.service_charge_label,
                "service_charge_percent": f"{ver.service_charge_percent}",
                "tip_suggestions_percent": list(ver.tip_suggestions_percent_json),
                "tip_allocation_policy": ver.tip_allocation_policy,
            }
        else:
            calc = calculate_bill_taxes(
                lines=tax_inputs,
                bill_discount=bill_disc,
                tax_configured=False,
            )
            bill.tax_configured = False
            bill.tax_policy_version_id = None
            bill.pricing_mode_snapshot = "exclusive"
            bill.tax_policy_snapshot = {
                "tax_configured": False,
                "tip_suggestions_percent": ["5", "10", "15"],
                "tip_allocation_policy": "staff_pool_record_only",
            }

        res_by_key = {lr.line_key: lr for lr in calc.lines}
        for ln in lines:
            lr = res_by_key[str(ln.id)]
            ln.line_subtotal = lr.line_subtotal
            ln.discount_amount = lr.discount_amount
            ln.taxable_amount = lr.taxable_amount
            ln.tax_amount = lr.tax_amount
            ln.tax_components_json = lr.components
            ln.line_total = lr.line_total

        bill.subtotal_amount = calc.subtotal_amount
        bill.discount_amount = calc.discount_amount
        bill.taxable_amount = calc.taxable_amount
        bill.tax_amount = calc.tax_amount
        bill.tax_breakdown_json = calc.tax_breakdown
        bill.service_charge_enabled = calc.service_charge_enabled
        bill.service_charge_label = calc.service_charge_label
        bill.service_charge_amount = calc.service_charge_amount
        bill.rounding_adjustment = calc.rounding_adjustment
        bill.grand_total_amount = calc.grand_total_before_tip
        bill.outstanding_amount = max(bill.grand_total_amount - bill.paid_amount, Decimal("0.00"))
        self._db.flush()

    def _populate_lines_from_orders(self, *, bill: Bill, orders: list[Order]) -> list[BillLineItem]:
        order_ids = [o.id for o in orders]
        order_items = list(
            self._db.execute(
                select(OrderItem)
                .where(OrderItem.order_id.in_(order_ids))
                .order_by(OrderItem.created_at.asc())
            )
            .scalars()
            .all()
        )
        menu_item_ids = {oi.menu_item_id for oi in order_items if oi.menu_item_id is not None}
        tax_ref_map: dict[uuid.UUID, str | None] = {}
        if menu_item_ids:
            for mi_id, tax_ref in self._db.execute(
                select(MenuItem.id, MenuItem.tax_reference_code).where(
                    MenuItem.id.in_(menu_item_ids)
                )
            ).all():
                tax_ref_map[mi_id] = tax_ref

        order_map = {o.id: o for o in orders}
        created: list[BillLineItem] = []
        for oi in order_items:
            o = order_map[oi.order_id]
            billable_qty = max(
                oi.quantity_ordered - oi.quantity_cancelled - oi.quantity_post_dispatch_cancelled,
                0,
            )
            tax_code = tax_ref_map.get(oi.menu_item_id) if oi.menu_item_id else None
            li = BillLineItem(
                organization_id=bill.organization_id,
                branch_id=bill.branch_id,
                bill_id=bill.id,
                order_id=o.id,
                order_item_id=oi.id,
                guest_session_id=o.guest_session_id,
                order_number_snapshot=o.order_number,
                item_name_snapshot=oi.item_name_snapshot,
                variant_name_snapshot=oi.variant_name_snapshot,
                modifier_snapshots=list(oi.modifier_snapshots),
                tax_category_code=tax_code.strip().upper() if tax_code else None,
                unit_price=oi.unit_price,
                quantity_ordered_snapshot=oi.quantity_ordered,
                quantity_cancelled_pre_dispatch=oi.quantity_cancelled,
                quantity_post_dispatch_cancelled=oi.quantity_post_dispatch_cancelled,
                quantity_billed=billable_qty,
                line_subtotal=oi.unit_price * Decimal(billable_qty),
                line_total=oi.unit_price * Decimal(billable_qty),
            )
            self._db.add(li)
            created.append(li)
        self._db.flush()
        return created

    def list_bills(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        status_filter: str | None = None,
    ) -> list[BillResponse]:
        apply_tenant_context(self._db, context)
        stmt = select(Bill).where(
            Bill.organization_id == organization_id,
            Bill.branch_id == branch_id,
        )
        if status_filter:
            stmt = stmt.where(Bill.status == status_filter)
        rows = list(self._db.execute(stmt.order_by(Bill.created_at.desc())).scalars().all())
        return [self._bill_to_dto(b) for b in rows]

    def get_bill(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        bill_id: uuid.UUID,
    ) -> BillResponse:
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
        return self._bill_to_dto(bill)

    def generate_bill(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        payload: BillGenerateRequest,
    ) -> BillResponse:
        apply_tenant_context(self._db, context)

        # Idempotent retry check
        existing = self._db.execute(
            select(Bill).where(
                Bill.organization_id == organization_id,
                Bill.branch_id == branch_id,
                Bill.idempotency_key == payload.idempotency_key,
            )
        ).scalar_one_or_none()
        if existing is not None:
            return self._bill_to_dto(existing)

        unique_ids = list(dict.fromkeys(payload.order_ids))
        orders = list(
            self._db.execute(
                select(Order)
                .where(
                    Order.id.in_(unique_ids),
                    Order.organization_id == organization_id,
                    Order.branch_id == branch_id,
                )
                .with_for_update()
            )
            .scalars()
            .all()
        )
        if len(orders) != len(unique_ids):
            raise NotFoundError("One or more orders were not found in this branch.")

        for o in orders:
            if o.status == "awaiting_confirmation":
                raise ConflictError(
                    f"Order {o.order_number} is still awaiting customer confirmation."
                )
            if o.status == "cancelled":
                raise ConflictError(f"Order {o.order_number} is completely cancelled.")

        if payload.bill_scope == "single_order" and len(orders) != 1:
            raise AppError(
                code="invalid_bill_scope",
                message="single_order bill scope requires exactly 1 order.",
                status_code=422,
            )

        table_ids = {o.table_id for o in orders}
        session_ids = {o.guest_session_id for o in orders}
        if payload.bill_scope == "guest_session" and len(session_ids) != 1:
            raise AppError(
                code="invalid_bill_scope",
                message="guest_session bill scope cannot combine different guest sessions.",
                status_code=422,
            )
        if payload.bill_scope == "table_consolidated" and (
            len(table_ids) != 1 or None in table_ids
        ):
            raise AppError(
                code="invalid_bill_scope",
                message="table_consolidated bill requires orders from the same dining table.",
                status_code=422,
            )

        # Prevent duplicate active billing for any selected order
        dup = self._db.execute(
            select(BillOrder).where(
                BillOrder.order_id.in_(unique_ids),
                BillOrder.is_active.is_(True),
            )
        ).scalar_one_or_none()
        if dup is not None:
            raise ConflictError(
                "One or more selected orders are already attached to an active bill."
            )

        branch = self._db.get(Branch, branch_id)
        assert branch is not None
        brand = self._db.get(Brand, branch.brand_id)
        venue_name = brand.public_display_name if brand else branch.name
        address_parts = [
            branch.address_line_1,
            branch.city,
            branch.state_region,
            branch.postal_code,
        ]
        bill_num = _next_bill_number(self._db, organization_id, branch_id)
        now = db_utc_now(self._db)

        bill = Bill(
            organization_id=organization_id,
            branch_id=branch_id,
            table_id=next(iter(table_ids)) if len(table_ids) == 1 else None,
            guest_session_id=next(iter(session_ids)) if len(session_ids) == 1 else None,
            bill_number=bill_num,
            bill_ref=secrets.token_urlsafe(18),
            idempotency_key=payload.idempotency_key,
            bill_scope=payload.bill_scope,
            status="draft",
            venue_name_snapshot=venue_name,
            branch_name_snapshot=branch.name,
            branch_address_snapshot=", ".join(p for p in address_parts if p),
            currency_code=branch.currency_code,
            created_by_user_id=context.user_id,
        )
        self._db.add(bill)
        self._db.flush()

        for o in orders:
            self._db.add(
                BillOrder(
                    organization_id=organization_id,
                    branch_id=branch_id,
                    bill_id=bill.id,
                    order_id=o.id,
                    is_active=True,
                )
            )
        self._db.flush()

        lines = self._populate_lines_from_orders(bill=bill, orders=orders)
        policy_pair = self._tax.resolve_active_version(
            organization_id=organization_id, branch_id=branch_id, at_time=now
        )
        self._compute_and_apply_totals(bill=bill, lines=lines, policy_pair=policy_pair)

        self._audit.record(
            context=context,
            action="billing.bill.generated",
            entity_type="bill",
            entity_id=bill.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={
                "bill_number": bill.bill_number,
                "bill_scope": bill.bill_scope,
                "order_count": len(orders),
                "grand_total": money_str(bill.grand_total_amount),
            },
        )
        dto = self._bill_to_dto(bill)
        self._db.commit()
        return dto

    def recalculate_bill(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        bill_id: uuid.UUID,
    ) -> BillResponse:
        apply_tenant_context(self._db, context)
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
        if bill.status != "draft":
            raise ConflictError("Only draft bills can be recalculated.")

        lines = list(
            self._db.execute(
                select(BillLineItem).where(BillLineItem.bill_id == bill.id)
            )
            .scalars()
            .all()
        )
        # Refresh quantities from live order_items (excluding cancelled & post-dispatch cancelled)
        oi_ids = [ln.order_item_id for ln in lines]
        oi_map = {
            oi.id: oi
            for oi in self._db.execute(select(OrderItem).where(OrderItem.id.in_(oi_ids)))
            .scalars()
            .all()
        }
        for ln in lines:
            oi = oi_map.get(ln.order_item_id)
            if oi is not None:
                ln.quantity_cancelled_pre_dispatch = oi.quantity_cancelled
                ln.quantity_post_dispatch_cancelled = oi.quantity_post_dispatch_cancelled
                ln.quantity_billed = max(
                    oi.quantity_ordered
                    - oi.quantity_cancelled
                    - oi.quantity_post_dispatch_cancelled,
                    0,
                )

        policy_pair = self._tax.resolve_active_version(
            organization_id=organization_id,
            branch_id=branch_id,
            at_time=db_utc_now(self._db),
        )
        self._compute_and_apply_totals(bill=bill, lines=lines, policy_pair=policy_pair)
        bill.version += 1
        dto = self._bill_to_dto(bill)
        self._db.commit()
        return dto

    def add_adjustment(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        bill_id: uuid.UUID,
        payload: BillAdjustmentCreateRequest,
    ) -> BillResponse:
        apply_tenant_context(self._db, context)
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
        if bill.status != "draft":
            raise ConflictError("Adjustments can only be applied to draft bills.")

        lines = list(
            self._db.execute(
                select(BillLineItem).where(BillLineItem.bill_id == bill.id)
            )
            .scalars()
            .all()
        )
        val = to_decimal(payload.input_value, field_name="input_value")
        if val < Decimal("0"):
            raise AppError(
                code="invalid_adjustment",
                message="Adjustment value must be non-negative.",
                status_code=422,
            )
        if payload.calc_mode == "percent" and val > Decimal("100"):
            raise AppError(
                code="invalid_adjustment",
                message="Percentage discount cannot exceed 100%.",
                status_code=422,
            )

        before_total = bill.grand_total_amount
        computed = Decimal("0.00")
        target_line_id: uuid.UUID | None = None

        if payload.adjustment_type == "item_discount":
            if payload.bill_line_item_id is None:
                raise AppError(
                    code="line_item_required",
                    message="item_discount requires bill_line_item_id.",
                    status_code=422,
                )
            line = next((ln for ln in lines if ln.id == payload.bill_line_item_id), None)
            if line is None:
                raise NotFoundError("Bill line item not found on this bill.")
            target_line_id = line.id
            line_base = max(line.line_subtotal - line.discount_amount, Decimal("0.00"))
            computed = (
                round_money((line.line_subtotal * val) / Decimal("100"))
                if payload.calc_mode == "percent"
                else round_money(val)
            )
            if computed > line_base:
                raise AppError(
                    code="discount_exceeds_line",
                    message="Discount cannot exceed remaining line amount.",
                    status_code=422,
                )
        elif payload.adjustment_type in {"bill_discount", "manual_adjustment"}:
            net_base = max(bill.subtotal_amount - bill.discount_amount, Decimal("0.00"))
            computed = (
                round_money((bill.subtotal_amount * val) / Decimal("100"))
                if payload.calc_mode == "percent"
                else round_money(val)
            )
            if computed > net_base:
                raise AppError(
                    code="discount_exceeds_bill",
                    message="Discount cannot exceed the remaining billable subtotal.",
                    status_code=422,
                )
        else:
            # service_charge_override: 0 disables, >0 enables policy service charge
            computed = round_money(val)

        adj = BillAdjustment(
            organization_id=organization_id,
            branch_id=branch_id,
            bill_id=bill.id,
            bill_line_item_id=target_line_id,
            adjustment_type=payload.adjustment_type,
            scope="item" if target_line_id else "bill",
            calc_mode=payload.calc_mode,
            input_value=val.quantize(Decimal("0.0001")),
            computed_amount=computed,
            before_total=before_total,
            after_total=before_total,
            reason=payload.reason.strip(),
            actor_user_id=context.user_id,
        )
        self._db.add(adj)
        self._db.flush()

        # Recompute totals with the persisted policy version (or current active version).
        policy_pair = self._tax.resolve_active_version(
            organization_id=organization_id,
            branch_id=branch_id,
            at_time=db_utc_now(self._db),
        )
        self._compute_and_apply_totals(bill=bill, lines=lines, policy_pair=policy_pair)
        # Keep after_total honest by reading computed grand total (adj table is append-only).
        # Note: insert was flushed before recompute, so we record final audit metadata too.
        bill.version += 1

        self._audit.record(
            context=context,
            action="billing.adjustment.applied",
            entity_type="bill_adjustment",
            entity_id=adj.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={
                "bill_id": str(bill.id),
                "adjustment_type": adj.adjustment_type,
                "computed_amount": money_str(computed),
                "before_total": money_str(before_total),
                "after_total": money_str(bill.grand_total_amount),
                "reason": adj.reason,
            },
        )
        dto = self._bill_to_dto(bill)
        self._db.commit()
        return dto

    def finalize_bill(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        bill_id: uuid.UUID,
    ) -> BillResponse:
        apply_tenant_context(self._db, context)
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
        if bill.status == "finalized":
            return self._bill_to_dto(bill)
        if bill.status != "draft":
            raise ConflictError(f"Cannot finalize a bill in status '{bill.status}'.")

        lines = list(
            self._db.execute(
                select(BillLineItem).where(BillLineItem.bill_id == bill.id)
            )
            .scalars()
            .all()
        )
        now = db_utc_now(self._db)
        policy_pair = self._tax.resolve_active_version(
            organization_id=organization_id, branch_id=branch_id, at_time=now
        )
        self._compute_and_apply_totals(bill=bill, lines=lines, policy_pair=policy_pair)

        bill.status = "finalized"
        bill.finalized_at = now
        bill.finalized_by_user_id = context.user_id
        bill.outstanding_amount = max(bill.grand_total_amount - bill.paid_amount, Decimal("0.00"))
        bill.version += 1

        # Post balanced double-entry ledger recognition for the finalized bill:
        #   DR asset:accounts_receivable (grand_total)
        #   DR contra:discounts (discount_amount)
        #   CR revenue:food_beverage (subtotal net of inclusive tax)
        #   CR liability:tax_payable (tax_amount)
        #   CR revenue:service_charge (service_charge_amount)
        food_revenue = bill.taxable_amount + bill.discount_amount
        ledger_lines: list[tuple[str, Decimal, Decimal, str]] = [
            (
                "asset:accounts_receivable",
                bill.grand_total_amount,
                Decimal("0.00"),
                f"Receivable for {bill.bill_number}",
            ),
            (
                "contra:discounts",
                bill.discount_amount,
                Decimal("0.00"),
                f"Discounts applied on {bill.bill_number}",
            ),
            (
                "revenue:food_beverage",
                Decimal("0.00"),
                food_revenue,
                f"Food & beverage billed on {bill.bill_number}",
            ),
            (
                "liability:tax_payable",
                Decimal("0.00"),
                bill.tax_amount,
                f"Taxes payable on {bill.bill_number}",
            ),
            (
                "revenue:service_charge",
                Decimal("0.00"),
                bill.service_charge_amount,
                f"Service charge on {bill.bill_number}",
            ),
        ]
        self._ledger.post_balanced_group(
            organization_id=organization_id,
            branch_id=branch_id,
            entry_type="bill_finalized",
            currency_code=bill.currency_code,
            idempotency_prefix=f"bill_finalized:{bill.id}",
            lines=ledger_lines,
            actor_type=context.actor_type,
            actor_id=str(context.user_id) if context.user_id else context.actor_id,
            bill_id=bill.id,
            metadata={"tax_breakdown": list(bill.tax_breakdown_json)},
        )

        self._audit.record(
            context=context,
            action="billing.bill.finalized",
            entity_type="bill",
            entity_id=bill.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={
                "bill_number": bill.bill_number,
                "grand_total": money_str(bill.grand_total_amount),
                "tax_amount": money_str(bill.tax_amount),
                "tax_policy_version_id": (
                    str(bill.tax_policy_version_id) if bill.tax_policy_version_id else None
                ),
            },
        )
        dto = self._bill_to_dto(bill)
        self._db.commit()
        return dto

    def void_bill(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        bill_id: uuid.UUID,
        reason: str,
    ) -> BillResponse:
        apply_tenant_context(self._db, context)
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
        if bill.status == "voided":
            return self._bill_to_dto(bill)
        if bill.paid_amount > Decimal("0.00"):
            raise ConflictError(
                "Cannot void a bill with verified payments. Issue a refund instead."
            )

        was_finalized = bill.status == "finalized"
        bill.status = "voided"
        bill.voided_at = db_utc_now(self._db)
        bill.void_reason = reason.strip()
        bill.outstanding_amount = Decimal("0.00")
        bill.version += 1

        # Release orders so a corrected bill can be generated.
        links = list(
            self._db.execute(select(BillOrder).where(BillOrder.bill_id == bill.id))
            .scalars()
            .all()
        )
        for lk in links:
            lk.is_active = False

        if was_finalized and bill.grand_total_amount > Decimal("0.00"):
            food_revenue = bill.taxable_amount + bill.discount_amount
            self._ledger.post_balanced_group(
                organization_id=organization_id,
                branch_id=branch_id,
                entry_type="adjustment",
                currency_code=bill.currency_code,
                idempotency_prefix=f"bill_void:{bill.id}",
                lines=[
                    (
                        "revenue:food_beverage",
                        food_revenue,
                        Decimal("0.00"),
                        f"Reversal for voided {bill.bill_number}",
                    ),
                    (
                        "liability:tax_payable",
                        bill.tax_amount,
                        Decimal("0.00"),
                        f"Tax reversal for voided {bill.bill_number}",
                    ),
                    (
                        "revenue:service_charge",
                        bill.service_charge_amount,
                        Decimal("0.00"),
                        f"Service charge reversal for voided {bill.bill_number}",
                    ),
                    (
                        "asset:accounts_receivable",
                        Decimal("0.00"),
                        bill.grand_total_amount,
                        f"AR reversal for voided {bill.bill_number}",
                    ),
                    (
                        "contra:discounts",
                        Decimal("0.00"),
                        bill.discount_amount,
                        f"Discount reversal for voided {bill.bill_number}",
                    ),
                ],
                actor_type=context.actor_type,
                actor_id=str(context.user_id) if context.user_id else context.actor_id,
                bill_id=bill.id,
                metadata={"reason": bill.void_reason},
            )

        self._audit.record(
            context=context,
            action="billing.bill.voided",
            entity_type="bill",
            entity_id=bill.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"bill_number": bill.bill_number, "reason": bill.void_reason},
        )
        dto = self._bill_to_dto(bill)
        self._db.commit()
        return dto

    def create_splits(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        bill_id: uuid.UUID,
        payload: BillSplitCreateRequest,
    ) -> BillResponse:
        apply_tenant_context(self._db, context)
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
        if bill.status not in {"draft", "finalized"}:
            raise ConflictError("Splits can only be configured before any payment is applied.")
        if bill.paid_amount > Decimal("0.00"):
            raise ConflictError("Cannot replace splits after partial payment has been recorded.")

        # Cancel any prior pending splits cleanly (keep auditability)
        prior = list(
            self._db.execute(select(BillSplit).where(BillSplit.bill_id == bill.id))
            .scalars()
            .all()
        )
        for sp in prior:
            if sp.paid_amount > Decimal("0.00"):
                raise ConflictError("Cannot modify a split that already has payments.")
            self._db.delete(sp)
        self._db.flush()

        target_total = bill.grand_total_amount
        created_specs: list[tuple[str, Decimal, uuid.UUID | None, list[dict[str, Any]]]] = []

        if payload.split_mode == "equal":
            if not payload.equal_parts:
                raise AppError(
                    code="equal_parts_required",
                    message="equal_parts is required for equal split.",
                    status_code=422,
                )
            shares = split_amount_equally(target_total, payload.equal_parts)
            for idx, amt in enumerate(shares):
                created_specs.append((f"Share {idx + 1}", amt, None, []))
        elif payload.split_mode == "custom":
            if not payload.custom_splits or len(payload.custom_splits) < 2:
                raise AppError(
                    code="custom_splits_required",
                    message="custom split requires at least 2 entries.",
                    status_code=422,
                )
            running = Decimal("0.00")
            for cs in payload.custom_splits:
                amt = round_money(to_decimal(cs.amount, field_name="amount"))
                if amt <= Decimal("0.00"):
                    raise AppError(
                        code="invalid_split_amount",
                        message="Custom split amounts must be positive.",
                        status_code=422,
                    )
                running += amt
                created_specs.append((cs.label.strip(), amt, cs.guest_session_id, []))
            if running != target_total:
                raise AppError(
                    code="split_sum_mismatch",
                    message=(
                        f"Custom split amounts ({running}) must equal bill total ({target_total})."
                    ),
                    status_code=422,
                )
        else:
            # item or quantity split: allocate line totals + proportional share of service charge
            if not payload.item_splits or len(payload.item_splits) < 2:
                raise AppError(
                    code="item_splits_required",
                    message="Item/quantity split requires at least 2 split groups.",
                    status_code=422,
                )
            lines = {
                ln.id: ln
                for ln in self._db.execute(
                    select(BillLineItem).where(BillLineItem.bill_id == bill.id)
                )
                .scalars()
                .all()
            }
            assigned_qty: dict[uuid.UUID, int] = {}
            raw_amounts: list[Decimal] = []
            group_items_meta: list[list[dict[str, Any]]] = []
            for grp in payload.item_splits:
                grp_total = Decimal("0.00")
                meta_list: list[dict[str, Any]] = []
                for entry in grp.items:
                    ln = lines.get(entry.bill_line_item_id)
                    if ln is None:
                        raise NotFoundError("Line item in split does not belong to this bill.")
                    new_assigned = assigned_qty.get(ln.id, 0) + entry.quantity
                    if new_assigned > ln.quantity_billed:
                        raise AppError(
                            code="split_quantity_exceeded",
                            message=(
                                f"Allocated quantity for '{ln.item_name_snapshot}' exceeds "
                                f"billable quantity ({ln.quantity_billed})."
                            ),
                            status_code=422,
                        )
                    assigned_qty[ln.id] = new_assigned
                    per_unit_total = (
                        ln.line_total / Decimal(ln.quantity_billed)
                        if ln.quantity_billed > 0
                        else Decimal("0.00")
                    )
                    slice_amt = round_money(per_unit_total * Decimal(entry.quantity))
                    grp_total += slice_amt
                    meta_list.append(
                        {
                            "bill_line_item_id": str(ln.id),
                            "name": ln.item_name_snapshot,
                            "quantity": entry.quantity,
                            "amount": money_str(slice_amt),
                        }
                    )
                raw_amounts.append(grp_total)
                group_items_meta.append(meta_list)

            # Verify every billable quantity was assigned.
            for ln in lines.values():
                if ln.quantity_billed > 0 and assigned_qty.get(ln.id, 0) != ln.quantity_billed:
                    raise AppError(
                        code="split_incomplete",
                        message=(
                            f"All billable units of '{ln.item_name_snapshot}' must be assigned."
                        ),
                        status_code=422,
                    )

            # Distribute rounding remainder + service charge deterministically to last group.
            diff = target_total - sum(raw_amounts, Decimal("0.00"))
            raw_amounts[-1] = round_money(raw_amounts[-1] + diff)
            for idx, grp in enumerate(payload.item_splits):
                created_specs.append(
                    (
                        grp.label.strip(),
                        raw_amounts[idx],
                        grp.guest_session_id,
                        group_items_meta[idx],
                    )
                )

        for idx, (label, amt, guest_sid, items_meta) in enumerate(created_specs):
            self._db.add(
                BillSplit(
                    organization_id=organization_id,
                    branch_id=branch_id,
                    bill_id=bill.id,
                    guest_session_id=guest_sid,
                    split_mode=payload.split_mode,
                    split_index=idx,
                    label=label,
                    allocated_amount=amt,
                    items_json=items_meta,
                    status="pending",
                )
            )
        bill.version += 1
        self._db.flush()

        self._audit.record(
            context=context,
            action="billing.splits.created",
            entity_type="bill",
            entity_id=bill.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"split_mode": payload.split_mode, "parts": len(created_specs)},
        )
        dto = self._bill_to_dto(bill)
        self._db.commit()
        return dto
