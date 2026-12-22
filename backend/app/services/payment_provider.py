"""Payment provider abstraction with honest unavailable default & HMAC-verified sandbox.

Security invariants:
- `PAYMENT_PROVIDER=none` (default) uses `UnavailablePaymentProvider` and never fakes success.
- `PAYMENT_PROVIDER=sandbox` is forbidden in staging/production by `Settings`.
- Even in sandbox mode, creating an intent NEVER marks a bill paid; settlement requires a
  valid HMAC-SHA256 signed webhook matching the original intent's amount & currency.
- Never collects or stores raw card numbers, CVVs, PINs, or UPI credentials.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from abc import ABC, abstractmethod
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.core.config import Settings
from app.core.exceptions import AppError, ServiceUnavailableError
from app.services.tax_engine import to_decimal


@dataclass(frozen=True)
class ProviderIntentResult:
    provider_code: str
    provider_intent_id: str
    status: str  # requires_action | pending
    client_action_url: str | None


@dataclass(frozen=True)
class VerifiedWebhookEvent:
    provider_code: str
    provider_event_id: str
    event_type: str  # payment.succeeded | payment.failed | payment.expired | refund.succeeded
    provider_intent_id: str
    provider_transaction_id: str | None
    amount: Decimal
    tip_amount: Decimal
    currency_code: str
    failure_reason: str | None
    raw_metadata: dict[str, Any]


@dataclass(frozen=True)
class ProviderRefundResult:
    provider_refund_id: str
    status: str  # succeeded | failed | processing
    failure_reason: str | None = None


class PaymentProvider(ABC):
    """Abstract interface for payment gateway adapters (UPI, card, digital wallets)."""

    provider_code: str

    @property
    @abstractmethod
    def is_configured(self) -> bool: ...

    @abstractmethod
    def create_intent(
        self,
        *,
        intent_ref: str,
        amount: Decimal,
        tip_amount: Decimal,
        currency_code: str,
        payment_method: str,
        idempotency_key: str,
    ) -> ProviderIntentResult: ...

    @abstractmethod
    def verify_webhook(
        self, *, raw_body: bytes, signature: str | None
    ) -> VerifiedWebhookEvent: ...

    @abstractmethod
    def initiate_refund(
        self,
        *,
        provider_transaction_id: str,
        amount: Decimal,
        currency_code: str,
        idempotency_key: str,
    ) -> ProviderRefundResult: ...


class UnavailablePaymentProvider(PaymentProvider):
    """Honest default adapter when no digital payment gateway is configured."""

    provider_code = "none"

    @property
    def is_configured(self) -> bool:
        return False

    def create_intent(
        self,
        *,
        intent_ref: str,
        amount: Decimal,
        tip_amount: Decimal,
        currency_code: str,
        payment_method: str,
        idempotency_key: str,
    ) -> ProviderIntentResult:
        raise ServiceUnavailableError(
            "Digital payment provider is not configured for this environment. "
            "Configure PAYMENT_PROVIDER before accepting UPI or card payments."
        )

    def verify_webhook(
        self, *, raw_body: bytes, signature: str | None
    ) -> VerifiedWebhookEvent:
        raise ServiceUnavailableError(
            "Payment webhook verification is unavailable: no payment provider is configured."
        )

    def initiate_refund(
        self,
        *,
        provider_transaction_id: str,
        amount: Decimal,
        currency_code: str,
        idempotency_key: str,
    ) -> ProviderRefundResult:
        raise ServiceUnavailableError(
            "Digital refund provider is not configured for this environment."
        )


class SandboxPaymentProvider(PaymentProvider):
    """Local dev/test payment gateway adapter with real HMAC-SHA256 webhook verification."""

    provider_code = "sandbox"

    def __init__(self, webhook_secret: str) -> None:
        self._secret = webhook_secret.encode("utf-8")

    @property
    def is_configured(self) -> bool:
        return True

    def sign_payload(self, raw_body: bytes) -> str:
        return hmac.new(self._secret, raw_body, hashlib.sha256).hexdigest()

    def create_intent(
        self,
        *,
        intent_ref: str,
        amount: Decimal,
        tip_amount: Decimal,
        currency_code: str,
        payment_method: str,
        idempotency_key: str,
    ) -> ProviderIntentResult:
        provider_intent_id = f"sbx_pi_{secrets.token_urlsafe(12)}"
        return ProviderIntentResult(
            provider_code=self.provider_code,
            provider_intent_id=provider_intent_id,
            status="requires_action",
            client_action_url=f"sandbox://checkout/{provider_intent_id}",
        )

    def verify_webhook(
        self, *, raw_body: bytes, signature: str | None
    ) -> VerifiedWebhookEvent:
        if not signature:
            raise AppError(
                code="webhook_signature_missing",
                message="Missing X-MYSA-Payment-Signature header.",
                status_code=401,
            )
        expected = self.sign_payload(raw_body)
        if not hmac.compare_digest(expected, signature.strip().lower()):
            raise AppError(
                code="webhook_signature_invalid",
                message="Invalid payment webhook signature.",
                status_code=401,
            )
        try:
            payload = json.loads(raw_body.decode("utf-8"))
        except Exception as exc:
            raise AppError(
                code="webhook_payload_invalid",
                message="Malformed JSON payment webhook payload.",
                status_code=400,
            ) from exc

        event_id = str(payload.get("event_id", "")).strip()
        event_type = str(payload.get("event_type", "")).strip()
        provider_intent_id = str(payload.get("provider_intent_id", "")).strip()
        if not event_id or not event_type or not provider_intent_id:
            raise AppError(
                code="webhook_payload_invalid",
                message="Webhook must include event_id, event_type, and provider_intent_id.",
                status_code=400,
            )
        amount = to_decimal(payload.get("amount", "0"), field_name="amount")
        tip_amount = to_decimal(payload.get("tip_amount", "0"), field_name="tip_amount")
        currency_code = str(payload.get("currency_code", "")).strip().upper()
        return VerifiedWebhookEvent(
            provider_code=self.provider_code,
            provider_event_id=event_id,
            event_type=event_type,
            provider_intent_id=provider_intent_id,
            provider_transaction_id=payload.get("provider_transaction_id")
            or f"sbx_txn_{event_id[:16]}",
            amount=amount,
            tip_amount=tip_amount,
            currency_code=currency_code,
            failure_reason=payload.get("failure_reason"),
            raw_metadata={"simulated_by": "sandbox_adapter"},
        )

    def initiate_refund(
        self,
        *,
        provider_transaction_id: str,
        amount: Decimal,
        currency_code: str,
        idempotency_key: str,
    ) -> ProviderRefundResult:
        if idempotency_key.startswith("fail_"):
            return ProviderRefundResult(
                provider_refund_id="",
                status="failed",
                failure_reason="Sandbox provider declined refund (test trigger).",
            )
        return ProviderRefundResult(
            provider_refund_id=f"sbx_rf_{secrets.token_urlsafe(10)}",
            status="succeeded",
        )


def build_payment_provider(settings: Settings) -> PaymentProvider:
    if settings.PAYMENT_PROVIDER == "sandbox" and settings.PAYMENT_SANDBOX_WEBHOOK_SECRET:
        return SandboxPaymentProvider(
            webhook_secret=settings.PAYMENT_SANDBOX_WEBHOOK_SECRET.get_secret_value()
        )
    return UnavailablePaymentProvider()
