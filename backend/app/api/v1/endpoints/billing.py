"""WHITE billing, tax policy, split bills, payments, webhooks, refunds & reporting APIs."""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, Query, Request, status

from app.api.deps import (
    get_app_settings,
    get_authorization_service,
    get_billing_service,
    get_current_session,
    get_payment_provider,
    get_payment_service,
    get_rate_limiter,
    get_tax_policy_service,
)
from app.core.config import Settings
from app.core.exceptions import ForbiddenError
from app.core.logging import request_id_ctx
from app.core.rate_limit import PUBLIC_BILLING_RATE_LIMITS, RateLimiter
from app.core.security import (
    CSRF_HEADER_NAME,
    GUEST_CSRF_COOKIE,
    GUEST_SESSION_COOKIE,
    constant_time_equals,
)
from app.schemas.billing import (
    BillAdjustmentCreateRequest,
    BillGenerateRequest,
    BillResponse,
    BillSplitCreateRequest,
    BillVoidRequest,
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
    SandboxWebhookSimulateRequest,
    TaxCategoryCreateRequest,
    TaxCategoryResponse,
    TaxPolicyCreateRequest,
    TaxPolicyResponse,
    TaxPolicyVersionCreateRequest,
)
from app.services.auth import AuthenticatedSession
from app.services.authorization import AuthorizationService
from app.services.billing import BillingService, TaxPolicyService
from app.services.payment_provider import PaymentProvider, SandboxPaymentProvider
from app.services.payments import PaymentService
from app.services.tax_engine import money_str

staff_router = APIRouter(
    prefix="/organizations/{organization_id}/branches/{branch_id}/billing",
    tags=["billing-staff"],
)
public_router = APIRouter(prefix="/public/billing", tags=["billing-public-guest"])
webhook_router = APIRouter(prefix="/payments", tags=["payments-webhooks"])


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


# --- Tax Categories & Versioned Tax Policies ---


@staff_router.get("/tax-categories", response_model=list[TaxCategoryResponse])
def list_tax_categories(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    tax_svc: TaxPolicyService = Depends(get_tax_policy_service),  # noqa: B008
) -> list[TaxCategoryResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.read",
        request_id=request_id_ctx.get(),
    )
    return tax_svc.list_categories(
        context=ctx, organization_id=organization_id, branch_id=branch_id
    )


@staff_router.post(
    "/tax-categories",
    response_model=TaxCategoryResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_tax_category(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: TaxCategoryCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    tax_svc: TaxPolicyService = Depends(get_tax_policy_service),  # noqa: B008
) -> TaxCategoryResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.tax.manage",
        request_id=request_id_ctx.get(),
    )
    return tax_svc.create_category(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        payload=payload,
    )


@staff_router.get("/tax-policies", response_model=list[TaxPolicyResponse])
def list_tax_policies(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    tax_svc: TaxPolicyService = Depends(get_tax_policy_service),  # noqa: B008
) -> list[TaxPolicyResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.read",
        request_id=request_id_ctx.get(),
    )
    return tax_svc.list_policies(
        context=ctx, organization_id=organization_id, branch_id=branch_id
    )


@staff_router.post(
    "/tax-policies",
    response_model=TaxPolicyResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_tax_policy(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: TaxPolicyCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    tax_svc: TaxPolicyService = Depends(get_tax_policy_service),  # noqa: B008
) -> TaxPolicyResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.tax.manage",
        request_id=request_id_ctx.get(),
    )
    return tax_svc.create_policy(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        payload=payload,
    )


@staff_router.post(
    "/tax-policies/{policy_id}/versions",
    response_model=TaxPolicyResponse,
    status_code=status.HTTP_201_CREATED,
)
def add_tax_policy_version(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    policy_id: uuid.UUID,
    payload: TaxPolicyVersionCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    tax_svc: TaxPolicyService = Depends(get_tax_policy_service),  # noqa: B008
) -> TaxPolicyResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.tax.manage",
        request_id=request_id_ctx.get(),
    )
    return tax_svc.add_policy_version(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        policy_id=policy_id,
        payload=payload,
    )


