"""MYSA Backend FastAPI application factory and ASGI entry point."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api.v1.router import api_v1_router
from app.core.config import Settings, get_settings
from app.core.exceptions import register_exception_handlers
from app.core.logging import configure_logging, request_id_ctx
from app.core.security import SECURITY_HEADERS
from app.db.redis import RedisManager
from app.db.session import DatabaseManager

logger = logging.getLogger("mysa.app")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create and configure a FastAPI application instance."""
    resolved_settings = settings or get_settings()
    configure_logging(level=resolved_settings.LOG_LEVEL, log_format=resolved_settings.LOG_FORMAT)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        db_manager = DatabaseManager(resolved_settings)
        redis_manager = RedisManager(resolved_settings)

        application.state.settings = resolved_settings
        application.state.db = db_manager
        application.state.redis = redis_manager

        logger.info(
            "Starting %s v%s (env=%s, db=%s, redis=%s)",
            resolved_settings.APP_NAME,
            resolved_settings.APP_VERSION,
            resolved_settings.APP_ENV,
            resolved_settings.redacted_database_url,
            resolved_settings.redacted_redis_url or "not_configured",
        )
        try:
            yield
        finally:
            redis_manager.close()
            db_manager.dispose()
            logger.info("Shutdown complete for %s", resolved_settings.APP_NAME)

    docs_enabled = not resolved_settings.is_production

    app = FastAPI(
        title=resolved_settings.APP_NAME,
        version=resolved_settings.APP_VERSION,
        description="MYSA Hospitality Operating System API — Step 1 engineering foundation.",
        openapi_url=f"{resolved_settings.API_V1_PREFIX}/openapi.json" if docs_enabled else None,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        lifespan=lifespan,
    )

    # Pre-populate state for direct unit access if needed; lifespan owns live lifecycle.
    app.state.settings = resolved_settings

    if resolved_settings.TRUSTED_HOSTS:
        app.add_middleware(TrustedHostMiddleware, allowed_hosts=resolved_settings.TRUSTED_HOSTS)

    if resolved_settings.CORS_ALLOWED_ORIGINS:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=resolved_settings.CORS_ALLOWED_ORIGINS,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=[
                "Authorization",
                "Content-Type",
                "X-Request-ID",
                "X-CSRF-Token",
                "X-MYSA-Dev-Admin-Key",
            ],
            expose_headers=["X-Request-ID"],
        )

    @app.middleware("http")
    async def request_context_middleware(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        incoming_id = request.headers.get("X-Request-ID", "").strip()
        req_id = incoming_id if 0 < len(incoming_id) <= 128 else str(uuid.uuid4())
        token = request_id_ctx.set(req_id)
        started = time.perf_counter()
        try:
            response = await call_next(request)
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            response.headers["X-Request-ID"] = req_id
            for header_name, header_value in SECURITY_HEADERS.items():
                response.headers.setdefault(header_name, header_value)

            logger.info(
                "%s %s -> %d (%.2fms)",
                request.method,
                request.url.path,
                response.status_code,
                duration_ms,
            )
            return response
        finally:
            request_id_ctx.reset(token)

    register_exception_handlers(app)
    app.include_router(api_v1_router, prefix=resolved_settings.API_V1_PREFIX)
    return app


def get_asgi_app() -> FastAPI:
    """Lazy ASGI entrypoint wrapper used by uvicorn when configured with --factory."""
    return create_app()
