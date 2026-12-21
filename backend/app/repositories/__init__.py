"""Repository / data access layer base utilities.

Business repositories will be added per domain as ORM models are introduced.
"""

from __future__ import annotations

from typing import Generic, TypeVar

from sqlalchemy.orm import Session

from app.db.base import Base

ModelT = TypeVar("ModelT", bound=Base)


class BaseRepository(Generic[ModelT]):
    """Minimal session-bound repository base for future domain repositories."""

    def __init__(self, session: Session, model: type[ModelT]) -> None:
        self._session = session
        self._model = model
