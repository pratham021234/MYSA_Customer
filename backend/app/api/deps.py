"""FastAPI dependency injection providers."""

from __future__ import annotations

import hmac
from collections.abc import Generator

from fastapi import Depends, Header, Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ForbiddenError, UnauthorizedError
from app.core.logging import request_id_ctx
from app.core.tenant import TenantContext
from app.db.redis import RedisManager
from app.db.session import DatabaseManager
from app.services.organization import OrganizationService
from app.services.system import SystemService


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_db_manager(request: Request) -> DatabaseManager:
    return request.app.state.db


def get_redis_manager(request: Request) -> RedisManager:
    return request.app.state.redis


def get_db(
    db_manager: DatabaseManager = Depends(get_db_manager),  # noqa: B008
) -> Generator[Session, None, None]:
    yield from db_manager.session()


def get_system_service(
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    db_manager: DatabaseManager = Depends(get_db_manager),  # noqa: B008
    redis_manager: RedisManager = Depends(get_redis_manager),  # noqa: B008
) -> SystemService:
    return SystemService(settings=settings, db_manager=db_manager, redis_manager=redis_manager)


def get_organization_service(
    db: Session = Depends(get_db),  # noqa: B008
) -> OrganizationService:
    return OrganizationService(session=db)


def require_dev_admin_context(
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    dev_admin_key: str | None = Header(default=None, alias="X-MYSA-Dev-Admin-Key"),
) -> TenantContext:
    """Temporary development/test-only platform boundary for tenancy management APIs.

    IMPORTANT:
    - Disabled by default in ALL environments (returns HTTP 403).
    - Forbidden in staging/production (enforced by Settings validation).
    - Requires a locally configured DEV_ADMIN_API_KEY (>= 32 chars) matched in constant time.
    - Does NOT represent production user authentication or RBAC; Step 3 replaces this
      with verified identity, membership lookup, and role-based authorization.
    """
    if (
        not settings.ENABLE_DEV_ADMIN_API
        or settings.APP_ENV not in {"development", "test"}
        or settings.DEV_ADMIN_API_KEY is None
    ):
        raise ForbiddenError(
            message=(
                "Organization management APIs are disabled until identity and "
                "authorization are implemented."
            ),
            code="endpoint_disabled_pending_auth",
        )

    expected = settings.DEV_ADMIN_API_KEY.get_secret_value()
    if not dev_admin_key or not hmac.compare_digest(dev_admin_key, expected):
        raise UnauthorizedError("Invalid or missing development administrative key.")

    return TenantContext.for_platform(
        actor_type="dev_admin",
        actor_id="dev-admin-key",
        request_id=request_id_ctx.get(),
    )
