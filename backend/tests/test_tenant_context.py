"""Unit tests for TenantContext validation and dev-admin configuration safety."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.tenant import TenantContext


def test_organization_scope_requires_organization_id() -> None:
    with pytest.raises(ValueError, match="organization_id"):
        TenantContext(scope="organization", actor_type="service")


def test_branch_scope_requires_both_org_and_branch_id() -> None:
    with pytest.raises(ValueError, match="both organization_id and branch_id"):
        TenantContext(scope="branch", actor_type="service", organization_id=uuid.uuid4())


def test_staging_and_production_forbid_dev_admin_api() -> None:
    for env in ("staging", "production"):
        with pytest.raises(ValidationError, match="ENABLE_DEV_ADMIN_API is forbidden"):
            Settings(
                APP_ENV=env,
                SECRET_KEY="s" * 40,
                DATABASE_URL="postgresql+psycopg://mysa_app:pw@db.internal:5432/mysa",
                CORS_ALLOWED_ORIGINS=["https://app.mysa.io"],
                TRUSTED_HOSTS=["api.mysa.io"],
                ENABLE_DEV_ADMIN_API=True,
                DEV_ADMIN_API_KEY="k" * 40,
            )


def test_dev_admin_api_requires_strong_non_placeholder_key() -> None:
    with pytest.raises(ValidationError, match="DEV_ADMIN_API_KEY is required"):
        Settings(
            APP_ENV="development",
            SECRET_KEY="s" * 32,
            DATABASE_URL="postgresql+psycopg://mysa_app:pw@localhost:5433/mysa",
            ENABLE_DEV_ADMIN_API=True,
            DEV_ADMIN_API_KEY=None,
        )

    with pytest.raises(ValidationError, match="placeholder"):
        Settings(
            APP_ENV="development",
            SECRET_KEY="s" * 32,
            DATABASE_URL="postgresql+psycopg://mysa_app:pw@localhost:5433/mysa",
            ENABLE_DEV_ADMIN_API=True,
            DEV_ADMIN_API_KEY="replace-with-a-very-long-local-dev-admin-key",
        )
