"""Authentication, session rotation, MFA, and password-recovery service.

Security invariants:
- Never stores or logs plaintext passwords, raw tokens, OTPs, TOTP secrets, or recovery codes.
- Uses Argon2id with dummy verification on unknown emails to equalize timing.
- Serializes refresh-token rotation with PostgreSQL row-level `FOR UPDATE` locking.
- Detects refresh-token replay (`previous_refresh_token_hash`) and revokes the entire
  token family immediately.
- Revokes all active sessions upon password reset.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import (
    ConflictError,
    NotFoundError,
    UnauthorizedError,
)
from app.core.security import (
    build_totp_provisioning_uri,
    create_access_token,
    decode_access_token,
    decrypt_mfa_secret,
    encrypt_mfa_secret,
    generate_csrf_token,
    generate_opaque_token,
    generate_recovery_codes,
    generate_totp_secret,
    hash_password,
    hash_token,
    normalize_email,
    normalize_recovery_code,
    verify_dummy_password,
    verify_password,
    verify_totp_code,
)
from app.core.tenant import TenantContext, apply_tenant_context
from app.models.identity import AuthSession, AuthToken, User
from app.models.organization import Organization
from app.repositories.identity import (
    AuthSessionRepository,
    AuthTokenRepository,
    MembershipRepository,
    MfaRecoveryCodeRepository,
    UserRepository,
)
from app.schemas.auth import MembershipSummary
from app.services.audit import AuditService
from app.services.email import EmailProvider


@dataclass(frozen=True)
class IssuedSessionTokens:
    user: User
    session: AuthSession
    access_token: str
    access_token_expires_at: datetime
    refresh_token: str
    refresh_token_expires_at: datetime
    csrf_token: str


@dataclass(frozen=True)
class LoginOutcome:
    mfa_required: bool
    challenge_token: str | None = None
    tokens: IssuedSessionTokens | None = None


@dataclass(frozen=True)
class AuthenticatedSession:
    user: User
    session: AuthSession


class AuthService:
    """Core identity, authentication, session, password recovery, and MFA workflows."""

    def __init__(
        self,
        *,
        session: Session,
        settings: Settings,
        email_provider: EmailProvider,
    ) -> None:
        self._db = session
        self._settings = settings
        self._email = email_provider
        self._users = UserRepository(session)
        self._sessions = AuthSessionRepository(session)
        self._tokens = AuthTokenRepository(session)
        self._recovery = MfaRecoveryCodeRepository(session)
        self._memberships = MembershipRepository(session)
        self._audit = AuditService(session)

    def _bind_auth_scope(
        self, *, user_id: uuid.UUID | None = None, request_id: str | None = None
    ) -> TenantContext:
        ctx = TenantContext.for_auth(user_id=user_id, request_id=request_id)
        apply_tenant_context(self._db, ctx)
        return ctx

    # ---- Registration & Email Verification ----

    def register(
        self,
        *,
        full_name: str,
        email: str,
        password: str,
        request_id: str | None = None,
    ) -> tuple[bool, str | None]:
        """Register a new user account.

        Returns (email_delivered, raw_verification_token_for_provider_only).
        Avoids leaking whether an email already exists in the returned API message.
        """
        self._bind_auth_scope(request_id=request_id)
        normalized = normalize_email(email)
        existing = self._users.get_by_email(normalized)
        if existing is not None:
            # Equalize work slightly and do not reveal account existence to caller.
            verify_dummy_password(password)
            dup_ctx = self._bind_auth_scope(user_id=existing.id, request_id=request_id)
            self._audit.record(
                context=dup_ctx,
                action="user.registration_duplicate_suppressed",
                entity_type="user",
                entity_id=existing.id,
                organization_id=None,
            )
            self._db.commit()
            return False, None

        now = datetime.now(UTC)
        user = User(
            full_name=full_name.strip(),
            email=normalized,
            status="pending_verification",
            password_hash=hash_password(password),
            password_changed_at=now,
        )
        try:
            self._users.add(user)
            user_ctx = self._bind_auth_scope(user_id=user.id, request_id=request_id)
            raw_token = generate_opaque_token(32)
            ttl = self._settings.EMAIL_VERIFICATION_TTL_SECONDS
            self._tokens.add(
                AuthToken(
                    user_id=user.id,
                    purpose="email_verification",
                    token_hash=hash_token(raw_token),
                    expires_at=now + timedelta(seconds=ttl),
                )
            )
            self._audit.record(
                context=user_ctx,
                action="user.registered",
                entity_type="user",
                entity_id=user.id,
                organization_id=None,
                metadata={"status": user.status},
            )
            self._db.commit()
        except IntegrityError:
            self._db.rollback()
            return False, None

        base = self._settings.FRONTEND_BASE_URL.rstrip("/")
        verify_url = f"{base}/verify-email?token={raw_token}"
        delivery = self._email.send_verification_email(
            to_email=user.email,
            full_name=user.full_name,
            verification_url=verify_url,
        )
        return delivery.delivered, raw_token

    def verify_email(self, *, raw_token: str, request_id: str | None = None) -> User:
        self._bind_auth_scope(request_id=request_id)
        now = datetime.now(UTC)
        token_record = self._tokens.get_for_consume(
            token_hash=hash_token(raw_token),
            purpose="email_verification",
        )
        if (
            token_record is None
            or token_record.consumed_at is not None
            or token_record.expires_at <= now
        ):
            raise UnauthorizedError("Verification token is invalid or expired.")

        user = self._users.get_by_id(token_record.user_id)
        if user is None or user.status in {"disabled", "suspended"}:
            raise UnauthorizedError("Account cannot be verified.")

        token_record.consumed_at = now
        user.email_verified_at = now
        if user.status == "pending_verification":
            user.status = "active"

        self._bind_auth_scope(user_id=user.id, request_id=request_id)
        self._audit.record(
            context=TenantContext.for_auth(user_id=user.id, request_id=request_id),
            action="user.email_verified",
            entity_type="user",
            entity_id=user.id,
            organization_id=None,
        )
        self._db.commit()
        return user

    # ---- Login & MFA Challenge ----

    def login(
        self,
        *,
        email: str,
        password: str,
        user_agent: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> LoginOutcome:
        self._bind_auth_scope(request_id=request_id)
        now = datetime.now(UTC)
        normalized = normalize_email(email)
        user = self._users.get_by_email(normalized)

        if user is None:
            verify_dummy_password(password)
            raise UnauthorizedError("Invalid email or password.")

        if user.status != "active":
            verify_dummy_password(password)
            denied_ctx = self._bind_auth_scope(user_id=user.id, request_id=request_id)
            self._audit.record(
                context=denied_ctx,
                action="auth.login_denied_status",
                entity_type="user",
                entity_id=user.id,
                organization_id=None,
                metadata={"status": user.status},
            )
            self._db.commit()
            raise UnauthorizedError("Invalid email or password.")

        if user.locked_until is not None and user.locked_until > now:
            verify_dummy_password(password)
            locked_ctx = self._bind_auth_scope(user_id=user.id, request_id=request_id)
            self._audit.record(
                context=locked_ctx,
                action="auth.login_denied_locked",
                entity_type="user",
                entity_id=user.id,
                organization_id=None,
            )
            self._db.commit()
            raise UnauthorizedError("Account is temporarily locked. Please try again later.")

        valid, needs_rehash = verify_password(password, user.password_hash)
        if not valid:
            user.failed_login_attempts += 1
            if user.failed_login_attempts >= self._settings.MAX_FAILED_LOGIN_ATTEMPTS:
                user.locked_until = now + timedelta(seconds=self._settings.ACCOUNT_LOCKOUT_SECONDS)
            self._bind_auth_scope(user_id=user.id, request_id=request_id)
            self._audit.record(
                context=TenantContext.for_auth(user_id=user.id, request_id=request_id),
                action="auth.login_failed",
                entity_type="user",
                entity_id=user.id,
                organization_id=None,
                metadata={"failed_attempts": user.failed_login_attempts},
            )
            self._db.commit()
            raise UnauthorizedError("Invalid email or password.")

        # Valid primary credentials.
        user.failed_login_attempts = 0
        user.locked_until = None
        if needs_rehash:
            user.password_hash = hash_password(password)

        user_ctx = self._bind_auth_scope(user_id=user.id, request_id=request_id)
        if user.mfa_enabled:
            challenge = generate_opaque_token(32)
            self._tokens.add(
                AuthToken(
                    user_id=user.id,
                    purpose="mfa_challenge",
                    token_hash=hash_token(challenge),
                    expires_at=now + timedelta(seconds=self._settings.MFA_CHALLENGE_TTL_SECONDS),
                )
            )
            self._audit.record(
                context=user_ctx,
                action="auth.mfa_challenge_issued",
                entity_type="user",
                entity_id=user.id,
                organization_id=None,
            )
            self._db.commit()
            return LoginOutcome(mfa_required=True, challenge_token=challenge)

        tokens = self._create_session_and_tokens(
            user=user,
            mfa_verified=False,
            user_agent=user_agent,
            ip_address=ip_address,
            request_id=request_id,
            now=now,
        )
        return LoginOutcome(mfa_required=False, tokens=tokens)

    def verify_mfa_login(
        self,
        *,
        challenge_token: str,
        code: str,
        user_agent: str | None = None,
        ip_address: str | None = None,
        request_id: str | None = None,
    ) -> IssuedSessionTokens:
        self._bind_auth_scope(request_id=request_id)
        now = datetime.now(UTC)
        token_record = self._tokens.get_for_consume(
            token_hash=hash_token(challenge_token),
            purpose="mfa_challenge",
        )
        if (
            token_record is None
            or token_record.consumed_at is not None
            or token_record.expires_at <= now
        ):
            raise UnauthorizedError("MFA challenge is invalid or expired.")

        user = self._users.get_by_id(token_record.user_id)
        if user is None or user.status != "active" or not user.mfa_enabled:
            raise UnauthorizedError("MFA challenge cannot be completed.")

        self._bind_auth_scope(user_id=user.id, request_id=request_id)
        verified_via = self._verify_mfa_factor(user=user, code=code, now=now)
        if verified_via is None:
            self._audit.record(
                context=TenantContext.for_auth(user_id=user.id, request_id=request_id),
                action="auth.mfa_verification_failed",
                entity_type="user",
                entity_id=user.id,
                organization_id=None,
            )
            self._db.commit()
            raise UnauthorizedError("Invalid authentication code.")

        token_record.consumed_at = now
        self._audit.record(
            context=TenantContext.for_auth(user_id=user.id, request_id=request_id),
            action=(
                "auth.mfa_recovery_code_used"
                if verified_via == "recovery_code"
                else "auth.mfa_verified"
            ),
            entity_type="user",
            entity_id=user.id,
            organization_id=None,
        )
        return self._create_session_and_tokens(
            user=user,
            mfa_verified=True,
            user_agent=user_agent,
            ip_address=ip_address,
            request_id=request_id,
            now=now,
        )

    def _create_session_and_tokens(
        self,
        *,
        user: User,
        mfa_verified: bool,
        user_agent: str | None,
        ip_address: str | None,
        request_id: str | None,
        now: datetime,
    ) -> IssuedSessionTokens:
        raw_refresh = generate_opaque_token(32)
        refresh_expires = now + timedelta(seconds=self._settings.REFRESH_TOKEN_TTL_SECONDS)
        auth_session = AuthSession(
            user_id=user.id,
            token_family_id=uuid.uuid4(),
            refresh_token_hash=hash_token(raw_refresh),
            mfa_verified=mfa_verified,
            user_agent=user_agent[:255] if user_agent else None,
            ip_address=ip_address[:64] if ip_address else None,
            expires_at=refresh_expires,
            last_used_at=now,
        )
        self._sessions.add(auth_session)
        user.last_login_at = now

        # Bind user_id before auditing so audit_events RLS matches active user.
        self._bind_auth_scope(user_id=user.id, request_id=request_id)
        self._audit.record(
            context=TenantContext.for_auth(user_id=user.id, request_id=request_id),
            action="auth.login_succeeded",
            entity_type="auth_session",
            entity_id=auth_session.id,
            organization_id=None,
            metadata={"mfa_verified": mfa_verified},
        )
        self._db.commit()

        access_token, access_expires = create_access_token(
            settings=self._settings,
            user_id=user.id,
            session_id=auth_session.id,
            mfa_verified=mfa_verified,
        )
        return IssuedSessionTokens(
            user=user,
            session=auth_session,
            access_token=access_token,
            access_token_expires_at=access_expires,
            refresh_token=raw_refresh,
            refresh_token_expires_at=refresh_expires,
            csrf_token=generate_csrf_token(),
        )

    # ---- Session Validation, Rotation & Revocation ----

    def resolve_access_token(
        self, *, token: str, request_id: str | None = None
    ) -> AuthenticatedSession:
        try:
            claims = decode_access_token(settings=self._settings, token=token)
            user_id = uuid.UUID(claims["sub"])
            session_id = uuid.UUID(claims["sid"])
        except (jwt.PyJWTError, KeyError, ValueError) as exc:
            raise UnauthorizedError("Invalid or expired access token.") from exc

        self._bind_auth_scope(user_id=user_id, request_id=request_id)
        now = datetime.now(UTC)
        auth_session = self._sessions.get_by_id(session_id)
        if (
            auth_session is None
            or auth_session.user_id != user_id
            or auth_session.revoked_at is not None
            or auth_session.expires_at <= now
        ):
            raise UnauthorizedError("Session is expired or has been revoked.")

        user = self._users.get_by_id(user_id)
        if user is None or user.status != "active":
            raise UnauthorizedError("User account is not active.")

        return AuthenticatedSession(user=user, session=auth_session)

    def refresh_session(
        self,
        *,
        raw_refresh_token: str,
        request_id: str | None = None,
    ) -> IssuedSessionTokens:
        """Atomically rotate refresh token with row-level lock and replay detection."""
        self._bind_auth_scope(request_id=request_id)
        now = datetime.now(UTC)
        presented_hash = hash_token(raw_refresh_token)
        auth_session = self._sessions.get_for_refresh_update(presented_hash)

        if auth_session is None:
            raise UnauthorizedError("Invalid refresh token.")

        # Replay detection: presenting an already-rotated token revokes the entire family!
        if auth_session.previous_refresh_token_hash == presented_hash:
            self._sessions.revoke_family(
                auth_session.token_family_id,
                now=now,
                reason="refresh_token_replay_detected",
            )
            replay_ctx = self._bind_auth_scope(
                user_id=auth_session.user_id, request_id=request_id
            )
            self._audit.record(
                context=replay_ctx,
                action="auth.refresh_replay_detected",
                entity_type="auth_session",
                entity_id=auth_session.id,
                organization_id=None,
                metadata={"token_family_id": str(auth_session.token_family_id)},
            )
            self._db.commit()
            raise UnauthorizedError("Refresh token replay detected. Session revoked.")

        if auth_session.revoked_at is not None or auth_session.expires_at <= now:
            raise UnauthorizedError("Session is expired or has been revoked.")

        user = self._users.get_by_id(auth_session.user_id)
        if user is None or user.status != "active":
            auth_session.revoked_at = now
            auth_session.revoked_reason = "user_inactive"
            self._db.commit()
            raise UnauthorizedError("User account is not active.")

        new_raw_refresh = generate_opaque_token(32)
        refresh_expires = now + timedelta(seconds=self._settings.REFRESH_TOKEN_TTL_SECONDS)
        auth_session.previous_refresh_token_hash = auth_session.refresh_token_hash
        auth_session.refresh_token_hash = hash_token(new_raw_refresh)
        auth_session.rotation_counter += 1
        auth_session.last_used_at = now
        auth_session.expires_at = refresh_expires
        self._db.commit()

        access_token, access_expires = create_access_token(
            settings=self._settings,
            user_id=user.id,
            session_id=auth_session.id,
            mfa_verified=auth_session.mfa_verified,
        )
        return IssuedSessionTokens(
            user=user,
            session=auth_session,
            access_token=access_token,
            access_token_expires_at=access_expires,
            refresh_token=new_raw_refresh,
            refresh_token_expires_at=refresh_expires,
            csrf_token=generate_csrf_token(),
        )

    def logout(
        self,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        request_id: str | None = None,
    ) -> None:
        self._bind_auth_scope(user_id=user_id, request_id=request_id)
        now = datetime.now(UTC)
        auth_session = self._sessions.get_by_id(session_id)
        if (
            auth_session is not None
            and auth_session.user_id == user_id
            and auth_session.revoked_at is None
        ):
            auth_session.revoked_at = now
            auth_session.revoked_reason = "user_logout"
            self._audit.record(
                context=TenantContext.for_auth(user_id=user_id, request_id=request_id),
                action="auth.logout",
                entity_type="auth_session",
                entity_id=auth_session.id,
                organization_id=None,
            )
            self._db.commit()

    def logout_all(self, *, user_id: uuid.UUID, request_id: str | None = None) -> int:
        self._bind_auth_scope(user_id=user_id, request_id=request_id)
        now = datetime.now(UTC)
        count = self._sessions.revoke_all_for_user(user_id, now=now, reason="logout_all_devices")
        self._audit.record(
            context=TenantContext.for_auth(user_id=user_id, request_id=request_id),
            action="auth.sessions_revoked_all",
            entity_type="user",
            entity_id=user_id,
            organization_id=None,
            metadata={"revoked_count": count},
        )
        self._db.commit()
        return count

    def list_sessions(
        self, *, user_id: uuid.UUID, request_id: str | None = None
    ) -> list[AuthSession]:
        self._bind_auth_scope(user_id=user_id, request_id=request_id)
        return self._sessions.list_active_for_user(user_id, datetime.now(UTC))

    def revoke_session(
        self,
        *,
        user_id: uuid.UUID,
        target_session_id: uuid.UUID,
        request_id: str | None = None,
    ) -> None:
        self._bind_auth_scope(user_id=user_id, request_id=request_id)
        target = self._sessions.get_by_id(target_session_id)
        if target is None or target.user_id != user_id:
            raise NotFoundError("Session not found.")
        if target.revoked_at is None:
            target.revoked_at = datetime.now(UTC)
            target.revoked_reason = "user_revoked"
            self._audit.record(
                context=TenantContext.for_auth(user_id=user_id, request_id=request_id),
                action="auth.session_revoked",
                entity_type="auth_session",
                entity_id=target.id,
                organization_id=None,
            )
            self._db.commit()

    # ---- Password Recovery ----

    def request_password_reset(
        self,
        *,
        email: str,
        request_id: str | None = None,
    ) -> tuple[bool, str | None]:
        """Create a single-use hashed password reset token if account exists."""
        self._bind_auth_scope(request_id=request_id)
        normalized = normalize_email(email)
        user = self._users.get_by_email(normalized)
        if user is None or user.status not in {"active", "pending_verification"}:
            return False, None

        now = datetime.now(UTC)
        raw_token = generate_opaque_token(32)
        self._tokens.add(
            AuthToken(
                user_id=user.id,
                purpose="password_reset",
                token_hash=hash_token(raw_token),
                expires_at=now + timedelta(seconds=self._settings.PASSWORD_RESET_TTL_SECONDS),
            )
        )
        self._bind_auth_scope(user_id=user.id, request_id=request_id)
        self._audit.record(
            context=TenantContext.for_auth(user_id=user.id, request_id=request_id),
            action="auth.password_reset_requested",
            entity_type="user",
            entity_id=user.id,
            organization_id=None,
        )
        self._db.commit()

        base = self._settings.FRONTEND_BASE_URL.rstrip("/")
        reset_url = f"{base}/reset-password?token={raw_token}"
        delivery = self._email.send_password_reset_email(
            to_email=user.email,
            full_name=user.full_name,
            reset_url=reset_url,
        )
        return delivery.delivered, raw_token

    def reset_password(
        self,
        *,
        raw_token: str,
        new_password: str,
        request_id: str | None = None,
    ) -> None:
        self._bind_auth_scope(request_id=request_id)
        now = datetime.now(UTC)
        token_record = self._tokens.get_for_consume(
            token_hash=hash_token(raw_token),
            purpose="password_reset",
        )
        if (
            token_record is None
            or token_record.consumed_at is not None
            or token_record.expires_at <= now
        ):
            raise UnauthorizedError("Password reset token is invalid or expired.")

        user = self._users.get_by_id(token_record.user_id)
        if user is None or user.status in {"disabled", "suspended"}:
            raise UnauthorizedError("Password reset cannot be completed for this account.")

        token_record.consumed_at = now
        user.password_hash = hash_password(new_password)
        user.password_changed_at = now
        user.failed_login_attempts = 0
        user.locked_until = None
        revoked = self._sessions.revoke_all_for_user(
            user.id,
            now=now,
            reason="password_reset",
        )
        self._bind_auth_scope(user_id=user.id, request_id=request_id)
        self._audit.record(
            context=TenantContext.for_auth(user_id=user.id, request_id=request_id),
            action="auth.password_reset_completed",
            entity_type="user",
            entity_id=user.id,
            organization_id=None,
            metadata={"revoked_sessions": revoked},
        )
        self._db.commit()

    # ---- MFA Enrollment / Confirmation / Disablement ----

    def enroll_mfa(self, *, user_id: uuid.UUID, request_id: str | None = None) -> tuple[str, str]:
        self._bind_auth_scope(user_id=user_id, request_id=request_id)
        user = self._users.get_by_id(user_id)
        if user is None or user.status != "active":
            raise UnauthorizedError("User account is not active.")
        if user.mfa_enabled:
            raise ConflictError("MFA is already enabled on this account.")

        secret = generate_totp_secret()
        user.mfa_pending_secret_encrypted = encrypt_mfa_secret(
            settings=self._settings, secret=secret
        )
        self._audit.record(
            context=TenantContext.for_auth(user_id=user.id, request_id=request_id),
            action="auth.mfa_enrollment_started",
            entity_type="user",
            entity_id=user.id,
            organization_id=None,
        )
        self._db.commit()
        uri = build_totp_provisioning_uri(
            settings=self._settings, secret=secret, email=user.email
        )
        return secret, uri

    def confirm_mfa(
        self,
        *,
        user_id: uuid.UUID,
        session_id: uuid.UUID,
        code: str,
        request_id: str | None = None,
    ) -> list[str]:
        self._bind_auth_scope(user_id=user_id, request_id=request_id)
        user = self._users.get_by_id(user_id)
        if user is None or user.mfa_pending_secret_encrypted is None:
            raise ConflictError("No pending MFA enrollment found.")

        secret = decrypt_mfa_secret(
            settings=self._settings, encrypted_secret=user.mfa_pending_secret_encrypted
        )
        if not verify_totp_code(secret=secret, code=code):
            raise UnauthorizedError("Invalid authentication code.")

        now = datetime.now(UTC)
        user.mfa_secret_encrypted = user.mfa_pending_secret_encrypted
        user.mfa_pending_secret_encrypted = None
        user.mfa_enabled = True
        user.mfa_verified_at = now

        auth_session = self._sessions.get_by_id(session_id)
        if auth_session is not None and auth_session.user_id == user_id:
            auth_session.mfa_verified = True

        recovery_codes = generate_recovery_codes(8)
        self._recovery.replace_for_user(
            user.id,
            [hash_token(normalize_recovery_code(c)) for c in recovery_codes],
        )
        self._audit.record(
            context=TenantContext.for_auth(user_id=user.id, request_id=request_id),
            action="auth.mfa_enabled",
            entity_type="user",
            entity_id=user.id,
            organization_id=None,
        )
        self._db.commit()
        return recovery_codes

    def disable_mfa(
        self,
        *,
        user_id: uuid.UUID,
        current_password: str,
        code: str,
        request_id: str | None = None,
    ) -> None:
        self._bind_auth_scope(user_id=user_id, request_id=request_id)
        user = self._users.get_by_id(user_id)
        if user is None or not user.mfa_enabled:
            raise ConflictError("MFA is not enabled on this account.")

        valid_pw, _ = verify_password(current_password, user.password_hash)
        if not valid_pw:
            raise UnauthorizedError("Current password is incorrect.")

        now = datetime.now(UTC)
        self._bind_auth_scope(user_id=user.id, request_id=request_id)
        verified_via = self._verify_mfa_factor(user=user, code=code, now=now)
        if verified_via is None:
            raise UnauthorizedError("Invalid authentication code.")

        user.mfa_enabled = False
        user.mfa_secret_encrypted = None
        user.mfa_pending_secret_encrypted = None
        user.mfa_verified_at = None
        self._recovery.delete_all_for_user(user.id)
        self._audit.record(
            context=TenantContext.for_auth(user_id=user.id, request_id=request_id),
            action="auth.mfa_disabled",
            entity_type="user",
            entity_id=user.id,
            organization_id=None,
            metadata={"verified_via": verified_via},
        )
        self._db.commit()

    def _verify_mfa_factor(self, *, user: User, code: str, now: datetime) -> str | None:
        if user.mfa_secret_encrypted:
            secret = decrypt_mfa_secret(
                settings=self._settings, encrypted_secret=user.mfa_secret_encrypted
            )
            if verify_totp_code(secret=secret, code=code):
                return "totp"

        code_hash = hash_token(normalize_recovery_code(code))
        recovery = self._recovery.get_unused_for_update(user_id=user.id, code_hash=code_hash)
        if recovery is not None:
            recovery.used_at = now
            return "recovery_code"
        return None

    # ---- Membership Listing for /auth/me ----

    def list_user_memberships(
        self, *, user_id: uuid.UUID, request_id: str | None = None
    ) -> list[MembershipSummary]:
        self._bind_auth_scope(user_id=user_id, request_id=request_id)
        memberships = self._memberships.list_for_user(user_id)
        summaries: list[MembershipSummary] = []
        for membership in memberships:
            # Temporarily read org display metadata under its own organization RLS scope.
            apply_tenant_context(
                self._db,
                TenantContext.for_organization(membership.organization_id, user_id=user_id),
            )
            org = self._db.get(Organization, membership.organization_id)
            roles = self._memberships.get_roles_for_membership(membership.id)
            perms = sorted({p.code for role in roles for p in role.permissions})
            branch_ids = self._memberships.get_branch_ids_for_membership(membership.id)
            # Restore auth scope for next iteration.
            self._bind_auth_scope(user_id=user_id, request_id=request_id)
            if org is None:
                continue
            summaries.append(
                MembershipSummary(
                    id=membership.id,
                    organization_id=membership.organization_id,
                    organization_name=org.display_name,
                    organization_slug=org.slug,
                    status=membership.status,  # type: ignore[arg-type]
                    all_branches=membership.all_branches,
                    roles=[r.key for r in roles],
                    permissions=perms,
                    branch_ids=branch_ids,
                )
            )
        return summaries