# --- Payment Provider Configuration ---


@staff_router.get("/provider", response_model=PaymentProviderConfigResponse)
def get_provider_config(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> PaymentProviderConfigResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.read",
        request_id=request_id_ctx.get(),
    )
    return pay_svc.get_provider_config(
        context=ctx, organization_id=organization_id, branch_id=branch_id
    )


@staff_router.put("/provider", response_model=PaymentProviderConfigResponse)
def update_provider_config(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: PaymentProviderConfigUpdateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> PaymentProviderConfigResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.provider.manage",
        request_id=request_id_ctx.get(),
    )
    return pay_svc.update_provider_config(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        payload=payload,
    )


# --- Bills, Adjustments & Splits ---


@staff_router.get("/bills", response_model=list[BillResponse])
def list_bills(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    status_filter: str | None = Query(default=None, alias="status"),
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    bill_svc: BillingService = Depends(get_billing_service),  # noqa: B008
) -> list[BillResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.read",
        request_id=request_id_ctx.get(),
    )
    return bill_svc.list_bills(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        status_filter=status_filter,
    )


@staff_router.post(
    "/bills", response_model=BillResponse, status_code=status.HTTP_201_CREATED
)
def generate_bill(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: BillGenerateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    bill_svc: BillingService = Depends(get_billing_service),  # noqa: B008
) -> BillResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.generate",
        request_id=request_id_ctx.get(),
    )
    return bill_svc.generate_bill(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        payload=payload,
    )


@staff_router.get("/bills/{bill_id}", response_model=BillResponse)
def get_bill(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    bill_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    bill_svc: BillingService = Depends(get_billing_service),  # noqa: B008
) -> BillResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.read",
        request_id=request_id_ctx.get(),
    )
    return bill_svc.get_bill(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        bill_id=bill_id,
    )


@staff_router.post("/bills/{bill_id}/recalculate", response_model=BillResponse)
def recalculate_bill(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    bill_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    bill_svc: BillingService = Depends(get_billing_service),  # noqa: B008
) -> BillResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.generate",
        request_id=request_id_ctx.get(),
    )
    return bill_svc.recalculate_bill(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        bill_id=bill_id,
    )


@staff_router.post("/bills/{bill_id}/adjustments", response_model=BillResponse)
def add_bill_adjustment(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    bill_id: uuid.UUID,
    payload: BillAdjustmentCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    bill_svc: BillingService = Depends(get_billing_service),  # noqa: B008
) -> BillResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.discount.manage",
        request_id=request_id_ctx.get(),
    )
    return bill_svc.add_adjustment(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        bill_id=bill_id,
        payload=payload,
    )


@staff_router.post("/bills/{bill_id}/finalize", response_model=BillResponse)
def finalize_bill(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    bill_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    bill_svc: BillingService = Depends(get_billing_service),  # noqa: B008
) -> BillResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.finalize",
        request_id=request_id_ctx.get(),
    )
    return bill_svc.finalize_bill(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        bill_id=bill_id,
    )


@staff_router.post("/bills/{bill_id}/void", response_model=BillResponse)
def void_bill(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    bill_id: uuid.UUID,
    payload: BillVoidRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    bill_svc: BillingService = Depends(get_billing_service),  # noqa: B008
) -> BillResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.finalize",
        request_id=request_id_ctx.get(),
    )
    return bill_svc.void_bill(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        bill_id=bill_id,
        reason=payload.reason,
    )


@staff_router.post("/bills/{bill_id}/splits", response_model=BillResponse)
def create_bill_splits(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    bill_id: uuid.UUID,
    payload: BillSplitCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    bill_svc: BillingService = Depends(get_billing_service),  # noqa: B008
) -> BillResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.split.manage",
        request_id=request_id_ctx.get(),
    )
    return bill_svc.create_splits(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        bill_id=bill_id,
        payload=payload,
    )


# --- Cash, Payments, Receipts, Refunds ---


