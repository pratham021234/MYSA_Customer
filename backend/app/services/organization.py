"""Business services for Organization, Brand, and Branch lifecycle management.

Every database operation binds explicit transaction-local PostgreSQL tenant context
via apply_tenant_context() before querying or mutating records, and writes an
immutable audit event inside the exact same transaction.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import ConflictError, ForbiddenError, NotFoundError
from app.core.tenant import TenantContext, apply_tenant_context
from app.models.organization import Branch, Brand, Organization
from app.repositories.organization import (
    BranchRepository,
    BrandRepository,
    OrganizationRepository,
)
from app.schemas.organization import (
    BranchCreate,
    BranchUpdate,
    BrandCreate,
    BrandUpdate,
    OrganizationCreate,
    OrganizationUpdate,
)
from app.services.audit import AuditService


class OrganizationService:
    """Encapsulates tenant-safe persistence, validation, and auditing for tenancy entities."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._orgs = OrganizationRepository(session)
        self._brands = BrandRepository(session)
        self._branches = BranchRepository(session)
        self._audit = AuditService(session)

    # ---- Organizations ----

    def create_organization(
        self,
        *,
        context: TenantContext,
        payload: OrganizationCreate,
    ) -> Organization:
        if context.scope != "platform":
            raise ForbiddenError("Only platform-scoped context may create organizations.")

        apply_tenant_context(self._session, context)
        organization = Organization(
            legal_name=payload.legal_name,
            display_name=payload.display_name,
            slug=payload.slug,
            country_code=payload.country_code,
            timezone=payload.timezone,
            contact_email=payload.contact_email,
            contact_phone=payload.contact_phone,
        )
        try:
            self._orgs.add(organization)
            self._audit.record(
                context=context,
                action="organization.created",
                entity_type="organization",
                entity_id=organization.id,
                organization_id=organization.id,
                metadata={"slug": organization.slug, "status": organization.status},
            )
            self._session.commit()
            return organization
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError("An organization with this slug already exists.") from exc

    def list_organizations(
        self,
        *,
        context: TenantContext,
        limit: int,
        offset: int,
    ) -> tuple[list[Organization], int]:
        if context.scope != "platform":
            raise ForbiddenError("Only platform-scoped context may list all organizations.")
        apply_tenant_context(self._session, context)
        return self._orgs.list_paginated(limit=limit, offset=offset)

    def get_organization(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
    ) -> Organization:
        effective = self._resolve_org_scope(context, organization_id)
        apply_tenant_context(self._session, effective)
        org = self._orgs.get_by_id(organization_id)
        if org is None:
            raise NotFoundError("Organization not found.")
        return org

    def update_organization(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        payload: OrganizationUpdate,
    ) -> Organization:
        effective = self._resolve_org_scope(context, organization_id)
        apply_tenant_context(self._session, effective)
        org = self._orgs.get_by_id(organization_id)
        if org is None:
            raise NotFoundError("Organization not found.")

        updates = payload.model_dump(exclude_unset=True)
        changed_fields: list[str] = []
        status_change: dict[str, str] | None = None

        for field_name, value in updates.items():
            if field_name == "status" and value != org.status:
                status_change = {"from": org.status, "to": value}
                org.status = value
                org.archived_at = datetime.now(UTC) if value == "archived" else None
                changed_fields.append(field_name)
            elif getattr(org, field_name) != value:
                setattr(org, field_name, value)
                changed_fields.append(field_name)

        if changed_fields:
            try:
                self._session.flush()
                action = (
                    "organization.status_changed"
                    if status_change is not None and changed_fields == ["status"]
                    else "organization.updated"
                )
                self._audit.record(
                    context=effective,
                    action=action,
                    entity_type="organization",
                    entity_id=org.id,
                    organization_id=org.id,
                    metadata={
                        "changed_fields": changed_fields,
                        **({"status_change": status_change} if status_change else {}),
                    },
                )
                self._session.commit()
            except IntegrityError as exc:
                self._session.rollback()
                raise ConflictError(
                    "Organization update violated a uniqueness constraint."
                ) from exc
        return org

    # ---- Brands ----

    def create_brand(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        payload: BrandCreate,
    ) -> Brand:
        effective = self._resolve_org_scope(context, organization_id)
        apply_tenant_context(self._session, effective)

        if self._orgs.get_by_id(organization_id) is None:
            raise NotFoundError("Organization not found.")

        brand = Brand(
            organization_id=organization_id,
            name=payload.name,
            slug=payload.slug,
            description=payload.description,
            branding_settings=payload.branding_settings,
        )
        try:
            self._brands.add(brand)
            self._audit.record(
                context=effective,
                action="brand.created",
                entity_type="brand",
                entity_id=brand.id,
                organization_id=organization_id,
                metadata={"slug": brand.slug, "status": brand.status},
            )
            self._session.commit()
            return brand
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(
                "A brand with this slug already exists in the organization."
            ) from exc

    def list_brands(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        limit: int,
        offset: int,
    ) -> tuple[list[Brand], int]:
        effective = self._resolve_org_scope(context, organization_id)
        apply_tenant_context(self._session, effective)
        if self._orgs.get_by_id(organization_id) is None:
            raise NotFoundError("Organization not found.")
        return self._brands.list_by_organization(
            organization_id=organization_id,
            limit=limit,
            offset=offset,
        )

    def get_brand(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        brand_id: uuid.UUID,
    ) -> Brand:
        effective = self._resolve_org_scope(context, organization_id)
        apply_tenant_context(self._session, effective)
        brand = self._brands.get_by_id(organization_id=organization_id, brand_id=brand_id)
        if brand is None:
            raise NotFoundError("Brand not found.")
        return brand

    def update_brand(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        brand_id: uuid.UUID,
        payload: BrandUpdate,
    ) -> Brand:
        effective = self._resolve_org_scope(context, organization_id)
        apply_tenant_context(self._session, effective)
        brand = self._brands.get_by_id(organization_id=organization_id, brand_id=brand_id)
        if brand is None:
            raise NotFoundError("Brand not found.")

        updates = payload.model_dump(exclude_unset=True)
        changed_fields: list[str] = []
        status_change: dict[str, str] | None = None

        for field_name, value in updates.items():
            if field_name == "status" and value != brand.status:
                status_change = {"from": brand.status, "to": value}
                brand.status = value
                brand.archived_at = datetime.now(UTC) if value == "archived" else None
                changed_fields.append(field_name)
            elif getattr(brand, field_name) != value:
                setattr(brand, field_name, value)
                changed_fields.append(field_name)

        if changed_fields:
            try:
                self._session.flush()
                action = (
                    "brand.status_changed"
                    if status_change is not None and changed_fields == ["status"]
                    else "brand.updated"
                )
                self._audit.record(
                    context=effective,
                    action=action,
                    entity_type="brand",
                    entity_id=brand.id,
                    organization_id=organization_id,
                    metadata={
                        "changed_fields": changed_fields,
                        **({"status_change": status_change} if status_change else {}),
                    },
                )
                self._session.commit()
            except IntegrityError as exc:
                self._session.rollback()
                raise ConflictError("Brand update violated a constraint.") from exc
        return brand

    # ---- Branches ----

    def create_branch(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        brand_id: uuid.UUID,
        payload: BranchCreate,
    ) -> Branch:
        effective = self._resolve_org_scope(context, organization_id)
        apply_tenant_context(self._session, effective)

        # Verify brand belongs to the target organization (also enforced by composite FK).
        brand = self._brands.get_by_id(organization_id=organization_id, brand_id=brand_id)
        if brand is None:
            raise NotFoundError("Brand not found in this organization.")

        branch = Branch(
            organization_id=organization_id,
            brand_id=brand_id,
            name=payload.name,
            branch_code=payload.branch_code,
            address_line_1=payload.address_line_1,
            address_line_2=payload.address_line_2,
            city=payload.city,
            state_region=payload.state_region,
            postal_code=payload.postal_code,
            country_code=payload.country_code,
            timezone=payload.timezone,
            currency_code=payload.currency_code,
            tax_registration_number=payload.tax_registration_number,
            business_registration_number=payload.business_registration_number,
            contact_email=payload.contact_email,
            contact_phone=payload.contact_phone,
        )
        try:
            self._branches.add(branch)
            self._audit.record(
                context=effective,
                action="branch.created",
                entity_type="branch",
                entity_id=branch.id,
                organization_id=organization_id,
                branch_id=branch.id,
                metadata={
                    "brand_id": str(brand_id),
                    "branch_code": branch.branch_code,
                    "status": branch.status,
                },
            )
            self._session.commit()
            return branch
        except IntegrityError as exc:
            self._session.rollback()
            raise ConflictError(
                "A branch with this branch_code already exists in the organization."
            ) from exc

    def list_branches(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        brand_id: uuid.UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Branch], int]:
        effective = self._resolve_org_scope(context, organization_id)
        apply_tenant_context(self._session, effective)
        if self._orgs.get_by_id(organization_id) is None:
            raise NotFoundError("Organization not found.")
        return self._branches.list_by_organization(
            organization_id=organization_id,
            brand_id=brand_id,
            limit=limit,
            offset=offset,
        )

    def get_branch(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
    ) -> Branch:
        effective = self._resolve_org_scope(context, organization_id)
        apply_tenant_context(self._session, effective)
        branch = self._branches.get_by_id(organization_id=organization_id, branch_id=branch_id)
        if branch is None:
            raise NotFoundError("Branch not found.")
        return branch

    def update_branch(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        payload: BranchUpdate,
    ) -> Branch:
        effective = self._resolve_org_scope(context, organization_id)
        apply_tenant_context(self._session, effective)
        branch = self._branches.get_by_id(organization_id=organization_id, branch_id=branch_id)
        if branch is None:
            raise NotFoundError("Branch not found.")

        updates = payload.model_dump(exclude_unset=True)
        changed_fields: list[str] = []
        status_change: dict[str, str] | None = None

        for field_name, value in updates.items():
            if field_name == "status" and value != branch.status:
                status_change = {"from": branch.status, "to": value}
                branch.status = value
                branch.archived_at = datetime.now(UTC) if value == "archived" else None
                changed_fields.append(field_name)
            elif getattr(branch, field_name) != value:
                setattr(branch, field_name, value)
                changed_fields.append(field_name)

        if changed_fields:
            try:
                self._session.flush()
                action = (
                    "branch.status_changed"
                    if status_change is not None and changed_fields == ["status"]
                    else "branch.updated"
                )
                self._audit.record(
                    context=effective,
                    action=action,
                    entity_type="branch",
                    entity_id=branch.id,
                    organization_id=organization_id,
                    branch_id=branch.id,
                    metadata={
                        "changed_fields": changed_fields,
                        **({"status_change": status_change} if status_change else {}),
                    },
                )
                self._session.commit()
            except IntegrityError as exc:
                self._session.rollback()
                raise ConflictError("Branch update violated a constraint.") from exc
        return branch

    @staticmethod
    def _resolve_org_scope(context: TenantContext, organization_id: uuid.UUID) -> TenantContext:
        """Bind queries to the target organization/branch scope so RLS enforces isolation."""
        if context.scope == "platform":
            return TenantContext.for_organization(
                organization_id,
                actor_type=context.actor_type,
                user_id=context.user_id,
                actor_id=context.actor_id,
                request_id=context.request_id,
            )
        if (
            context.scope in {"organization", "branch"}
            and context.organization_id == organization_id
        ):
            return context
        raise NotFoundError("Organization not found.")
