"""Authentication, session management, password recovery, and MFA endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request, Response, status

from app.api.deps import (
    get_app_settings,
    get_auth_service,
    get_current_session,
    get_rate_limiter,
    verify_csrf_for_cookies,
)
from app.core.config import Settings
from app.core.exceptions import UnauthorizedError
from app.core.logging import request_id_ctx
from app.core.rate_limit import AUTH_RATE_LIMITS, RateLimiter
from app.core.security import (
    ACCESS_TOKEN_COOKIE,
    CSRF_TOKEN_COOKIE,
    REFRESH_TOKEN_COOKIE,
)
from app.schemas.auth import (
    AuthSessionResponse,
    ForgotPasswordRequest,
    ForgotPasswordResponse,
    LoginRequest,
    MeResponse,
    MessageResponse,
    MfaConfirmRequest,
    MfaConfirmResponse,
    MfaDisableRequest,
    MfaEnrollResponse,
    MfaVerifyLoginRequest,
    RegisterRequest,
    RegisterResponse,
    ResetPasswordRequest,
    SessionSummary,
    UserProfile,
    VerifyEmailRequest,
)
from app.services.auth import AuthenticatedSession, AuthService, IssuedSessionTokens

router = APIRouter(prefix="/auth", tags=["auth"])


def _client_ip(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _set_auth_cookies(response: Response, settings: Settings, issued: IssuedSessionTokens) -> None:
    secure = settings.effective_cookie_secure
    samesite = settings.COOKIE_SAMESITE
    domain = settings.COOKIE_DOMAIN

    response.set_cookie(
        key=ACCESS_TOKEN_COOKIE,
        value=issued.access_token,
        httponly=True,
        secure=secure,
        samesite=samesite,
        domain=domain,
        max_age=settings.ACCESS_TOKEN_TTL_SECONDS,
        path="/",
    )
    response.set_cookie(
        key=REFRESH_TOKEN_COOKIE,
        value=issued.refresh_token,
        httponly=True,
        secure=secure,
        samesite=samesite,
        domain=domain,
        max_age=settings.REFRESH_TOKEN_TTL_SECONDS,
        path=f"{settings.API_V1_PREFIX}/auth",
    )
    response.set_cookie(
        key=CSRF_TOKEN_COOKIE,
        value=issued.csrf_token,
        httponly=False,  # Readable by frontend JS to echo in X-CSRF-Token header.
        secure=secure,
        samesite=samesite,
        domain=domain,
        max_age=settings.REFRESH_TOKEN_TTL_SECONDS,
        path="/",
    )


def _clear_auth_cookies(response: Response, settings: Settings) -> None:
    domain = settings.COOKIE_DOMAIN
    response.delete_cookie(key=ACCESS_TOKEN_COOKIE, path="/", domain=domain)
    response.delete_cookie(
        key=REFRESH_TOKEN_COOKIE,
        path=f"{settings.API_V1_PREFIX}/auth",
        domain=domain,
    )
    response.delete_cookie(key=CSRF_TOKEN_COOKIE, path="/", domain=domain)


@router.post(
    "/register",
    response_model=RegisterResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Register a new user account",
)
def register(
    payload: RegisterRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
    rate_limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
) -> RegisterResponse:
    rate_limiter.enforce(AUTH_RATE_LIMITS["register"], f"{_client_ip(request)}:{payload.email}")
    delivered, _ = auth_service.register(
        full_name=payload.full_name,
        email=payload.email,
        password=payload.password,
        request_id=request_id_ctx.get(),
    )
    message = (
        "If the email is eligible, a verification link has been sent."
        if delivered
        else (
            "Registration processed. Note: email delivery is not configured in this environment, "
            "so no verification email was sent."
        )
    )
    return RegisterResponse(message=message, email_delivery_configured=delivered)


@router.post(
    "/verify-email",
    response_model=MessageResponse,
    summary="Verify email address using a single-use token",
)
def verify_email(
    payload: VerifyEmailRequest,
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> MessageResponse:
    auth_service.verify_email(raw_token=payload.token, request_id=request_id_ctx.get())
    return MessageResponse(message="Email address verified. You may now sign in.")


@router.post(
    "/login",
    response_model=AuthSessionResponse,
    summary="Authenticate with email and password",
)
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
    rate_limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
) -> AuthSessionResponse:
    rate_limiter.enforce(AUTH_RATE_LIMITS["login"], f"{_client_ip(request)}:{payload.email}")
    outcome = auth_service.login(
        email=payload.email,
        password=payload.password,
        user_agent=request.headers.get("User-Agent"),
        ip_address=_client_ip(request),
        request_id=request_id_ctx.get(),
    )
    if outcome.mfa_required:
        return AuthSessionResponse(mfa_required=True, challenge_token=outcome.challenge_token)

    assert outcome.tokens is not None
    _set_auth_cookies(response, settings, outcome.tokens)
    return AuthSessionResponse(
        mfa_required=False,
        access_token_expires_at=outcome.tokens.access_token_expires_at,
        user=UserProfile.model_validate(outcome.tokens.user),
        csrf_token=outcome.tokens.csrf_token,
    )


@router.post(
    "/mfa/verify-login",
    response_model=AuthSessionResponse,
    summary="Complete MFA login challenge using TOTP or recovery code",
)
def verify_mfa_login(
    payload: MfaVerifyLoginRequest,
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
    rate_limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
) -> AuthSessionResponse:
    rate_limiter.enforce(AUTH_RATE_LIMITS["mfa_verify"], _client_ip(request))
    issued = auth_service.verify_mfa_login(
        challenge_token=payload.challenge_token,
        code=payload.code,
        user_agent=request.headers.get("User-Agent"),
        ip_address=_client_ip(request),
        request_id=request_id_ctx.get(),
    )
    _set_auth_cookies(response, settings, issued)
    return AuthSessionResponse(
        mfa_required=False,
        access_token_expires_at=issued.access_token_expires_at,
        user=UserProfile.model_validate(issued.user),
        csrf_token=issued.csrf_token,
    )


@router.post(
    "/refresh",
    response_model=AuthSessionResponse,
    summary="Rotate refresh token and issue a fresh access token",
)
def refresh(
    request: Request,
    response: Response,
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
    rate_limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
) -> AuthSessionResponse:
    verify_csrf_for_cookies(request)
    rate_limiter.enforce(AUTH_RATE_LIMITS["refresh"], _client_ip(request))
    raw_refresh = request.cookies.get(REFRESH_TOKEN_COOKIE)
    if not raw_refresh:
        raise UnauthorizedError("Refresh token is required.")

    try:
        issued = auth_service.refresh_session(
            raw_refresh_token=raw_refresh,
            request_id=request_id_ctx.get(),
        )
    except UnauthorizedError:
        _clear_auth_cookies(response, settings)
        raise

    _set_auth_cookies(response, settings, issued)
    return AuthSessionResponse(
        mfa_required=False,
        access_token_expires_at=issued.access_token_expires_at,
        user=UserProfile.model_validate(issued.user),
        csrf_token=issued.csrf_token,
    )


@router.post(
    "/logout",
    response_model=MessageResponse,
    summary="Revoke current session and clear authentication cookies",
)
def logout(
    response: Response,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> MessageResponse:
    auth_service.logout(
        user_id=auth.user.id,
        session_id=auth.session.id,
        request_id=request_id_ctx.get(),
    )
    _clear_auth_cookies(response, settings)
    return MessageResponse(message="Signed out successfully.")


@router.post(
    "/logout-all",
    response_model=MessageResponse,
    summary="Revoke all active sessions for the authenticated user",
)
def logout_all(
    response: Response,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> MessageResponse:
    count = auth_service.logout_all(user_id=auth.user.id, request_id=request_id_ctx.get())
    _clear_auth_cookies(response, settings)
    return MessageResponse(message=f"Revoked {count} active session(s).")


@router.get(
    "/me",
    response_model=MeResponse,
    summary="Retrieve authenticated user profile and real organization memberships",
)
def me(
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> MeResponse:
    memberships = auth_service.list_user_memberships(
        user_id=auth.user.id,
        request_id=request_id_ctx.get(),
    )
    return MeResponse(
        user=UserProfile.model_validate(auth.user),
        session_id=auth.session.id,
        mfa_verified=auth.session.mfa_verified,
        memberships=memberships,
    )


@router.get(
    "/sessions",
    response_model=list[SessionSummary],
    summary="List active sessions for the authenticated user",
)
def list_sessions(
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> list[SessionSummary]:
    items = auth_service.list_sessions(user_id=auth.user.id, request_id=request_id_ctx.get())
    return [
        SessionSummary(
            id=item.id,
            mfa_verified=item.mfa_verified,
            user_agent=item.user_agent,
            ip_address=item.ip_address,
            expires_at=item.expires_at,
            last_used_at=item.last_used_at,
            created_at=item.created_at,
            is_current=(item.id == auth.session.id),
        )
        for item in items
    ]


@router.delete(
    "/sessions/{session_id}",
    response_model=MessageResponse,
    summary="Revoke a specific active session owned by the caller",
)
def revoke_session(
    session_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> MessageResponse:
    auth_service.revoke_session(
        user_id=auth.user.id,
        target_session_id=session_id,
        request_id=request_id_ctx.get(),
    )
    return MessageResponse(message="Session revoked.")


@router.post(
    "/password/forgot",
    response_model=ForgotPasswordResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Request a password reset email without disclosing account existence",
)
def forgot_password(
    payload: ForgotPasswordRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
    rate_limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
) -> ForgotPasswordResponse:
    rate_limiter.enforce(
        AUTH_RATE_LIMITS["password_forgot"], f"{_client_ip(request)}:{payload.email}"
    )
    delivered, _ = auth_service.request_password_reset(
        email=payload.email,
        request_id=request_id_ctx.get(),
    )
    message = (
        "If an account exists for that email, a password reset link has been sent."
        if delivered
        else (
            "Reset request processed. Note: email delivery is not configured in this environment, "
            "so no email was sent."
        )
    )
    return ForgotPasswordResponse(message=message, email_delivery_configured=delivered)


@router.post(
    "/password/reset",
    response_model=MessageResponse,
    summary="Complete password reset using a single-use token and revoke all sessions",
)
def reset_password(
    payload: ResetPasswordRequest,
    request: Request,
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
    rate_limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
) -> MessageResponse:
    rate_limiter.enforce(AUTH_RATE_LIMITS["password_reset"], _client_ip(request))
    auth_service.reset_password(
        raw_token=payload.token,
        new_password=payload.new_password,
        request_id=request_id_ctx.get(),
    )
    return MessageResponse(message="Password has been reset. Please sign in again.")


@router.post(
    "/mfa/enroll",
    response_model=MfaEnrollResponse,
    summary="Begin TOTP MFA enrollment for the authenticated user",
)
def enroll_mfa(
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    settings: Settings = Depends(get_app_settings),  # noqa: B008
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
) -> MfaEnrollResponse:
    secret, uri = auth_service.enroll_mfa(user_id=auth.user.id, request_id=request_id_ctx.get())
    return MfaEnrollResponse(
        provisioning_uri=uri,
        issuer=settings.MFA_ISSUER_NAME,
        account_name=auth.user.email,
        secret=secret,
    )


@router.post(
    "/mfa/confirm",
    response_model=MfaConfirmResponse,
    summary="Confirm TOTP code to enable MFA and receive one-time recovery codes",
)
def confirm_mfa(
    payload: MfaConfirmRequest,
    request: Request,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
    rate_limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
) -> MfaConfirmResponse:
    rate_limiter.enforce(AUTH_RATE_LIMITS["mfa_verify"], str(auth.user.id))
    recovery_codes = auth_service.confirm_mfa(
        user_id=auth.user.id,
        session_id=auth.session.id,
        code=payload.code,
        request_id=request_id_ctx.get(),
    )
    return MfaConfirmResponse(enabled=True, recovery_codes=recovery_codes)


@router.post(
    "/mfa/disable",
    response_model=MessageResponse,
    summary="Disable MFA after verifying current password and active TOTP/recovery code",
)
def disable_mfa(
    payload: MfaDisableRequest,
    request: Request,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    auth_service: AuthService = Depends(get_auth_service),  # noqa: B008
    rate_limiter: RateLimiter = Depends(get_rate_limiter),  # noqa: B008
) -> MessageResponse:
    rate_limiter.enforce(AUTH_RATE_LIMITS["mfa_verify"], str(auth.user.id))
    auth_service.disable_mfa(
        user_id=auth.user.id,
        current_password=payload.current_password,
        code=payload.code,
        request_id=request_id_ctx.get(),
    )
    return MessageResponse(message="MFA has been disabled.")