@staff_router.post(
    "/bills/{bill_id}/cash-payments", status_code=status.HTTP_201_CREATED
)
def record_cash_payment(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    bill_id: uuid.UUID,
    payload: CashPaymentCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> dict[str, PaymentTransactionResponse | ReceiptResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.cash.record",
        request_id=request_id_ctx.get(),
    )
    txn, rcpt = pay_svc.record_cash_payment(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        bill_id=bill_id,
        payload=payload,
    )
    return {"transaction": txn, "receipt": rcpt}


@staff_router.get("/bills/{bill_id}/payments")
def list_bill_payments(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    bill_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> dict[str, list[Any]]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.payment.view",
        request_id=request_id_ctx.get(),
    )
    return pay_svc.list_bill_payments(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        bill_id=bill_id,
    )


@staff_router.get("/bills/{bill_id}/receipts", response_model=list[ReceiptResponse])
def list_bill_receipts(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    bill_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> list[ReceiptResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.read",
        request_id=request_id_ctx.get(),
    )
    return pay_svc.list_bill_receipts(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        bill_id=bill_id,
    )


@staff_router.post(
    "/bills/{bill_id}/refunds",
    response_model=RefundResponse,
    status_code=status.HTTP_201_CREATED,
)
def initiate_refund(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    bill_id: uuid.UUID,
    payload: RefundCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> RefundResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.refund.initiate",
        request_id=request_id_ctx.get(),
    )
    return pay_svc.initiate_refund(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        bill_id=bill_id,
        payload=payload,
    )


@staff_router.post("/refunds/{refund_id}/review", response_model=RefundResponse)
def review_refund(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    refund_id: uuid.UUID,
    payload: RefundReviewRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> RefundResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.refund.approve",
        request_id=request_id_ctx.get(),
    )
    return pay_svc.review_refund(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        refund_id=refund_id,
        payload=payload,
    )


# --- Ledger, Reconciliation & Owner Financial Overview ---


@staff_router.get("/ledger", response_model=list[LedgerEntryResponse])
def list_ledger(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    limit: int = Query(default=100, ge=1, le=500),
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> list[LedgerEntryResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.reports.view",
        request_id=request_id_ctx.get(),
    )
    return pay_svc.list_ledger_entries(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        limit=limit,
    )


@staff_router.get("/reconciliation", response_model=list[ReconciliationResponse])
def list_reconciliation(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> list[ReconciliationResponse]:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.reports.view",
        request_id=request_id_ctx.get(),
    )
    return pay_svc.list_reconciliations(
        context=ctx, organization_id=organization_id, branch_id=branch_id
    )


@staff_router.post(
    "/reconciliation",
    response_model=ReconciliationResponse,
    status_code=status.HTTP_201_CREATED,
)
def run_reconciliation(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: ReconciliationCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> ReconciliationResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.reports.view",
        request_id=request_id_ctx.get(),
    )
    return pay_svc.run_reconciliation(
        context=ctx,
        organization_id=organization_id,
        branch_id=branch_id,
        payload=payload,
    )


@staff_router.get("/overview", response_model=FinancialOverviewResponse)
def get_financial_overview(
    organization_id: uuid.UUID,
    branch_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> FinancialOverviewResponse:
    ctx = authz.authorize_branch(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        branch_id=branch_id,
        permission="billing.reports.view",
        request_id=request_id_ctx.get(),
    )
    return pay_svc.get_financial_overview(
        context=ctx, organization_id=organization_id, branch_id=branch_id
    )


# --- Public Anonymous Guest Billing Endpoints (Strictly Session-Scoped) ---


@public_router.get("/bills", response_model=list[PublicBillResponse])
def list_guest_bills(
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> list[PublicBillResponse]:
    limiter.enforce(PUBLIC_BILLING_RATE_LIMITS["bill_read"], _client_ip(request))
    return pay_svc.list_guest_bills(
        session_cookie_token=request.cookies.get(GUEST_SESSION_COOKIE)
    )


@public_router.get("/bills/{bill_ref}", response_model=PublicBillResponse)
def get_guest_bill(
    bill_ref: str,
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> PublicBillResponse:
    limiter.enforce(PUBLIC_BILLING_RATE_LIMITS["bill_read"], _client_ip(request))
    return pay_svc.get_guest_bill(
        session_cookie_token=request.cookies.get(GUEST_SESSION_COOKIE),
        bill_ref=bill_ref,
    )


@public_router.post(
    "/bills/{bill_ref}/payment-intents",
    response_model=PaymentIntentResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_guest_payment_intent(
    bill_ref: str,
    payload: GuestPaymentIntentCreateRequest,
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> PaymentIntentResponse:
    limiter.enforce(PUBLIC_BILLING_RATE_LIMITS["payment_intent"], _client_ip(request))
    _require_guest_csrf(request)
    return pay_svc.create_guest_payment_intent(
        session_cookie_token=request.cookies.get(GUEST_SESSION_COOKIE),
        bill_ref=bill_ref,
        payload=payload,
    )


@public_router.get("/payments")
def list_guest_payments(
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> dict[str, list[Any]]:
    limiter.enforce(PUBLIC_BILLING_RATE_LIMITS["bill_read"], _client_ip(request))
    return pay_svc.list_guest_payments(
        session_cookie_token=request.cookies.get(GUEST_SESSION_COOKIE)
    )


@public_router.get("/receipts", response_model=list[ReceiptResponse])
def list_guest_receipts(
    request: Request,
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> list[ReceiptResponse]:
    limiter.enforce(PUBLIC_BILLING_RATE_LIMITS["bill_read"], _client_ip(request))
    return pay_svc.list_guest_receipts(
        session_cookie_token=request.cookies.get(GUEST_SESSION_COOKIE)
    )


# --- Provider Webhook Endpoint (HMAC-SHA256 Signature Verified) ---


@webhook_router.post("/webhooks/{provider_code}")
async def handle_payment_webhook(
    provider_code: str,
    request: Request,
    signature: str | None = Header(default=None, alias="X-MYSA-Payment-Signature"),
    limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> dict[str, Any]:
    limiter.enforce(PUBLIC_BILLING_RATE_LIMITS["webhook"], _client_ip(request))
    raw_body = await request.body()
    return pay_svc.process_webhook(
        provider_code=provider_code,
        raw_body=raw_body,
        signature=signature,
    )


# --- Dev/Test-Only Sandbox Signed Callback Simulator (Forbidden in staging/production) ---


@webhook_router.post("/sandbox/simulate-webhook")
def simulate_sandbox_webhook(
    payload: SandboxWebhookSimulateRequest,
    request: Request,
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    provider: PaymentProvider = Depends(get_payment_provider),  # noqa: B008
    pay_svc: PaymentService = Depends(get_payment_service),  # noqa: B008
) -> dict[str, Any]:
    if settings.APP_ENV not in {"development", "test"} or not isinstance(
        provider, SandboxPaymentProvider
    ):
        raise ForbiddenError(
            message="Sandbox webhook simulator is disabled outside dev/test sandbox mode.",
            code="sandbox_disabled",
        )
    _require_guest_csrf(request)
    import secrets

    from sqlalchemy import text

    pi_row = (
        pay_svc._db.execute(
            text(
                "SELECT * FROM public.mysa_lookup_payment_intent_by_provider_ref(:pc, :pid)"
            ),
            {"pc": "sandbox", "pid": payload.provider_intent_id},
        )
        .mappings()
        .first()
    )
    if pi_row is None:
        raise ForbiddenError(
            message="Sandbox payment intent not found.", code="intent_not_found"
        )
    event_dict = {
        "event_id": payload.event_id or f"evt_sbx_{secrets.token_urlsafe(8)}",
        "event_type": payload.event_type,
        "provider_intent_id": payload.provider_intent_id,
        "amount": money_str(pi_row["amount"]),
        "tip_amount": money_str(pi_row["tip_amount"]),
        "currency_code": str(pi_row["currency_code"]),
        "failure_reason": payload.failure_reason,
    }
    raw = json.dumps(event_dict).encode("utf-8")
    sig = provider.sign_payload(raw)
    return pay_svc.process_webhook(provider_code="sandbox", raw_body=raw, signature=sig)
