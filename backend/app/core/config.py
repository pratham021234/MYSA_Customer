"""Environment-driven configuration with strict validation for MYSA backend."""

from __future__ import annotations

import json
import re
from functools import lru_cache
from typing import Annotated, Literal
from urllib.parse import urlsplit, urlunsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

AppEnvironment = Literal["development", "staging", "production", "test"]
LogFormat = Literal["text", "json"]

_POSTGRES_SCHEMES = frozenset({"postgresql", "postgresql+psycopg", "postgresql+psycopg2"})
_REDIS_SCHEMES = frozenset({"redis", "rediss"})
_PLACEHOLDER_MARKERS = ("replace-with", "changeme", "change-me", "example", "placeholder")
_PG_IDENTIFIER_RE = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")


def _parse_string_list(value: str | list[str]) -> list[str]:
    if isinstance(value, list):
        return [item.strip() for item in value if item and item.strip()]
    raw = value.strip()
    if not raw:
        return []
    if raw.startswith("["):
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            raise ValueError("Expected a JSON array of strings.")
        return [str(item).strip() for item in parsed if str(item).strip()]
    return [item.strip() for item in raw.split(",") if item.strip()]


def redact_url_credentials(raw_url: str) -> str:
    """Mask username/password credentials in a connection URL before logging."""
    try:
        parts = urlsplit(raw_url)
    except ValueError:
        return "<invalid-url>"
    if parts.password is None and parts.username is None:
        return raw_url
    host = parts.hostname or ""
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = f":{parts.port}" if parts.port is not None else ""
    user = "***" if parts.username else ""
    auth = f"{user}:***@" if parts.password is not None else f"{user}@"
    return urlunsplit(
        (parts.scheme, f"{auth}{host}{port}", parts.path, parts.query, parts.fragment)
    )


