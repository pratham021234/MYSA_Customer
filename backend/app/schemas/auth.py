"""Pydantic v2 schemas for authentication, sessions, MFA, roles, and memberships."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.security import normalize_email, validate_password_policy

UserStatus = Literal["pending_verification", "active", "suspended", "disabled"]
MembershipStatus = Literal["invited", "active", "suspended", "revoked"]


def _check_email(value: str) -> str:
    cleaned = normalize_email(value)
    if "@" not in cleaned or "." not in cleaned.split("@")[-1] or " " in cleaned:
        raise ValueError("Must be a valid email address.")
    return cleaned


def _check_password_policy(value: str) -> str:
    violations = validate_password_policy(value)
    if violations:
        raise ValueError(" ".join(violations))
    return value


# ---- Registration / Verification ----


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str = Field(min_length=1, max_length=160)
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=12, max_length=128)

    @field_validator("full_name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Full name must not be blank.")
        return cleaned

    _email = field_validator("email")(_check_email)
    _pw = field_validator("password")(_check_password_policy)


class RegisterResponse(BaseModel):
    message: str
    email_delivery_configured: bool


class VerifyEmailRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=20, max_length=256)


class MessageResponse(BaseModel):
    message: str


# ---- Login / Sessions ----


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=1, max_length=128)

    _email = field_validator("email")(_check_email)


class MfaVerifyLoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    challenge_token: str = Field(min_length=20, max_length=256)
    code: str = Field(min_length=6, max_length=32)


class MembershipSummary(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str
    organization_slug: str
    status: MembershipStatus
    all_branches: bool
    roles: list[str]
    permissions: list[str]
    branch_ids: list[uuid.UUID]


class UserProfile(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    full_name: str
    email: str
    status: UserStatus
    email_verified_at: datetime | None
    is_platform_admin: bool
    mfa_enabled: bool
    last_login_at: datetime | None
    created_at: datetime


class AuthSessionResponse(BaseModel):
    mfa_required: bool = False
    challenge_token: str | None = None
    access_token_expires_at: datetime | None = None
    user: UserProfile | None = None
    csrf_token: str | None = None


class MeResponse(BaseModel):
    user: UserProfile
    session_id: uuid.UUID
    mfa_verified: bool
    memberships: list[MembershipSummary]


class SessionSummary(BaseModel):
    id: uuid.UUID
    mfa_verified: bool
    user_agent: str | None
    ip_address: str | None
    expires_at: datetime
    last_used_at: datetime | None
    created_at: datetime
    is_current: bool = False


# ---- Password recovery ----


class ForgotPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=5, max_length=254)

    _email = field_validator("email")(_check_email)


class ForgotPasswordResponse(BaseModel):
    message: str
    email_delivery_configured: bool


class ResetPasswordRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=20, max_length=256)
    new_password: str = Field(min_length=12, max_length=128)

    _pw = field_validator("new_password")(_check_password_policy)


# ---- MFA ----


class MfaEnrollResponse(BaseModel):
    provisioning_uri: str
    issuer: str
    account_name: str
    secret: str


class MfaConfirmRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=6, max_length=12)


class MfaConfirmResponse(BaseModel):
    enabled: bool
    recovery_codes: list[str]


class MfaDisableRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    current_password: str = Field(min_length=1, max_length=128)
    code: str = Field(min_length=6, max_length=32)


# ---- Roles & Memberships ----


class PermissionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    code: str
    description: str
    scope_level: str


class RoleResponse(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID | None
    key: str
    name: str
    scope_level: str
    is_system: bool
    permissions: list[str]


class MembershipInviteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email: str = Field(min_length=5, max_length=254)
    role_keys: list[str] = Field(min_length=1, max_length=10)
    all_branches: bool = False
    branch_ids: list[uuid.UUID] = Field(default_factory=list)

    _email = field_validator("email")(_check_email)


class MembershipUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: MembershipStatus | None = None
    role_keys: list[str] | None = Field(default=None, min_length=1, max_length=10)
    all_branches: bool | None = None
    branch_ids: list[uuid.UUID] | None = None


class MembershipResponse(BaseModel):
    id: uuid.UUID
    user_id: uuid.UUID
    user_email: str
    user_full_name: str
    organization_id: uuid.UUID
    status: MembershipStatus
    all_branches: bool
    roles: list[str]
    permissions: list[str]
    branch_ids: list[uuid.UUID]
    invited_at: datetime
    accepted_at: datetime | None
    revoked_at: datetime | None
