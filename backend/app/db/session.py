"""SQLAlchemy 2.x PostgreSQL engine, session lifecycle, and connectivity verification."""

from __future__ import annotations

import logging
import time
from collections.abc import Generator
from dataclasses import dataclass

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings

logger = logging.getLogger("mysa.db")


@dataclass(frozen=True)
class DependencyProbeResult:
    """Outcome of a live backing-service connectivity check."""

    status: str  # "ok" | "unavailable" | "not_configured"
    latency_ms: float | None = None
    error: str | None = None


class DatabaseManager:
    """Owns the SQLAlchemy engine and session factory for an application lifespan."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self.engine: Engine = create_engine(
            settings.DATABASE_URL.get_secret_value(),
            echo=settings.DB_ECHO,
            pool_pre_ping=True,
            pool_size=settings.DB_POOL_SIZE,
            max_overflow=settings.DB_MAX_OVERFLOW,
            pool_timeout=settings.DB_POOL_TIMEOUT_SECONDS,
            pool_recycle=settings.DB_POOL_RECYCLE_SECONDS,
            future=True,
        )
        self.session_factory: sessionmaker[Session] = sessionmaker(
            bind=self.engine,
            class_=Session,
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )

    def session(self) -> Generator[Session, None, None]:
        """Yield a transaction-safe session with automatic rollback on failure."""
        db = self.session_factory()
        try:
            yield db
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def check_connection(self) -> DependencyProbeResult:
        """Execute a live SELECT 1 query against PostgreSQL."""
        started = time.perf_counter()
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            return DependencyProbeResult(status="ok", latency_ms=latency_ms)
        except SQLAlchemyError as exc:
            latency_ms = round((time.perf_counter() - started) * 1000, 2)
            logger.warning(
                "PostgreSQL connectivity check failed for %s: %s",
                self._settings.redacted_database_url,
                exc.__class__.__name__,
            )
            return DependencyProbeResult(
                status="unavailable",
                latency_ms=latency_ms,
                error=f"Database connection failed ({exc.__class__.__name__}).",
            )

    def dispose(self) -> None:
        """Dispose pooled database connections on shutdown."""
        self.engine.dispose()
