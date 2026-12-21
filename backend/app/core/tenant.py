"""Request-scoped tenant and actor context infrastructure.

Step 3 populates TenantContext ONLY after verified authentication, active session
checks, active membership lookup, and permission evaluation (or explicit dev-only
bootstrap key when enabled in development/test). Never construct TenantContext
from untrusted browser headers or query parameters.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

TenantScope = Literal["platform", "organization", "branch", "auth"]
ActorType = Literal["platform_system", "dev_admin", "user", "service"]

_VALID_SCOPES = frozenset({"platform", "organization", "branch", "auth"})


@dataclass(frozen=True)
class TenantContext:
    """Immutable authorization scope bound to a single database transaction."""

    scope: TenantScope
    actor_type: ActorType
    organization_id: uuid.UUID | None = None
    brand_id: uuid.UUID | None = None
    branch_id: uuid.UUID | None = None
    user_id: uuid.UUID | None = None
    actor_id: str | None = None
    request_id: str | None = None

    def __post_init__(self) -> None:
        if self.scope not in _VALID_SCOPES:
            raise ValueError(f"Unsupported tenant scope: {self.scope}")
        if self.scope == "organization" and self.organization_id is None:
            raise ValueError("Organization scope requires organization_id.")
        if self.scope == "branch" and (self.organization_id is None or self.branch_id is None):
            raise ValueError("Branch scope requires both organization_id and branch_id.")

    @classmethod
    def for_platform(
        cls,
        *,
        actor_type: ActorType = "platform_system",
        user_id: uuid.UUID | None = None,
        actor_id: str | None = None,
        request_id: str | None = None,
    ) -> TenantContext:
        return cls(
            scope="platform",
            actor_type=actor_type,
            user_id=user_id,
            actor_id=actor_id or (str(user_id) if user_id else None),
            request_id=request_id,
        )

    @classmethod
    def for_auth(
        cls,
        *,
        user_id: uuid.UUID | None = None,
        actor_id: str | None = None,
        request_id: str | None = None,
    ) -> TenantContext:
        """Internal scope strictly for authentication/own-membership lookups."""
        return cls(
            scope="auth",
            actor_type="user" if user_id else "service",
            user_id=user_id,
            actor_id=actor_id or (str(user_id) if user_id else None),
            request_id=request_id,
        )

    @classmethod
    def for_organization(
        cls,
        organization_id: uuid.UUID,
        *,
        actor_type: ActorType = "service",
        user_id: uuid.UUID | None = None,
        actor_id: str | None = None,
        brand_id: uuid.UUID | None = None,
        request_id: str | None = None,
    ) -> TenantContext:
        return cls(
            scope="organization",
            actor_type=actor_type,
            organization_id=organization_id,
            brand_id=brand_id,
            user_id=user_id,
            actor_id=actor_id or (str(user_id) if user_id else None),
            request_id=request_id,
        )

    @classmethod
    def for_branch(
        cls,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        *,
        actor_type: ActorType = "service",
        user_id: uuid.UUID | None = None,
        actor_id: str | None = None,
        brand_id: uuid.UUID | None = None,
        request_id: str | None = None,
    ) -> TenantContext:
        return cls(
            scope="branch",
            actor_type=actor_type,
            organization_id=organization_id,
            brand_id=brand_id,
            branch_id=branch_id,
            user_id=user_id,
            actor_id=actor_id or (str(user_id) if user_id else None),
            request_id=request_id,
        )


def apply_tenant_context(session: Session, context: TenantContext) -> None:
    """Bind tenant/user scope as transaction-local PostgreSQL GUCs (is_local=true).

    Using is_local=true ensures PostgreSQL automatically clears all context values
    when the current transaction commits, rolls back, or disconnects — preventing
    tenant context leakage across pooled connections.
    """
    org_value = str(context.organization_id) if context.organization_id is not None else ""
    branch_value = str(context.branch_id) if context.branch_id is not None else ""
    brand_value = str(context.brand_id) if context.brand_id is not None else ""
    user_value = str(context.user_id) if context.user_id is not None else ""

    session.execute(
        text(
            """
            SELECT
                set_config('app.scope', :scope, true),
                set_config('app.organization_id', :org_id, true),
                set_config('app.brand_id', :brand_id, true),
                set_config('app.branch_id', :branch_id, true),
                set_config('app.user_id', :user_id, true)
            """
        ),
        {
            "scope": context.scope,
            "org_id": org_value,
            "brand_id": brand_value,
            "branch_id": branch_value,
            "user_id": user_value,
        },
    )


def clear_tenant_context(session: Session) -> None:
    """Explicitly clear transaction-local tenant GUCs (defense in depth)."""
    session.execute(
        text(
            """
            SELECT
                set_config('app.scope', 'none', true),
                set_config('app.organization_id', '', true),
                set_config('app.brand_id', '', true),
                set_config('app.branch_id', '', true),
                set_config('app.user_id', '', true)
            """
        )
    )
