"""Cryptographic utilities, Argon2id password hashing, JWT tokens, and MFA encryption.

Security guarantees:
- Passwords hashed with Argon2id (never plaintext, never logged).
- Refresh tokens, email verification tokens, password reset tokens, and MFA recovery
  codes are generated with CSPRNG (`secrets`) and stored solely as SHA-256 hex digests.
- Access tokens are short-lived HS256 JWTs validated strictly on algorithm, issuer,
  audience, expiration, subject, session ID, and token type (`access`).
- TOTP secrets are encrypted at rest using Fernet (AES-128-CBC + HMAC-SHA256).
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import hmac
import re
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from app.core.config import Settings

SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}

ACCESS_TOKEN_COOKIE = "mysa_access_token"  # noqa: S105
REFRESH_TOKEN_COOKIE = "mysa_refresh_token"  # noqa: S105
CSRF_TOKEN_COOKIE = "mysa_csrf_token"  # noqa: S105
CSRF_HEADER_NAME = "X-CSRF-Token"
GUEST_SESSION_COOKIE = "mysa_guest_session"  # noqa: S105
GUEST_CSRF_COOKIE = "mysa_guest_csrf"  # noqa: S105

_JWT_ALGORITHM = "HS256"
_PASSWORD_HASHER = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=2)
# Dummy Argon2id hash used to equalize timing when a login email does not exist.
_DUMMY_PASSWORD_HASH = _PASSWORD_HASHER.hash("mysa-timing-equalizer-never-matches")

_UPPER_RE = re.compile(r"[A-Z]")
_LOWER_RE = re.compile(r"[a-z]")
_DIGIT_RE = re.compile(r"[0-9]")
_SPECIAL_RE = re.compile(r"[^A-Za-z0-9]")


def normalize_email(email: str) -> str:
    return email.strip().lower()


def validate_password_policy(password: str) -> list[str]:
    """Return a list of password policy violations (empty list means compliant)."""
    errors: list[str] = []
    if len(password) < 12:
        errors.append("Password must be at least 12 characters long.")
    if len(password) > 128:
        errors.append("Password must not exceed 128 characters.")
    if not _UPPER_RE.search(password):
        errors.append("Password must include at least one uppercase letter.")
    if not _LOWER_RE.search(password):
        errors.append("Password must include at least one lowercase letter.")
    if not _DIGIT_RE.search(password):
        errors.append("Password must include at least one digit.")
    if not _SPECIAL_RE.search(password):
        errors.append("Password must include at least one special character.")
    return errors


def hash_password(password: str) -> str:
    return _PASSWORD_HASHER.hash(password)


def verify_password(password: str, password_hash: str) -> tuple[bool, bool]:
    """Verify password against Argon2id hash.

    Returns (is_valid, needs_rehash).
    """
    try:
        valid = _PASSWORD_HASHER.verify(password_hash, password)
        needs_rehash = valid and _PASSWORD_HASHER.check_needs_rehash(password_hash)
        return valid, needs_rehash
    except (VerifyMismatchError, InvalidHashError):
        return False, False


def verify_dummy_password(password: str) -> None:
    """Perform an Argon2id verify against a dummy hash to resist email enumeration timing."""
    with contextlib.suppress(VerifyMismatchError, InvalidHashError):
        _PASSWORD_HASHER.verify(_DUMMY_PASSWORD_HASH, password)


def generate_opaque_token(nbytes: int = 32) -> str:
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_csrf_token() -> str:
    return secrets.token_urlsafe(32)


def constant_time_equals(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


def create_access_token(
    *,
    settings: Settings,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    mfa_verified: bool,
) -> tuple[str, datetime]:
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=settings.ACCESS_TOKEN_TTL_SECONDS)
    claims: dict[str, Any] = {
        "iss": settings.JWT_ISSUER,
        "aud": settings.JWT_AUDIENCE,
        "sub": str(user_id),
        "sid": str(session_id),
        "typ": "access",
        "mfa": mfa_verified,
        "jti": str(uuid.uuid4()),
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(
        claims,
        settings.SECRET_KEY.get_secret_value(),
        algorithm=_JWT_ALGORITHM,
    )
    return token, expires_at


def decode_access_token(*, settings: Settings, token: str) -> dict[str, Any]:
    """Strictly validate HS256 JWT access token claims."""
    payload = jwt.decode(
        token,
        settings.SECRET_KEY.get_secret_value(),
        algorithms=[_JWT_ALGORITHM],
        issuer=settings.JWT_ISSUER,
        audience=settings.JWT_AUDIENCE,
        options={"require": ["iss", "aud", "sub", "sid", "typ", "exp", "iat", "jti"]},
    )
    if payload.get("typ") != "access":
        raise jwt.InvalidTokenError("Unexpected token type.")
    return payload


def _get_fernet(settings: Settings) -> Fernet:
    if settings.MFA_ENCRYPTION_KEY is not None:
        raw_key = settings.MFA_ENCRYPTION_KEY.get_secret_value().strip().encode("utf-8")
        try:
            return Fernet(raw_key)
        except ValueError:
            derived = hashlib.sha256(raw_key).digest()
            return Fernet(base64.urlsafe_b64encode(derived))
    # Dev/test fallback derived from SECRET_KEY (staging/prod requires distinct key).
    derived = hashlib.sha256(
        b"mysa-mfa-secret-key:" + settings.SECRET_KEY.get_secret_value().encode("utf-8")
    ).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def encrypt_mfa_secret(*, settings: Settings, secret: str) -> str:
    return _get_fernet(settings).encrypt(secret.encode("utf-8")).decode("utf-8")


def decrypt_mfa_secret(*, settings: Settings, encrypted_secret: str) -> str:
    try:
        return _get_fernet(settings).decrypt(encrypted_secret.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Unable to decrypt stored MFA secret.") from exc


def generate_totp_secret() -> str:
    return pyotp.random_base32()


def build_totp_provisioning_uri(*, settings: Settings, secret: str, email: str) -> str:
    totp = pyotp.TOTP(secret)
    return totp.provisioning_uri(name=email, issuer_name=settings.MFA_ISSUER_NAME)


def verify_totp_code(*, secret: str, code: str) -> bool:
    cleaned = code.strip().replace(" ", "")
    if not cleaned.isdigit() or len(cleaned) != 6:
        return False
    return pyotp.TOTP(secret).verify(cleaned, valid_window=1)


def generate_recovery_codes(count: int = 8) -> list[str]:
    """Generate human-typable single-use recovery codes (e.g., XXXX-XXXX-XXXX)."""
    alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
    codes: list[str] = []
    for _ in range(count):
        groups = ["".join(secrets.choice(alphabet) for _ in range(4)) for _ in range(3)]
        codes.append("-".join(groups))
    return codes


def normalize_recovery_code(code: str) -> str:
    return code.strip().upper().replace(" ", "").replace("-", "")