class Settings(BaseSettings):
    """Validated runtime settings loaded from environment variables or backend/.env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # Application metadata
    APP_NAME: str = "MYSA API"
    APP_VERSION: str = "0.1.0"
    APP_ENV: AppEnvironment = "development"
    API_V1_PREFIX: str = "/api/v1"

    # Logging
    LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    LOG_FORMAT: LogFormat = "text"

    # Security & Auth configuration
    SECRET_KEY: SecretStr = Field(
        ...,
        description="Required secret key used for HS256 JWT signing and key derivation.",
    )
    JWT_ISSUER: str = "mysa-api"
    JWT_AUDIENCE: str = "mysa-client"
    ACCESS_TOKEN_TTL_SECONDS: int = Field(default=900, ge=60, le=3600)
    REFRESH_TOKEN_TTL_SECONDS: int = Field(default=604800, ge=3600, le=2592000)
    GUEST_SESSION_TTL_SECONDS: int = Field(default=14400, ge=300, le=86400)
    EMAIL_VERIFICATION_TTL_SECONDS: int = Field(default=86400, ge=300, le=604800)
    PASSWORD_RESET_TTL_SECONDS: int = Field(default=1800, ge=300, le=86400)
    MFA_CHALLENGE_TTL_SECONDS: int = Field(default=300, ge=60, le=900)
    MFA_ENCRYPTION_KEY: SecretStr | None = Field(
        default=None,
        description="Optional dedicated Fernet key for TOTP secrets (required in staging/prod).",
    )
    MFA_ISSUER_NAME: str = "MYSA"
    REQUIRE_MFA_FOR_PLATFORM_ADMIN: bool = True

    # Cookie & CSRF settings
    COOKIE_SECURE: bool | None = None
    COOKIE_SAMESITE: Literal["lax", "strict", "none"] = "lax"
    COOKIE_DOMAIN: str | None = None

    # Account lockout & rate limiting
    MAX_FAILED_LOGIN_ATTEMPTS: int = Field(default=5, ge=3, le=20)
    ACCOUNT_LOCKOUT_SECONDS: int = Field(default=900, ge=60, le=86400)
    RATE_LIMIT_ENABLED: bool = True
    RATE_LIMIT_FAIL_CLOSED: bool = True

    # Email provider configuration (no provider configured by default -> honest NullEmailProvider)
    EMAIL_PROVIDER: Literal["none"] = "none"
    EMAIL_FROM_ADDRESS: str = "noreply@mysa.local"
    FRONTEND_BASE_URL: str = "http://localhost:3000"

    # File storage abstraction ('none' by default -> honest unavailable state for uploads)
    STORAGE_PROVIDER: Literal["none", "local"] = "none"
    STORAGE_LOCAL_ROOT: str = "./storage"
    MAX_UPLOAD_BYTES: int = Field(default=2 * 1024 * 1024, ge=1024, le=10 * 1024 * 1024)

    # Payment provider configuration ('none' by default -> honest unavailable state;
    # 'sandbox' is strictly forbidden in staging/production)
    PAYMENT_PROVIDER: Literal["none", "sandbox"] = "none"
    PAYMENT_SANDBOX_WEBHOOK_SECRET: SecretStr | None = Field(
        default=None,
        description="HMAC-SHA256 secret for sandbox webhook verification (dev/test only).",
    )

    # Database (PostgreSQL only)
    DATABASE_URL: SecretStr = Field(
        ...,
        description="PostgreSQL SQLAlchemy connection URL (should use non-owner app role).",
    )
    MIGRATION_DATABASE_URL: SecretStr | None = Field(
        default=None,
        description="Optional privileged PostgreSQL URL used exclusively by Alembic migrations.",
    )
    APP_DB_ROLE: str = Field(
        default="mysa_app",
        description="Non-owner PostgreSQL role granted least-privilege DML access by migrations.",
    )
    DB_ECHO: bool = False
    DB_POOL_SIZE: int = Field(default=5, ge=1, le=100)
    DB_MAX_OVERFLOW: int = Field(default=10, ge=0, le=100)
    DB_POOL_TIMEOUT_SECONDS: int = Field(default=30, ge=1, le=300)
    DB_POOL_RECYCLE_SECONDS: int = Field(default=1800, ge=60, le=86400)

    # Temporary development/test-only administrative access boundary.
    # MUST remain disabled in staging/production; NEVER represents real user authentication.
    ENABLE_DEV_ADMIN_API: bool = False
    DEV_ADMIN_API_KEY: SecretStr | None = None

    # Redis (optional in Step 1)
    REDIS_URL: SecretStr | None = None
    REDIS_CONNECT_TIMEOUT_SECONDS: float = Field(default=2.0, gt=0.1, le=30.0)

    # HTTP boundaries
    CORS_ALLOWED_ORIGINS: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )
    TRUSTED_HOSTS: Annotated[list[str], NoDecode] = Field(default_factory=list)

    @field_validator("API_V1_PREFIX")
    @classmethod
    def validate_api_prefix(cls, value: str) -> str:
        prefix = value.strip()
        if not prefix.startswith("/"):
            raise ValueError("API_V1_PREFIX must start with '/'.")
        return prefix.rstrip("/") or "/api/v1"

    @field_validator("DATABASE_URL")
    @classmethod
    def validate_database_url(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value().strip()
        if not raw:
            raise ValueError("DATABASE_URL must not be empty.")
        scheme = urlsplit(raw).scheme.lower()
        if scheme == "sqlite" or scheme.startswith("sqlite+"):
            raise ValueError("SQLite is not permitted. Configure a PostgreSQL DATABASE_URL.")
        if scheme not in _POSTGRES_SCHEMES:
            allowed = ", ".join(sorted(_POSTGRES_SCHEMES))
            raise ValueError(f"Unsupported DATABASE_URL scheme '{scheme}'. Allowed: {allowed}.")
        return SecretStr(raw)

    @field_validator(
        "MIGRATION_DATABASE_URL",
        "DEV_ADMIN_API_KEY",
        "MFA_ENCRYPTION_KEY",
        "COOKIE_DOMAIN",
        "PAYMENT_SANDBOX_WEBHOOK_SECRET",
        mode="before",
    )
    @classmethod
    def empty_secret_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("MIGRATION_DATABASE_URL")
    @classmethod
    def validate_migration_database_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        return cls.validate_database_url(value)

    @field_validator("APP_DB_ROLE")
    @classmethod
    def validate_app_db_role(cls, value: str) -> str:
        role = value.strip()
        if not _PG_IDENTIFIER_RE.match(role):
            raise ValueError("APP_DB_ROLE must be a lowercase PostgreSQL identifier.")
        return role

    @field_validator("REDIS_URL", mode="before")
    @classmethod
    def empty_redis_to_none(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("REDIS_URL")
    @classmethod
    def validate_redis_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is None:
            return None
        raw = value.get_secret_value().strip()
        if not raw:
            return None
        scheme = urlsplit(raw).scheme.lower()
        if scheme not in _REDIS_SCHEMES:
            raise ValueError("REDIS_URL must use the 'redis://' or 'rediss://' scheme.")
        return SecretStr(raw)

    @field_validator("CORS_ALLOWED_ORIGINS", "TRUSTED_HOSTS", mode="before")
    @classmethod
    def parse_list_setting(cls, value: object) -> list[str]:
        if value is None:
            return []
        if isinstance(value, (str, list)):
            return _parse_string_list(value)
        raise ValueError("Expected a comma-separated string or list of strings.")

    @model_validator(mode="after")
    def enforce_environment_safety(self) -> Settings:
        secret = self.SECRET_KEY.get_secret_value()
        if len(secret.strip()) < 16:
            raise ValueError("SECRET_KEY must be at least 16 characters long.")

        if self.APP_ENV in {"staging", "production"}:
            if len(secret.strip()) < 32:
                raise ValueError("SECRET_KEY must be at least 32 characters in staging/production.")
            lowered = secret.lower()
            if any(marker in lowered for marker in _PLACEHOLDER_MARKERS):
                raise ValueError(
                    "SECRET_KEY must not contain placeholder text in staging/production."
                )
            if "*" in self.CORS_ALLOWED_ORIGINS:
                raise ValueError("Wildcard CORS origin '*' is forbidden in staging/production.")
            if not self.CORS_ALLOWED_ORIGINS:
                raise ValueError(
                    "CORS_ALLOWED_ORIGINS must be explicitly set in staging/production."
                )
            if "*" in self.TRUSTED_HOSTS:
                raise ValueError("Wildcard TRUSTED_HOSTS '*' is forbidden in staging/production.")
            if not self.TRUSTED_HOSTS:
                raise ValueError("TRUSTED_HOSTS must be explicitly set in staging/production.")
            if self.DB_ECHO:
                raise ValueError("DB_ECHO must be false in staging/production.")
            if self.ENABLE_DEV_ADMIN_API:
                raise ValueError("ENABLE_DEV_ADMIN_API is forbidden in staging/production.")
            if self.MFA_ENCRYPTION_KEY is None:
                raise ValueError("MFA_ENCRYPTION_KEY is required in staging/production.")
            if self.COOKIE_SECURE is False:
                raise ValueError("COOKIE_SECURE must not be false in staging/production.")
            if not self.RATE_LIMIT_ENABLED or not self.RATE_LIMIT_FAIL_CLOSED:
                raise ValueError(
                    "RATE_LIMIT_ENABLED and RATE_LIMIT_FAIL_CLOSED must be true in staging/prod."
                )
            if not self.REQUIRE_MFA_FOR_PLATFORM_ADMIN:
                raise ValueError(
                    "REQUIRE_MFA_FOR_PLATFORM_ADMIN must be true in staging/production."
                )
            if self.STORAGE_PROVIDER == "local":
                raise ValueError(
                    "Local disk STORAGE_PROVIDER='local' is forbidden in staging/production."
                )
            if self.PAYMENT_PROVIDER == "sandbox":
                raise ValueError(
                    "PAYMENT_PROVIDER='sandbox' is forbidden in staging/production."
                )

        if self.PAYMENT_PROVIDER == "sandbox":
            if self.PAYMENT_SANDBOX_WEBHOOK_SECRET is None:
                raise ValueError(
                    "PAYMENT_SANDBOX_WEBHOOK_SECRET is required when PAYMENT_PROVIDER='sandbox'."
                )
            if len(self.PAYMENT_SANDBOX_WEBHOOK_SECRET.get_secret_value().strip()) < 16:
                raise ValueError(
                    "PAYMENT_SANDBOX_WEBHOOK_SECRET must be at least 16 characters long."
                )

        if self.COOKIE_SAMESITE == "none" and not self.effective_cookie_secure:
            raise ValueError("COOKIE_SAMESITE='none' requires COOKIE_SECURE=true.")

        if self.ENABLE_DEV_ADMIN_API:
            if self.DEV_ADMIN_API_KEY is None:
                raise ValueError("DEV_ADMIN_API_KEY is required when ENABLE_DEV_ADMIN_API=true.")
            dev_key = self.DEV_ADMIN_API_KEY.get_secret_value().strip()
            if len(dev_key) < 32:
                raise ValueError("DEV_ADMIN_API_KEY must be at least 32 characters long.")
            if any(marker in dev_key.lower() for marker in _PLACEHOLDER_MARKERS):
                raise ValueError("DEV_ADMIN_API_KEY must not contain placeholder text.")
        return self

    @property
    def is_production(self) -> bool:
        return self.APP_ENV == "production"

    @property
    def effective_cookie_secure(self) -> bool:
        if self.COOKIE_SECURE is not None:
            return self.COOKIE_SECURE
        return self.APP_ENV in {"staging", "production"}

    @property
    def redacted_database_url(self) -> str:
        return redact_url_credentials(self.DATABASE_URL.get_secret_value())

    @property
    def redacted_redis_url(self) -> str | None:
        if self.REDIS_URL is None:
            return None
        return redact_url_credentials(self.REDIS_URL.get_secret_value())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached validated settings instance."""
    return Settings()  # type: ignore[call-arg]
