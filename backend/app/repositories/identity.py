"""Session-bound repositories for users, sessions, tokens, MFA, roles, and memberships."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models.identity import (
    AuthSession,
    AuthToken,
    MembershipBranchAccess,
    MembershipRole,
    MfaRecoveryCode,
    OrganizationMembership,
    Role,
    User,
)


class UserRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get_by_id(self, user_id: uuid.UUID) -> User | None:
        return self._session.execute(select(User).where(User.id == user_id)).scalar_one_or_none()

    def get_by_email(self, email: str) -> User | None:
        return self._session.execute(select(User).where(User.email == email)).scalar_one_or_none()

    def add(self, user: User) -> User:
        self._session.add(user)
        self._session.flush()
        return user


class AuthSessionRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, auth_session: AuthSession) -> AuthSession:
        self._session.add(auth_session)
        self._session.flush()
        return auth_session

    def get_by_id(self, session_id: uuid.UUID) -> AuthSession | None:
        return self._session.execute(
            select(AuthSession).where(AuthSession.id == session_id)
        ).scalar_one_or_none()

    def get_for_refresh_update(self, token_hash: str) -> AuthSession | None:
        """Acquire a row-level lock (`FOR UPDATE`) to serialize concurrent refresh rotations."""
        stmt = (
            select(AuthSession)
            .where(
                (AuthSession.refresh_token_hash == token_hash)
                | (AuthSession.previous_refresh_token_hash == token_hash)
            )
            .with_for_update()
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def list_active_for_user(self, user_id: uuid.UUID, now: datetime) -> list[AuthSession]:
        stmt = (
            select(AuthSession)
            .where(
                AuthSession.user_id == user_id,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            )
            .order_by(AuthSession.created_at.desc())
        )
        return list(self._session.execute(stmt).scalars().all())

    def revoke_all_for_user(self, user_id: uuid.UUID, *, now: datetime, reason: str) -> int:
        sessions = self.list_active_for_user(user_id, now)
        for item in sessions:
            item.revoked_at = now
            item.revoked_reason = reason
        self._session.flush()
        return len(sessions)

    def revoke_family(self, token_family_id: uuid.UUID, *, now: datetime, reason: str) -> int:
        stmt = select(AuthSession).where(
            AuthSession.token_family_id == token_family_id,
            AuthSession.revoked_at.is_(None),
        )
        sessions = list(self._session.execute(stmt).scalars().all())
        for item in sessions:
            item.revoked_at = now
            item.revoked_reason = reason
        self._session.flush()
        return len(sessions)


class AuthTokenRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, token: AuthToken) -> AuthToken:
        self._session.add(token)
        self._session.flush()
        return token

    def get_for_consume(self, *, token_hash: str, purpose: str) -> AuthToken | None:
        stmt = (
            select(AuthToken)
            .where(AuthToken.token_hash == token_hash, AuthToken.purpose == purpose)
            .with_for_update()
        )
        return self._session.execute(stmt).scalar_one_or_none()


class MfaRecoveryCodeRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def replace_for_user(self, user_id: uuid.UUID, code_hashes: list[str]) -> None:
        self._session.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user_id))
        for digest in code_hashes:
            self._session.add(MfaRecoveryCode(user_id=user_id, code_hash=digest))
        self._session.flush()

    def delete_all_for_user(self, user_id: uuid.UUID) -> None:
        self._session.execute(delete(MfaRecoveryCode).where(MfaRecoveryCode.user_id == user_id))
        self._session.flush()

    def get_unused_for_update(
        self, *, user_id: uuid.UUID, code_hash: str
    ) -> MfaRecoveryCode | None:
        stmt = (
            select(MfaRecoveryCode)
            .where(
                MfaRecoveryCode.user_id == user_id,
                MfaRecoveryCode.code_hash == code_hash,
                MfaRecoveryCode.used_at.is_(None),
            )
            .with_for_update()
        )
        return self._session.execute(stmt).scalar_one_or_none()


class RoleRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def list_visible(self) -> list[Role]:
        return list(
            self._session.execute(select(Role).order_by(Role.is_system.desc(), Role.key.asc()))
            .scalars()
            .all()
        )

    def get_by_keys(
        self,
        *,
        organization_id: uuid.UUID,
        keys: list[str],
    ) -> list[Role]:
        stmt = select(Role).where(
            Role.key.in_(keys),
            (Role.organization_id.is_(None)) | (Role.organization_id == organization_id),
        )
        return list(self._session.execute(stmt).scalars().all())


class MembershipRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, membership: OrganizationMembership) -> OrganizationMembership:
        self._session.add(membership)
        self._session.flush()
        return membership

    def get_by_id(
        self, *, organization_id: uuid.UUID, membership_id: uuid.UUID
    ) -> OrganizationMembership | None:
        return self._session.execute(
            select(OrganizationMembership).where(
                OrganizationMembership.organization_id == organization_id,
                OrganizationMembership.id == membership_id,
            )
        ).scalar_one_or_none()

    def get_by_user_and_org(
        self, *, user_id: uuid.UUID, organization_id: uuid.UUID
    ) -> OrganizationMembership | None:
        return self._session.execute(
            select(OrganizationMembership).where(
                OrganizationMembership.user_id == user_id,
                OrganizationMembership.organization_id == organization_id,
            )
        ).scalar_one_or_none()

    def list_for_user(self, user_id: uuid.UUID) -> list[OrganizationMembership]:
        stmt = (
            select(OrganizationMembership)
            .where(OrganizationMembership.user_id == user_id)
            .order_by(OrganizationMembership.created_at.desc())
        )
        return list(self._session.execute(stmt).scalars().all())

    def list_for_org(self, organization_id: uuid.UUID) -> list[OrganizationMembership]:
        stmt = (
            select(OrganizationMembership)
            .where(OrganizationMembership.organization_id == organization_id)
            .order_by(OrganizationMembership.created_at.desc())
        )
        return list(self._session.execute(stmt).scalars().all())

    def get_roles_for_membership(self, membership_id: uuid.UUID) -> list[Role]:
        stmt = (
            select(Role)
            .join(MembershipRole, MembershipRole.role_id == Role.id)
            .where(MembershipRole.membership_id == membership_id)
            .order_by(Role.key.asc())
        )
        return list(self._session.execute(stmt).scalars().all())

    def set_roles(
        self,
        *,
        membership_id: uuid.UUID,
        organization_id: uuid.UUID,
        role_ids: list[uuid.UUID],
    ) -> None:
        self._session.execute(
            delete(MembershipRole).where(
                MembershipRole.membership_id == membership_id,
                MembershipRole.organization_id == organization_id,
            )
        )
        for role_id in role_ids:
            self._session.add(
                MembershipRole(
                    membership_id=membership_id,
                    organization_id=organization_id,
                    role_id=role_id,
                )
            )
        self._session.flush()

    def get_branch_ids_for_membership(self, membership_id: uuid.UUID) -> list[uuid.UUID]:
        stmt = select(MembershipBranchAccess.branch_id).where(
            MembershipBranchAccess.membership_id == membership_id
        )
        return list(self._session.execute(stmt).scalars().all())

    def set_branches(
        self,
        *,
        membership_id: uuid.UUID,
        organization_id: uuid.UUID,
        branch_ids: list[uuid.UUID],
    ) -> None:
        self._session.execute(
            delete(MembershipBranchAccess).where(
                MembershipBranchAccess.membership_id == membership_id,
                MembershipBranchAccess.organization_id == organization_id,
            )
        )
        for branch_id in branch_ids:
            self._session.add(
                MembershipBranchAccess(
                    membership_id=membership_id,
                    organization_id=organization_id,
                    branch_id=branch_id,
                )
            )
        self._session.flush()
