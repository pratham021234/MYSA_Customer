"""Server-side RBAC authorization engine and membership management service.

Every protected organization/branch/platform operation evaluates:
1. Authenticated active user and active session.
2. Platform admin privilege (requiring MFA when configured) OR active org membership.
3. Effective role permissions.
4. Organization scope and explicit branch scope (`all_branches` or granted branch IDs).
Only after ALL checks succeed does it return a scoped TenantContext for PostgreSQL RLS.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.core.tenant import TenantContext, apply_tenant_context
from app.models.identity import OrganizationMembership, Role, User
from app.models.organization import Branch
from app.repositories.identity import MembershipRepository, RoleRepository, UserRepository
from app.schemas.auth import MembershipResponse
from app.services.audit import AuditService


class AuthorizationService:
    """Centralized, fail-closed permission and scope evaluator."""

    def __init__(self, *, session: Session, settings: Settings) -> None:
        self._db = session
        self._settings = settings
        self._memberships = MembershipRepository(session)

    def authorize_platform(
        self,
        *,
        user: User,
        mfa_verified: bool,
        permission: str,
        request_id: str | None = None,
    ) -> TenantContext:
        del permission  # Platform admins hold full platform permissions.
        if not user.is_platform_admin:
            raise ForbiddenError("Platform administrator privileges are required.")
        if self._settings.REQUIRE_MFA_FOR_PLATFORM_ADMIN and not mfa_verified:
            raise ForbiddenError(
                "Multi-factor authentication is required for platform administrative actions.",
                code="mfa_required",
            )
        return TenantContext.for_platform(
            actor_type="user",
            user_id=user.id,
            actor_id=str(user.id),
            request_id=request_id,
        )

    def authorize_organization(
        self,
        *,
        user: User,
        mfa_verified: bool,
        organization_id: uuid.UUID,
        permission: str,
        request_id: str | None = None,
    ) -> TenantContext:
        # Platform admins may operate within an org scope when MFA-verified.
        if user.is_platform_admin:
            if self._settings.REQUIRE_MFA_FOR_PLATFORM_ADMIN and not mfa_verified:
                raise ForbiddenError(
                    "Multi-factor authentication is required for platform administrative actions.",
                    code="mfa_required",
                )
            return TenantContext.for_organization(
                organization_id,
                actor_type="user",
                user_id=user.id,
                actor_id=str(user.id),
                request_id=request_id,
            )

        ctx = TenantContext.for_organization(
            organization_id,
            actor_type="user",
            user_id=user.id,
            actor_id=str(user.id),
            request_id=request_id,
        )
        apply_tenant_context(self._db, ctx)

        membership = self._memberships.get_by_user_and_org(
            user_id=user.id, organization_id=organization_id
        )
        if membership is None or membership.status != "active":
            raise ForbiddenError("Active organization membership is required.")

        roles = self._memberships.get_roles_for_membership(membership.id)
        permissions = {p.code for role in roles for p in role.permissions}
        if permission not in permissions:
            raise ForbiddenError(f"Missing required permission: {permission}.")
        return ctx

    def authorize_branch(
        self,
        *,
        user: User,
        mfa_verified: bool,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        permission: str,
        request_id: str | None = None,
    ) -> TenantContext:
        org_ctx = self.authorize_organization(
            user=user,
            mfa_verified=mfa_verified,
            organization_id=organization_id,
            permission=permission,
            request_id=request_id,
        )
        if user.is_platform_admin:
            return TenantContext.for_branch(
                organization_id,
                branch_id,
                actor_type="user",
                user_id=user.id,
                actor_id=str(user.id),
                request_id=request_id,
            )

        membership = self._memberships.get_by_user_and_org(
            user_id=user.id, organization_id=organization_id
        )
        assert membership is not None
        if membership.all_branches:
            return org_ctx

        granted = set(self._memberships.get_branch_ids_for_membership(membership.id))
        if branch_id not in granted:
            raise ForbiddenError("You do not have access to this branch.")
        return TenantContext.for_branch(
            organization_id,
            branch_id,
            actor_type="user",
            user_id=user.id,
            actor_id=str(user.id),
            request_id=request_id,
        )


class MembershipService:
    """Manages organization memberships, role assignments, and branch access grants."""

    def __init__(self, session: Session) -> None:
        self._db = session
        self._users = UserRepository(session)
        self._roles = RoleRepository(session)
        self._memberships = MembershipRepository(session)
        self._audit = AuditService(session)

    def _serialize(self, membership: OrganizationMembership) -> MembershipResponse:
        user = self._users.get_by_id(membership.user_id)
        roles = self._memberships.get_roles_for_membership(membership.id)
        perms = sorted({p.code for role in roles for p in role.permissions})
        branch_ids = self._memberships.get_branch_ids_for_membership(membership.id)
        return MembershipResponse(
            id=membership.id,
            user_id=membership.user_id,
            user_email=user.email if user else "",
            user_full_name=user.full_name if user else "",
            organization_id=membership.organization_id,
            status=membership.status,  # type: ignore[arg-type]
            all_branches=membership.all_branches,
            roles=[r.key for r in roles],
            permissions=perms,
            branch_ids=branch_ids,
            invited_at=membership.invited_at,
            accepted_at=membership.accepted_at,
            revoked_at=membership.revoked_at,
        )

    def list_roles(self, *, context: TenantContext) -> list[Role]:
        apply_tenant_context(self._db, context)
        return self._roles.list_visible()

    def list_memberships(
        self, *, context: TenantContext, organization_id: uuid.UUID
    ) -> list[MembershipResponse]:
        apply_tenant_context(self._db, context)
        items = self._memberships.list_for_org(organization_id)
        return [self._serialize(item) for item in items]

    def invite_member(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        email: str,
        role_keys: list[str],
        all_branches: bool,
        branch_ids: list[uuid.UUID],
    ) -> MembershipResponse:
        # Look up global identity under auth scope first, then switch strictly to org scope.
        apply_tenant_context(self._db, TenantContext.for_auth(user_id=context.user_id))
        target_user = self._users.get_by_email(email.strip().lower())
        if target_user is None:
            raise NotFoundError("No registered MYSA account found for that email address.")

        apply_tenant_context(self._db, context)
        if (
            self._memberships.get_by_user_and_org(
                user_id=target_user.id, organization_id=organization_id
            )
            is not None
        ):
            raise ConflictError("This user already has a membership in this organization.")

        roles = self._roles.get_by_keys(organization_id=organization_id, keys=role_keys)
        if len(roles) != len(set(role_keys)):
            raise NotFoundError("One or more specified roles do not exist in this organization.")
        if any(role.scope_level == "platform" for role in roles):
            raise ForbiddenError("Platform roles cannot be assigned via organization memberships.")

        self._validate_org_branches(organization_id=organization_id, branch_ids=branch_ids)

        membership = OrganizationMembership(
            user_id=target_user.id,
            organization_id=organization_id,
            status="invited",
            all_branches=all_branches,
            invited_by_user_id=context.user_id,
        )
        try:
            self._memberships.add(membership)
            self._memberships.set_roles(
                membership_id=membership.id,
                organization_id=organization_id,
                role_ids=[r.id for r in roles],
            )
            if not all_branches and branch_ids:
                self._memberships.set_branches(
                    membership_id=membership.id,
                    organization_id=organization_id,
                    branch_ids=branch_ids,
                )
            self._audit.record(
                context=context,
                action="membership.invited",
                entity_type="organization_membership",
                entity_id=membership.id,
                organization_id=organization_id,
                metadata={
                    "target_user_id": str(target_user.id),
                    "roles": sorted(r.key for r in roles),
                    "all_branches": all_branches,
                    "branch_count": len(branch_ids),
                },
            )
            self._db.commit()
            return self._serialize(membership)
        except IntegrityError as exc:
            self._db.rollback()
            raise ConflictError("Membership could not be created due to a constraint.") from exc

    def accept_invitation(
        self,
        *,
        user_id: uuid.UUID,
        organization_id: uuid.UUID,
        membership_id: uuid.UUID,
        request_id: str | None = None,
    ) -> MembershipResponse:
        auth_ctx = TenantContext.for_auth(user_id=user_id, request_id=request_id)
        apply_tenant_context(self._db, auth_ctx)
        membership = self._memberships.get_by_id(
            organization_id=organization_id, membership_id=membership_id
        )
        if membership is None or membership.user_id != user_id:
            raise NotFoundError("Invitation not found.")
        if membership.status != "invited":
            raise ConflictError("Membership invitation is no longer pending.")

        now = datetime.now(UTC)
        membership.status = "active"
        membership.accepted_at = now
        self._db.flush()

        # Audit inside the organization scope after accepting.
        org_ctx = TenantContext.for_organization(
            organization_id,
            actor_type="user",
            user_id=user_id,
            request_id=request_id,
        )
        apply_tenant_context(self._db, org_ctx)
        self._audit.record(
            context=org_ctx,
            action="membership.accepted",
            entity_type="organization_membership",
            entity_id=membership.id,
            organization_id=organization_id,
        )
        self._db.commit()
        return self._serialize(membership)

    def update_membership(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        membership_id: uuid.UUID,
        status: str | None,
        role_keys: list[str] | None,
        all_branches: bool | None,
        branch_ids: list[uuid.UUID] | None,
    ) -> MembershipResponse:
        apply_tenant_context(self._db, context)
        membership = self._memberships.get_by_id(
            organization_id=organization_id, membership_id=membership_id
        )
        if membership is None:
            raise NotFoundError("Membership not found.")

        changed: list[str] = []
        now = datetime.now(UTC)

        if status is not None and status != membership.status:
            membership.status = status
            if status == "revoked":
                membership.revoked_at = now
            elif status == "active" and membership.accepted_at is None:
                membership.accepted_at = now
            changed.append("status")

        if role_keys is not None:
            roles = self._roles.get_by_keys(organization_id=organization_id, keys=role_keys)
            if len(roles) != len(set(role_keys)):
                raise NotFoundError("One or more specified roles do not exist.")
            if any(role.scope_level == "platform" for role in roles):
                raise ForbiddenError("Platform roles cannot be assigned via org memberships.")
            self._memberships.set_roles(
                membership_id=membership.id,
                organization_id=organization_id,
                role_ids=[r.id for r in roles],
            )
            changed.append("roles")

        if all_branches is not None and all_branches != membership.all_branches:
            membership.all_branches = all_branches
            changed.append("all_branches")

        if branch_ids is not None:
            self._validate_org_branches(organization_id=organization_id, branch_ids=branch_ids)
            self._memberships.set_branches(
                membership_id=membership.id,
                organization_id=organization_id,
                branch_ids=branch_ids,
            )
            changed.append("branch_ids")

        if changed:
            action = "membership.revoked" if status == "revoked" else "membership.updated"
            self._audit.record(
                context=context,
                action=action,
                entity_type="organization_membership",
                entity_id=membership.id,
                organization_id=organization_id,
                metadata={"changed_fields": changed},
            )
            self._db.commit()

        return self._serialize(membership)

    def _validate_org_branches(
        self, *, organization_id: uuid.UUID, branch_ids: list[uuid.UUID]
    ) -> None:
        if not branch_ids:
            return
        for bid in set(branch_ids):
            branch = self._db.get(Branch, bid)
            if branch is None or branch.organization_id != organization_id:
                raise NotFoundError("One or more branches do not belong to this organization.")
