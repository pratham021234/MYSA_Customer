"""Shared pytest fixtures for MYSA backend tests."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def make_test_settings(**overrides: object) -> Settings:
    """Build deterministic test Settings without reading external secrets."""
    defaults: dict[str, object] = {
        "APP_ENV": "test",
        "APP_NAME": "MYSA API",
        "APP_VERSION": "0.1.0",
        "LOG_LEVEL": "WARNING",
        "SECRET_KEY": "test-only-secret-key-not-for-production-use",
        # Unreachable port by default so unit tests fail fast instead of touching real DBs.
        "DATABASE_URL": os.environ.get(
            "TEST_DATABASE_URL",
            "postgresql+psycopg://mysa:test@127.0.0.1:59999/mysa_test",
        ),
        "REDIS_URL": None,
        "CORS_ALLOWED_ORIGINS": ["http://localhost:3000"],
        "TRUSTED_HOSTS": ["testserver", "localhost", "127.0.0.1"],
    }
    defaults.update(overrides)
    return Settings(**defaults)  # type: ignore[arg-type]


@pytest.fixture()
def test_settings() -> Settings:
    return make_test_settings()


@pytest.fixture()
def client(test_settings: Settings) -> Iterator[TestClient]:
    app = create_app(settings=test_settings)
    with TestClient(app) as test_client:
        yield test_client
