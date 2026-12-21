"""Transactional audit logging service.

Audit events are written inside the caller's active database transaction so that
if a business mutation rolls back, its audit event rolls back with it, and vice versa.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.core.tenant import TenantContext
from app.models.audit import AuditEvent
from app.repositories.audit import AuditEventRepository


class AuditService:
    """Records immutable organizational audit events within the active transaction."""

    def __init__(self, session: Session) -> None:
        self._repo = AuditEventRepository(session)

    def record(
        self,
        *,
        context: TenantContext,
        action: str,
        entity_type: str,
        entity_id: uuid.UUID,
        organization_id: uuid.UUID | None,
        branch_id: uuid.UUID | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> AuditEvent:
        event = AuditEvent(
            organization_id=organization_id,
            branch_id=branch_id,
            actor_type=context.actor_type,
            actor_id=context.actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            request_id=context.request_id,
            event_metadata=metadata or {},
        )
        return self._repo.add(event)
