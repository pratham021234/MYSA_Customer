"""Repository for append-only transactional audit events."""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.audit import AuditEvent


class AuditEventRepository:
    """Data access layer for audit_events (append-only: insert only)."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, event: AuditEvent) -> AuditEvent:
        self._session.add(event)
        self._session.flush()
        return event
