"""Session-bound repositories for Organization, Brand, and Branch entities.

All queries execute within a transaction whose PostgreSQL tenant context has already
been applied via apply_tenant_context(). Explicit WHERE filters complement (never
replace) PostgreSQL Row-Level Security policies as defense in depth.
"""

from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.organization import Branch, Brand, Organization


class OrganizationRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, organization: Organization) -> Organization:
        self._session.add(organization)
        self._session.flush()
        return organization

    def get_by_id(self, organization_id: uuid.UUID) -> Organization | None:
        stmt = select(Organization).where(Organization.id == organization_id)
        return self._session.execute(stmt).scalar_one_or_none()

    def list_paginated(self, *, limit: int, offset: int) -> tuple[list[Organization], int]:
        total = self._session.execute(
            select(func.count()).select_from(Organization)
        ).scalar_one()
        stmt = (
            select(Organization)
            .order_by(Organization.created_at.desc(), Organization.id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self._session.execute(stmt).scalars().all())
        return items, total


class BrandRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, brand: Brand) -> Brand:
        self._session.add(brand)
        self._session.flush()
        return brand

    def get_by_id(
        self,
        *,
        organization_id: uuid.UUID,
        brand_id: uuid.UUID,
    ) -> Brand | None:
        stmt = select(Brand).where(
            Brand.organization_id == organization_id,
            Brand.id == brand_id,
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def list_by_organization(
        self,
        *,
        organization_id: uuid.UUID,
        limit: int,
        offset: int,
    ) -> tuple[list[Brand], int]:
        total = self._session.execute(
            select(func.count()).select_from(Brand).where(Brand.organization_id == organization_id)
        ).scalar_one()
        stmt = (
            select(Brand)
            .where(Brand.organization_id == organization_id)
            .order_by(Brand.created_at.desc(), Brand.id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self._session.execute(stmt).scalars().all())
        return items, total


class BranchRepository:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(self, branch: Branch) -> Branch:
        self._session.add(branch)
        self._session.flush()
        return branch

    def get_by_id(
        self,
        *,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
    ) -> Branch | None:
        stmt = select(Branch).where(
            Branch.organization_id == organization_id,
            Branch.id == branch_id,
        )
        return self._session.execute(stmt).scalar_one_or_none()

    def list_by_organization(
        self,
        *,
        organization_id: uuid.UUID,
        brand_id: uuid.UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Branch], int]:
        conditions = [Branch.organization_id == organization_id]
        if brand_id is not None:
            conditions.append(Branch.brand_id == brand_id)

        total = self._session.execute(
            select(func.count()).select_from(Branch).where(*conditions)
        ).scalar_one()
        stmt = (
            select(Branch)
            .where(*conditions)
            .order_by(Branch.created_at.desc(), Branch.id.asc())
            .limit(limit)
            .offset(offset)
        )
        items = list(self._session.execute(stmt).scalars().all())
        return items, total
