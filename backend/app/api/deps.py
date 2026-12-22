"""FastAPI dependency injection providers for auth, RBAC, sessions, and services."""

from __future__ import annotations

import hmac
from collections.abc import Generator

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.logging import request_id_ctx
from app.core.rate_limit import RateLimiter
from app.core.realtime import RealtimePublisher
from app.core.security import (
    ACCESS_TOKEN_COOKIE,
    CSRF_HEADER_NAME,
    CSRF_TOKEN_COOKIE,
    REFRESH_TOKEN_COOKIE,
    constant_time_equals,
)
from app.core.tenant import TenantContext
from app.db.redis import RedisManager
from app.db.session import DatabaseManager
from app.services.auth import AuthenticatedSession, AuthService
from app.services.authorization import AuthorizationService, MembershipService
from app.services.billing import BillingService, TaxPolicyService
from app.services.email import EmailProvider, NullEmailProvider
from app.services.kitchen import KitchenService
from app.services.menu import MenuService
from app.services.onboarding import OnboardingService, VenueConfigService
from app.services.orders import OrderService
from app.services.organization import OrganizationService
from app.services.payment_provider import PaymentProvider, build_payment_provider
from app.services.payments import PaymentService
from app.services.qr import QrService
from app.services.storage import StorageProvider, build_storage_provider
from app.services.system import SystemService

_UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db_manager(request: Request) -> DatabaseManager:
    return request.app.state.db


def get_redis_manager(request: Request) -> RedisManager:
    return request.app.state.redis


def get_email_provider(request: Request) -> EmailProvider:
    provider = getattr(request.app.state, "email_provider", None)
    if provider is not None:
        return provider
    return NullEmailProvider()


def get_db(
    db_manager: DatabaseManager = Depends(get_db_manager),  # noqa: B008
) -> Generator[Session, None, None]:
    yield from db_manager.session()


def get_rate_limiter(
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    redis_manager: RedisManager = Depends(get_redis_manager),  # noqa: B008
) -> RateLimiter:
    return RateLimiter(settings=settings, redis_manager=redis_manager)


def get_system_service(
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    db_manager: DatabaseManager = Depends(get_db_manager),  # noqa: B008
    redis_manager: RedisManager = Depends(get_redis_manager),  # noqa: B008
) -> SystemService:
    return SystemService(settings=settings, db_manager=db_manager, redis_manager=redis_manager)


def get_auth_service(
    db: Session = Depends(get_db),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    email_provider: EmailProvider = Depends(get_email_provider),  # noqa: B008
) -> AuthService:
    return AuthService(session=db, settings=settings, email_provider=email_provider)


def get_authorization_service(
    db: Session = Depends(get_db),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
) -> AuthorizationService:
    return AuthorizationService(session=db, settings=settings)


def get_membership_service(
    db: Session = Depends(get_db),  # noqa: B008
) -> MembershipService:
    return MembershipService(session=db)


def get_organization_service(
    db: Session = Depends(get_db),  # noqa: B008
) -> OrganizationService:
    return OrganizationService(session=db)


def get_storage_provider(
    request: Request,
    settings: Settings = Depends(get_app_settings),  # noqa: B008
) -> StorageProvider:
    override = getattr(request.app.state, "storage_provider", None)
    if override is not None:
        return override
    return build_storage_provider(settings)


def get_onboarding_service(
    db: Session = Depends(get_db),  # noqa: B008
) -> OnboardingService:
    return OnboardingService(session=db)


def get_venue_config_service(
    db: Session = Depends(get_db),  # noqa: B008
) -> VenueConfigService:
    return VenueConfigService(session=db)


def get_menu_service(
    db: Session = Depends(get_db),  # noqa: B008
) -> MenuService:
    return MenuService(session=db)


def get_qr_service(
    db: Session = Depends(get_db),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
) -> QrService:
    return QrService(session=db, settings=settings)


def get_order_service(
    db: Session = Depends(get_db),  # noqa: B008
    redis_manager: RedisManager = Depends(get_redis_manager),  # noqa: B008
) -> OrderService:
    return OrderService(session=db, publisher=RealtimePublisher(redis_manager))


def get_kitchen_service(
    db: Session = Depends(get_db),  # noqa: B008
    redis_manager: RedisManager = Depends(get_redis_manager),  # noqa: B008
) -> KitchenService:
    return KitchenService(session=db, publisher=RealtimePublisher(redis_manager))


def get_payment_provider(
    request: Request,
    settings: Settings = Depends(get_app_settings),  # noqa: B008
) -> PaymentProvider:
    override = getattr(request.app.state, "payment_provider", None)
    if override is not None:
        return override
    return build_payment_provider(settings)


def get_tax_policy_service(
    db: Session = Depends(get_db),  # noqa: B008
) -> TaxPolicyService:
    return TaxPolicyService(session=db)


def get_billing_service(
    db: Session = Depends(get_db),  # noqa: B008
) -> BillingService:
    return BillingService(session=db)


def get_payment_service(
    db: Session = Depends(get_db),  # noqa: B008
    provider: PaymentProvider = Depends(get_payment_provider),  # noqa: B008
    redis_manager: RedisManager = Depends(get_redis_manager),  # noqa: B008
) -> PaymentService:
    return PaymentService(
        session=db,
        provider=provider,
        publisher=RealtimePublisher(redis_manager),
    )


def verify_csrf_for_cookies(request: Request) -> None:
    """Enforce double-submit CSRF token when cookie authentication is used on unsafe methods."""
    if request.method not in _UNSAFE_METHODS:
        return
    auth_header = request.headers.get("Authorization", "")
    has_auth_cookie = bool(
        request.cookies.get(ACCESS_TOKEN_COOKIE) or request.cookies.get(REFRESH_TOKEN_COOKIE)
    )
    if not has_auth_cookie or auth_header.lower().startswith("bearer "):
        return

    cookie_token = request.cookies.get(CSRF_TOKEN_COOKIE, "")
    header_token = request.headers.get(CSRF_HEADER_NAME, "")
    if not cookie_token or not header_token or not constant_time_equals(cookie_token, header_token):
        raise ForbiddenError(
            message="Invalid or missing CSRF token.",
            code="csrf_validation_failed",
        )


def get_current_session(
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> AuthenticatedSession:
    """Authenticate caller from Bearer header or HttpOnly access cookie."""
    verify_csrf_for_cookies(request)

    token: str | None = None
    auth_header = request.headers.get("Authorization", "").strip()
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
    if not token:
        token = request.cookies.get(ACCESS_TOKEN_COOKIE)
    if not token:
        raise UnauthorizedError("Authentication is required.")

    return auth_service.resolve_access_token(token=token, request_id=request_id_ctx.get())


def require_dev_admin_context(
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    dev_admin_key: str | None = Header(default=None, alias="X-MYSA-Dev-Admin-Key"),
) -> TenantContext:
    """Optional development/test-only bootstrap key (disabled by default; forbidden in prod)."""
    if (
        not settings.ENABLE_DEV_ADMIN_API
        or settings.APP_ENV not in {"development", "test"}
        or settings.DEV_ADMIN_API_KEY is None
    ):
        raise ForbiddenError(
            message="Development bootstrap access is disabled.",
            code="dev_admin_disabled",
        )

    expected = settings.DEV_ADMIN_API_KEY.get_secret_value()
    if not dev_admin_key or not hmac.compare_digest(dev_admin_key, expected):
        raise UnauthorizedError("Invalid or missing development administrative key.")

    return TenantContext.for_platform(
        actor_type="dev_admin",
        actor_id="dev-admin-key",
        request_id=request_id_ctx.get(),
    )
