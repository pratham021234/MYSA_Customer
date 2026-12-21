"""Email delivery provider boundary.

IMPORTANT:
No external email provider (SMTP/SES/Resend/Postmark) is configured in Step 3.
`NullEmailProvider` logs that delivery was skipped WITHOUT logging verification links,
reset tokens, or secrets, and returns `delivered=False` honestly so nothing pretends
an email was sent.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger("mysa.email")


@dataclass(frozen=True)
class EmailDeliveryResult:
    delivered: bool
    provider: str
    detail: str


class EmailProvider(Protocol):
    def send_verification_email(
        self, *, to_email: str, full_name: str, verification_url: str
    ) -> EmailDeliveryResult: ...

    def send_password_reset_email(
        self, *, to_email: str, full_name: str, reset_url: str
    ) -> EmailDeliveryResult: ...


class NullEmailProvider:
    """Honest no-op provider used when no transactional email credentials exist."""

    provider_name = "none"

    def send_verification_email(
        self, *, to_email: str, full_name: str, verification_url: str
    ) -> EmailDeliveryResult:
        del to_email, full_name, verification_url
        logger.warning("Verification email NOT sent: EMAIL_PROVIDER is not configured.")
        return EmailDeliveryResult(
            delivered=False,
            provider=self.provider_name,
            detail="Email provider is not configured; verification email was not sent.",
        )

    def send_password_reset_email(
        self, *, to_email: str, full_name: str, reset_url: str
    ) -> EmailDeliveryResult:
        del to_email, full_name, reset_url
        logger.warning("Password reset email NOT sent: EMAIL_PROVIDER is not configured.")
        return EmailDeliveryResult(
            delivered=False,
            provider=self.provider_name,
            detail="Email provider is not configured; password reset email was not sent.",
        )
