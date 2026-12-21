"""FastAPI dependency injection providers."""

from __future__ import annotations

from collections.abc import Generator

from fastapi import Depends, Request
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.db.redis import RedisManager
from app.db.session import DatabaseManager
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
