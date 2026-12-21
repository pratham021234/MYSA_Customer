"""Tests for strict environment validation and credential redaction."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings, redact_url_credentials


def test_sqlite_database_url_is_rejected() -> None:
    with pytest.raises(ValidationError, match="SQLite is not permitted"):
        Settings(
            APP_ENV="development",
            SECRET_KEY="a" * 32,
            DATABASE_URL="sqlite:///./local.db",
        )


def test_invalid_database_scheme_is_rejected() -> None:
    with pytest.raises(ValidationError, match="Unsupported DATABASE_URL scheme"):
        Settings(
            APP_ENV="development",
            SECRET_KEY="a" * 32,
            DATABASE_URL="mysql://user:pass@localhost:3306/db",
        )


def test_production_rejects_wildcard_cors() -> None:
    with pytest.raises(ValidationError, match="Wildcard CORS"):
        Settings(
            APP_ENV="production",
            SECRET_KEY="x" * 40,
            DATABASE_URL="postgresql+psycopg://u:p@db.internal:5432/mysa",
            CORS_ALLOWED_ORIGINS=["*"],
            TRUSTED_HOSTS=["api.mysa.example"],
        )


def test_production_rejects_placeholder_secret() -> None:
    with pytest.raises(ValidationError, match="placeholder"):
        Settings(
            APP_ENV="production",
            SECRET_KEY="replace-with-a-very-long-production-secret-key",
            DATABASE_URL="postgresql+psycopg://u:p@db.internal:5432/mysa",
            CORS_ALLOWED_ORIGINS=["https://app.mysa.example"],
            TRUSTED_HOSTS=["api.mysa.example"],
        )


def test_production_rejects_short_secret() -> None:
    with pytest.raises(ValidationError, match="at least 32 characters"):
        Settings(
            APP_ENV="production",
            SECRET_KEY="short-secret-value",
            DATABASE_URL="postgresql+psycopg://u:p@db.internal:5432/mysa",
            CORS_ALLOWED_ORIGINS=["https://app.mysa.example"],
            TRUSTED_HOSTS=["api.mysa.example"],
        )


def test_production_valid_settings_pass() -> None:
    settings = Settings(
        APP_ENV="production",
        SECRET_KEY="z" * 48,
        DATABASE_URL="postgresql+psycopg://mysa_user:supersecret@db.internal:5432/mysa",
        REDIS_URL="rediss://:redispass@redis.internal:6380/0",
        CORS_ALLOWED_ORIGINS="https://app.mysa.io,https://admin.mysa.io",
        TRUSTED_HOSTS="api.mysa.io",
        MFA_ENCRYPTION_KEY="m" * 44,
    )
    assert settings.is_production is True
    assert "supersecret" not in settings.redacted_database_url
    assert settings.redacted_redis_url is not None
    assert "redispass" not in settings.redacted_redis_url


def test_redact_url_credentials_masks_user_and_password() -> None:
    masked = redact_url_credentials("postgresql+psycopg://admin:s3cr3t@localhost:5432/mysa")
    assert "admin" not in masked
    assert "s3cr3t" not in masked
    assert masked == "postgresql+psycopg://***:***@localhost:5432/mysa"
