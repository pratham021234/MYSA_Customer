"""Service layer for the WHITE Menu & Catalog Management domain.

Enforces:
- Transaction-scoped TenantContext + PostgreSQL FORCE ROW LEVEL SECURITY.
- Optimistic concurrency (`expected_version` -> 409 `version_conflict`).
- Exact Decimal pricing (no float math) and non-ambiguous base vs. variant pricing.
- Category parent cycle checks and same-menu/same-org invariants.
- Modifier selection-rule validation (required/min/max/single/multiple).
- Atomic transactional publishing (`SELECT ... FOR UPDATE`) producing immutable
  `menu_versions` snapshots so drafts never alter live published versions.
- Append-only `AuditService` records for every catalog mutation.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.tenant import TenantContext, apply_tenant_context
from app.models.menu import (
    Menu,
    MenuBranchAssignment,
    MenuCategory,
    MenuItem,
    MenuItemBranchOverride,
    MenuItemModifierGroup,
    MenuItemVariant,
    MenuVersion,
    ModifierGroup,
    ModifierOption,
)
from app.models.organization import Branch
from app.models.venue import StorageAsset
from app.schemas.menu import (
    BranchOverrideResponse,
    BranchOverrideUpsertRequest,
    CategoryCreateRequest,
    CategoryReorderRequest,
    CategoryResponse,
    CategoryUpdateRequest,
    ItemModifierGroupsReplaceRequest,
    ItemVariantsReplaceRequest,
    MenuBranchAssignmentResponse,
    MenuBranchAssignmentsUpdateRequest,
    MenuCreateRequest,
    MenuItemCreateRequest,
    MenuItemResponse,
    MenuItemUpdateRequest,
    MenuPreviewResponse,
    MenuResponse,
    MenuUpdateRequest,
    MenuValidationIssue,
    MenuVersionDetailResponse,
    ModifierGroupCreateRequest,
    ModifierGroupResponse,
    ModifierGroupUpdateRequest,
    ModifierOptionResponse,
    ModifierOptionsReplaceRequest,
    VariantResponse,
)
from app.schemas.venue import StorageAssetResponse
from app.services.audit import AuditService
from app.services.storage import StorageProvider


def _money_str(value: Decimal | None) -> str | None:
    if value is None:
        return None
    return f"{value.quantize(Decimal('0.01'))}"


def _version_conflict(entity_label: str, expected: int, actual: int) -> AppError:
    return AppError(
        code="version_conflict",
        message=(
            f"{entity_label} was modified by another request "
            f"(expected version {expected}, current version {actual}). Reload and retry."
        ),
        status_code=409,
    )


def _archived_conflict(entity_label: str) -> AppError:
    return AppError(
        code="resource_archived",
        message=f"Archived {entity_label} cannot be modified.",
        status_code=409,
    )


class MenuService:
    """Transactional business logic for menus, categories, items, modifiers, and publishing."""

    def __init__(self, session: Session) -> None:
        self._db = session
        self._audit = AuditService(session)

    # --- Helpers ---

    def _actor_uuid(self, context: TenantContext) -> uuid.UUID | None:
        return context.user_id

    def _get_menu(
        self,
        *,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        for_update: bool = False,
    ) -> Menu:
        stmt = select(Menu).where(
            Menu.id == menu_id,
            Menu.organization_id == organization_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        menu = self._db.execute(stmt).scalar_one_or_none()
        if menu is None:
            raise NotFoundError("Menu was not found.")
        return menu

    def _get_category(
        self,
        *,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        category_id: uuid.UUID,
    ) -> MenuCategory:
        cat = self._db.execute(
            select(MenuCategory).where(
                MenuCategory.id == category_id,
                MenuCategory.menu_id == menu_id,
                MenuCategory.organization_id == organization_id,
            )
        ).scalar_one_or_none()
        if cat is None:
            raise NotFoundError("Menu category was not found.")
        return cat

    def _get_item(
        self,
        *,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        item_id: uuid.UUID,
        for_update: bool = False,
    ) -> MenuItem:
        stmt = select(MenuItem).where(
            MenuItem.id == item_id,
            MenuItem.menu_id == menu_id,
            MenuItem.organization_id == organization_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        item = self._db.execute(stmt).scalar_one_or_none()
        if item is None:
            raise NotFoundError("Menu item was not found.")
        return item

    def _get_modifier_group(
        self,
        *,
        organization_id: uuid.UUID,
        group_id: uuid.UUID,
    ) -> ModifierGroup:
        grp = self._db.execute(
            select(ModifierGroup).where(
                ModifierGroup.id == group_id,
                ModifierGroup.organization_id == organization_id,
            )
        ).scalar_one_or_none()
        if grp is None:
            raise NotFoundError("Modifier group was not found.")
        return grp

    def _assigned_branch_map(
        self, *, organization_id: uuid.UUID, menu_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, list[uuid.UUID]]:
        if not menu_ids:
            return {}
        rows = self._db.execute(
            select(MenuBranchAssignment.menu_id, MenuBranchAssignment.branch_id)
            .where(
                MenuBranchAssignment.organization_id == organization_id,
                MenuBranchAssignment.menu_id.in_(menu_ids),
                MenuBranchAssignment.is_active.is_(True),
            )
            .order_by(MenuBranchAssignment.display_order.asc())
        ).all()
        mapping: dict[uuid.UUID, list[uuid.UUID]] = {}
        for mid, bid in rows:
            mapping.setdefault(mid, []).append(bid)
        return mapping

    def _to_menu_response(self, menu: Menu, assigned_branch_ids: list[uuid.UUID]) -> MenuResponse:
        resp = MenuResponse.model_validate(menu)
        resp.assigned_branch_ids = assigned_branch_ids
        return resp

    def _load_modifier_groups_with_options(
        self, *, organization_id: uuid.UUID, group_ids: list[uuid.UUID]
    ) -> dict[uuid.UUID, ModifierGroupResponse]:
        if not group_ids:
            return {}
        groups = (
            self._db.execute(
                select(ModifierGroup).where(
                    ModifierGroup.organization_id == organization_id,
                    ModifierGroup.id.in_(group_ids),
                )
            )
            .scalars()
            .all()
        )
        options = (
            self._db.execute(
                select(ModifierOption)
                .where(
                    ModifierOption.organization_id == organization_id,
                    ModifierOption.modifier_group_id.in_(group_ids),
                )
                .order_by(ModifierOption.display_order.asc(), ModifierOption.name.asc())
            )
            .scalars()
            .all()
        )
        opts_by_group: dict[uuid.UUID, list[ModifierOptionResponse]] = {}
        for opt in options:
            opts_by_group.setdefault(opt.modifier_group_id, []).append(
                ModifierOptionResponse.model_validate(opt)
            )
        result: dict[uuid.UUID, ModifierGroupResponse] = {}
        for grp in groups:
            model = ModifierGroupResponse.model_validate(grp)
            model.options = opts_by_group.get(grp.id, [])
            result[grp.id] = model
        return result

    def _hydrate_items(
        self, *, organization_id: uuid.UUID, items: list[MenuItem]
    ) -> list[MenuItemResponse]:
        if not items:
            return []
        item_ids = [i.id for i in items]
        variants = (
            self._db.execute(
                select(MenuItemVariant)
                .where(
                    MenuItemVariant.organization_id == organization_id,
                    MenuItemVariant.item_id.in_(item_ids),
                )
                .order_by(MenuItemVariant.display_order.asc(), MenuItemVariant.name.asc())
            )
            .scalars()
            .all()
        )
        links = (
            self._db.execute(
                select(MenuItemModifierGroup)
                .where(
                    MenuItemModifierGroup.organization_id == organization_id,
                    MenuItemModifierGroup.item_id.in_(item_ids),
                )
                .order_by(MenuItemModifierGroup.display_order.asc())
            )
            .scalars()
            .all()
        )
        overrides = (
            self._db.execute(
                select(MenuItemBranchOverride).where(
                    MenuItemBranchOverride.organization_id == organization_id,
                    MenuItemBranchOverride.item_id.in_(item_ids),
                )
            )
            .scalars()
            .all()
        )

        var_map: dict[uuid.UUID, list[VariantResponse]] = {}
        for v in variants:
            var_map.setdefault(v.item_id, []).append(VariantResponse.model_validate(v))

        group_ids = list({lnk.modifier_group_id for lnk in links})
        group_map = self._load_modifier_groups_with_options(
            organization_id=organization_id, group_ids=group_ids
        )
        link_map: dict[uuid.UUID, list[ModifierGroupResponse]] = {}
        for lnk in links:
            grp_resp = group_map.get(lnk.modifier_group_id)
            if grp_resp is not None:
                link_map.setdefault(lnk.item_id, []).append(grp_resp)

        ovr_map: dict[uuid.UUID, list[MenuItemBranchOverride]] = {}
        for ovr in overrides:
            ovr_map.setdefault(ovr.item_id, []).append(ovr)

        hydrated: list[MenuItemResponse] = []
        for item in items:
            resp = MenuItemResponse.model_validate(item)
            resp.variants = var_map.get(item.id, [])
            resp.modifier_groups = link_map.get(item.id, [])
            resp.branch_overrides = ovr_map.get(item.id, [])  # type: ignore[assignment]
            hydrated.append(resp)
        return hydrated

    def _validate_parent_category(
        self,
        *,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        parent_id: uuid.UUID | None,
        current_id: uuid.UUID | None = None,
    ) -> None:
        if parent_id is None:
            return
        if current_id is not None and parent_id == current_id:
            raise AppError(
                code="invalid_category_parent",
                message="A category cannot be its own parent.",
                status_code=422,
            )
        parent = self._get_category(
            organization_id=organization_id, menu_id=menu_id, category_id=parent_id
        )
        if current_id is None:
            return
        # Walk up ancestors to prevent cycles.
        visited: set[uuid.UUID] = {current_id}
        cursor: MenuCategory | None = parent
        while cursor is not None:
            if cursor.id in visited:
                raise AppError(
                    code="category_cycle",
                    message="Parent category assignment would create a cycle.",
                    status_code=422,
                )
            visited.add(cursor.id)
            if cursor.parent_category_id is None:
                break
            cursor = self._db.execute(
                select(MenuCategory).where(
                    MenuCategory.id == cursor.parent_category_id,
                    MenuCategory.menu_id == menu_id,
                    MenuCategory.organization_id == organization_id,
                )
            ).scalar_one_or_none()

    # --- Menus ---

    def list_menus(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        status_filter: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[MenuResponse], int]:
        apply_tenant_context(self._db, context)
        filters = [Menu.organization_id == organization_id]
        if status_filter:
            filters.append(Menu.status == status_filter)
        total = int(
            self._db.execute(select(func.count(Menu.id)).where(*filters)).scalar_one()
        )
        menus = list(
            self._db.execute(
                select(Menu)
                .where(*filters)
                .order_by(Menu.display_order.asc(), Menu.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )
        branch_map = self._assigned_branch_map(
            organization_id=organization_id, menu_ids=[m.id for m in menus]
        )
        return [self._to_menu_response(m, branch_map.get(m.id, [])) for m in menus], total

    def get_menu(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
    ) -> MenuResponse:
        apply_tenant_context(self._db, context)
        menu = self._get_menu(organization_id=organization_id, menu_id=menu_id)
        branch_map = self._assigned_branch_map(
            organization_id=organization_id, menu_ids=[menu.id]
        )
        return self._to_menu_response(menu, branch_map.get(menu.id, []))

    def create_menu(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        payload: MenuCreateRequest,
    ) -> MenuResponse:
        apply_tenant_context(self._db, context)
        actor = self._actor_uuid(context)
        menu = Menu(
            organization_id=organization_id,
            name=payload.name,
            description=payload.description,
            menu_type=payload.menu_type,
            status="draft",
            display_order=payload.display_order,
            locale=payload.locale.strip(),
            timezone=payload.timezone,
            currency_code=payload.currency_code,
            version=1,
            created_by_user_id=actor,
            updated_by_user_id=actor,
        )
        self._db.add(menu)
        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.created",
            entity_type="menu",
            entity_id=menu.id,
            organization_id=organization_id,
            metadata={"name": menu.name, "menu_type": menu.menu_type},
        )
        self._db.flush()
        self._db.refresh(menu)
        result = self._to_menu_response(menu, [])
        self._db.commit()
        return result

    def update_menu(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        payload: MenuUpdateRequest,
    ) -> MenuResponse:
        apply_tenant_context(self._db, context)
        menu = self._get_menu(organization_id=organization_id, menu_id=menu_id, for_update=True)
        if menu.status == "archived":
            raise _archived_conflict("menu")
        if menu.version != payload.expected_version:
            raise _version_conflict("Menu", payload.expected_version, menu.version)

        fields = payload.model_fields_set - {"expected_version"}
        changed: list[str] = []
        for field in fields:
            val = getattr(payload, field)
            if (
                field
                in {"name", "menu_type", "display_order", "locale", "timezone", "currency_code"}
                and val is None
            ):
                continue
            setattr(menu, field, val)
            changed.append(field)
        menu.version += 1
        menu.updated_by_user_id = self._actor_uuid(context)
        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.updated",
            entity_type="menu",
            entity_id=menu.id,
            organization_id=organization_id,
            metadata={"changed_fields": sorted(changed), "version": menu.version},
        )
        self._db.flush()
        self._db.refresh(menu)
        branch_map = self._assigned_branch_map(
            organization_id=organization_id, menu_ids=[menu.id]
        )
        result = self._to_menu_response(menu, branch_map.get(menu.id, []))
        self._db.commit()
        return result

    def archive_menu(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        expected_version: int,
    ) -> MenuResponse:
        apply_tenant_context(self._db, context)
        menu = self._get_menu(organization_id=organization_id, menu_id=menu_id, for_update=True)
        if menu.status == "archived":
            raise _archived_conflict("menu")
        if menu.version != expected_version:
            raise _version_conflict("Menu", expected_version, menu.version)

        menu.status = "archived"
        menu.archived_at = datetime.now(UTC)
        menu.version += 1
        menu.updated_by_user_id = self._actor_uuid(context)
        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.archived",
            entity_type="menu",
            entity_id=menu.id,
            organization_id=organization_id,
            metadata={"version": menu.version},
        )
        self._db.flush()
        self._db.refresh(menu)
        branch_map = self._assigned_branch_map(
            organization_id=organization_id, menu_ids=[menu.id]
        )
        result = self._to_menu_response(menu, branch_map.get(menu.id, []))
        self._db.commit()
        return result

    # --- Branch assignments ---

    def list_branch_assignments(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
    ) -> list[MenuBranchAssignment]:
        apply_tenant_context(self._db, context)
        self._get_menu(organization_id=organization_id, menu_id=menu_id)
        return list(
            self._db.execute(
                select(MenuBranchAssignment)
                .where(
                    MenuBranchAssignment.organization_id == organization_id,
                    MenuBranchAssignment.menu_id == menu_id,
                )
                .order_by(MenuBranchAssignment.display_order.asc())
            )
            .scalars()
            .all()
        )

    def replace_branch_assignments(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        payload: MenuBranchAssignmentsUpdateRequest,
    ) -> list[MenuBranchAssignmentResponse]:
        apply_tenant_context(self._db, context)
        menu = self._get_menu(organization_id=organization_id, menu_id=menu_id, for_update=True)
        if menu.status == "archived":
            raise _archived_conflict("menu")

        requested_ids = [a.branch_id for a in payload.assignments]
        if len(set(requested_ids)) != len(requested_ids):
            raise AppError(
                code="duplicate_branch",
                message="Duplicate branch IDs in assignment request.",
                status_code=422,
            )

        if requested_ids:
            valid_branches = set(
                self._db.execute(
                    select(Branch.id).where(
                        Branch.organization_id == organization_id,
                        Branch.id.in_(requested_ids),
                    )
                )
                .scalars()
                .all()
            )
            missing = [str(bid) for bid in requested_ids if bid not in valid_branches]
            if missing:
                raise AppError(
                    code="invalid_branch",
                    message="One or more branches do not belong to this organization.",
                    status_code=422,
                )

        existing = {
            row.branch_id: row
            for row in self._db.execute(
                select(MenuBranchAssignment).where(
                    MenuBranchAssignment.organization_id == organization_id,
                    MenuBranchAssignment.menu_id == menu_id,
                )
            )
            .scalars()
            .all()
        }
        desired_set = set(requested_ids)
        for bid, row in list(existing.items()):
            if bid not in desired_set:
                self._db.delete(row)

        for item in payload.assignments:
            row = existing.get(item.branch_id)
            if row is None:
                row = MenuBranchAssignment(
                    organization_id=organization_id,
                    menu_id=menu_id,
                    branch_id=item.branch_id,
                    is_active=item.is_active,
                    display_order=item.display_order,
                )
                self._db.add(row)
            else:
                row.is_active = item.is_active
                row.display_order = item.display_order

        menu.version += 1
        menu.updated_by_user_id = self._actor_uuid(context)
        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.branch_assigned",
            entity_type="menu",
            entity_id=menu.id,
            organization_id=organization_id,
            metadata={"branch_ids": [str(bid) for bid in requested_ids]},
        )
        rows = list(
            self._db.execute(
                select(MenuBranchAssignment)
                .where(
                    MenuBranchAssignment.organization_id == organization_id,
                    MenuBranchAssignment.menu_id == menu_id,
                )
                .order_by(MenuBranchAssignment.display_order.asc())
            )
            .scalars()
            .all()
        )
        result = [MenuBranchAssignmentResponse.model_validate(r) for r in rows]
        self._db.commit()
        return result

    # --- Categories ---

    def list_categories(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        include_archived: bool = False,
    ) -> list[MenuCategory]:
        apply_tenant_context(self._db, context)
        self._get_menu(organization_id=organization_id, menu_id=menu_id)
        stmt = select(MenuCategory).where(
            MenuCategory.organization_id == organization_id,
            MenuCategory.menu_id == menu_id,
        )
        if not include_archived:
            stmt = stmt.where(MenuCategory.status != "archived")
        stmt = stmt.order_by(MenuCategory.display_order.asc(), MenuCategory.name.asc())
        return list(self._db.execute(stmt).scalars().all())

    def create_category(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        payload: CategoryCreateRequest,
    ) -> CategoryResponse:
        apply_tenant_context(self._db, context)
        menu = self._get_menu(organization_id=organization_id, menu_id=menu_id)
        if menu.status == "archived":
            raise _archived_conflict("menu")
        self._validate_parent_category(
            organization_id=organization_id,
            menu_id=menu_id,
            parent_id=payload.parent_category_id,
        )
        cat = MenuCategory(
            organization_id=organization_id,
            menu_id=menu_id,
            parent_category_id=payload.parent_category_id,
            name=payload.name,
            description=payload.description,
            display_order=payload.display_order,
            is_visible=payload.is_visible,
            status="active",
        )
        self._db.add(cat)
        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.category.created",
            entity_type="menu_category",
            entity_id=cat.id,
            organization_id=organization_id,
            metadata={"menu_id": str(menu_id), "name": cat.name},
        )
        self._db.flush()
        self._db.refresh(cat)
        result = CategoryResponse.model_validate(cat)
        self._db.commit()
        return result

    def update_category(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        category_id: uuid.UUID,
        payload: CategoryUpdateRequest,
    ) -> CategoryResponse:
        apply_tenant_context(self._db, context)
        menu = self._get_menu(organization_id=organization_id, menu_id=menu_id)
        if menu.status == "archived":
            raise _archived_conflict("menu")
        cat = self._get_category(
            organization_id=organization_id, menu_id=menu_id, category_id=category_id
        )
        fields = payload.model_fields_set
        if "parent_category_id" in fields:
            self._validate_parent_category(
                organization_id=organization_id,
                menu_id=menu_id,
                parent_id=payload.parent_category_id,
                current_id=category_id,
            )
            cat.parent_category_id = payload.parent_category_id
        for field in ("name", "description", "display_order", "is_visible"):
            if field in fields:
                val = getattr(payload, field)
                if field in {"name", "display_order", "is_visible"} and val is None:
                    continue
                setattr(cat, field, val)
        if "status" in fields and payload.status is not None:
            cat.status = payload.status
            cat.archived_at = datetime.now(UTC) if payload.status == "archived" else None
        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.category.updated",
            entity_type="menu_category",
            entity_id=cat.id,
            organization_id=organization_id,
            metadata={"menu_id": str(menu_id), "status": cat.status},
        )
        self._db.flush()
        self._db.refresh(cat)
        result = CategoryResponse.model_validate(cat)
        self._db.commit()
        return result

    def reorder_categories(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        payload: CategoryReorderRequest,
    ) -> list[CategoryResponse]:
        apply_tenant_context(self._db, context)
        menu = self._get_menu(organization_id=organization_id, menu_id=menu_id)
        if menu.status == "archived":
            raise _archived_conflict("menu")
        target_ids = [item.category_id for item in payload.items]
        cats = {
            c.id: c
            for c in self._db.execute(
                select(MenuCategory).where(
                    MenuCategory.organization_id == organization_id,
                    MenuCategory.menu_id == menu_id,
                    MenuCategory.id.in_(target_ids),
                )
            )
            .scalars()
            .all()
        }
        if len(cats) != len(set(target_ids)):
            raise NotFoundError("One or more categories were not found in this menu.")
        for entry in payload.items:
            cats[entry.category_id].display_order = entry.display_order
        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.category.reordered",
            entity_type="menu",
            entity_id=menu_id,
            organization_id=organization_id,
            metadata={"count": len(payload.items)},
        )
        rows = list(
            self._db.execute(
                select(MenuCategory)
                .where(
                    MenuCategory.organization_id == organization_id,
                    MenuCategory.menu_id == menu_id,
                    MenuCategory.status != "archived",
                )
                .order_by(MenuCategory.display_order.asc(), MenuCategory.name.asc())
            )
            .scalars()
            .all()
        )
        result = [CategoryResponse.model_validate(r) for r in rows]
        self._db.commit()
        return result

    # --- Items ---

    def list_items(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        category_id: uuid.UUID | None = None,
        search: str | None = None,
        status_filter: str | None = None,
        availability_filter: str | None = None,
        dietary_label: str | None = None,
        include_archived: bool = False,
        limit: int = 100,
        offset: int = 0,
    ) -> tuple[list[MenuItemResponse], int]:
        apply_tenant_context(self._db, context)
        self._get_menu(organization_id=organization_id, menu_id=menu_id)
        filters = [
            MenuItem.organization_id == organization_id,
            MenuItem.menu_id == menu_id,
        ]
        if category_id is not None:
            filters.append(MenuItem.category_id == category_id)
        if status_filter:
            filters.append(MenuItem.status == status_filter)
        elif not include_archived:
            filters.append(MenuItem.status != "archived")
        if availability_filter:
            filters.append(MenuItem.availability_status == availability_filter)
        if dietary_label:
            filters.append(MenuItem.dietary_labels.contains([dietary_label.strip().lower()]))
        if search and search.strip():
            like = f"%{search.strip()}%"
            filters.append(
                MenuItem.name.ilike(like)
                | MenuItem.short_description.ilike(like)
                | MenuItem.sku.ilike(like)
            )
        total = int(
            self._db.execute(select(func.count(MenuItem.id)).where(*filters)).scalar_one()
        )
        rows = list(
            self._db.execute(
                select(MenuItem)
                .where(*filters)
                .order_by(MenuItem.display_order.asc(), MenuItem.name.asc())
                .limit(limit)
                .offset(offset)
            )
            .scalars()
            .all()
        )
        return self._hydrate_items(organization_id=organization_id, items=rows), total

    def get_item(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        item_id: uuid.UUID,
    ) -> MenuItemResponse:
        apply_tenant_context(self._db, context)
        item = self._get_item(
            organization_id=organization_id, menu_id=menu_id, item_id=item_id
        )
        return self._hydrate_items(organization_id=organization_id, items=[item])[0]

    def create_item(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        payload: MenuItemCreateRequest,
    ) -> MenuItemResponse:
        apply_tenant_context(self._db, context)
        menu = self._get_menu(organization_id=organization_id, menu_id=menu_id)
        if menu.status == "archived":
            raise _archived_conflict("menu")
        cat = self._get_category(
            organization_id=organization_id,
            menu_id=menu_id,
            category_id=payload.category_id,
        )
        if cat.status == "archived":
            raise _archived_conflict("category")

        if payload.modifier_group_ids:
            valid_groups = set(
                self._db.execute(
                    select(ModifierGroup.id).where(
                        ModifierGroup.organization_id == organization_id,
                        ModifierGroup.id.in_(payload.modifier_group_ids),
                    )
                )
                .scalars()
                .all()
            )
            if len(valid_groups) != len(set(payload.modifier_group_ids)):
                raise AppError(
                    code="invalid_modifier_group",
                    message="One or more modifier groups do not belong to this organization.",
                    status_code=422,
                )

        actor = self._actor_uuid(context)
        item = MenuItem(
            organization_id=organization_id,
            menu_id=menu_id,
            category_id=payload.category_id,
            name=payload.name,
            short_description=payload.short_description,
            full_description=payload.full_description,
            sku=payload.sku,
            has_variants=payload.has_variants,
            base_price=payload.base_price if not payload.has_variants else None,
            currency_code=payload.currency_code or menu.currency_code,
            tax_reference_code=payload.tax_reference_code,
            prep_time_minutes=payload.prep_time_minutes,
            notes=payload.notes,
            is_visible=payload.is_visible,
            status=payload.status,
            display_order=payload.display_order,
            availability_status=payload.availability_status,
            availability_reason=payload.availability_reason,
            available_from=payload.available_from,
            available_until=payload.available_until,
            allergen_status=payload.allergen_status,
            dietary_labels=payload.dietary_labels,
            allergen_codes=payload.allergen_codes,
            version=1,
            created_by_user_id=actor,
            updated_by_user_id=actor,
        )
        self._db.add(item)
        try:
            self._db.flush()
        except IntegrityError as exc:
            self._db.rollback()
            raise ConflictError(
                "An item with this SKU already exists in this organization."
            ) from exc

        for idx, v in enumerate(payload.variants):
            self._db.add(
                MenuItemVariant(
                    organization_id=organization_id,
                    item_id=item.id,
                    name=v.name,
                    sku=v.sku,
                    price=v.price,
                    is_default=v.is_default,
                    is_active=v.is_active,
                    display_order=v.display_order if v.display_order else idx,
                )
            )
        for idx, gid in enumerate(dict.fromkeys(payload.modifier_group_ids)):
            self._db.add(
                MenuItemModifierGroup(
                    organization_id=organization_id,
                    item_id=item.id,
                    modifier_group_id=gid,
                    display_order=idx,
                )
            )

        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.item.created",
            entity_type="menu_item",
            entity_id=item.id,
            organization_id=organization_id,
            metadata={
                "menu_id": str(menu_id),
                "name": item.name,
                "has_variants": item.has_variants,
            },
        )
        self._db.flush()
        result = self._hydrate_items(organization_id=organization_id, items=[item])[0]
        self._db.commit()
        return result

    def update_item(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        item_id: uuid.UUID,
        payload: MenuItemUpdateRequest,
    ) -> MenuItemResponse:
        apply_tenant_context(self._db, context)
        menu = self._get_menu(organization_id=organization_id, menu_id=menu_id)
        if menu.status == "archived":
            raise _archived_conflict("menu")
        item = self._get_item(
            organization_id=organization_id, menu_id=menu_id, item_id=item_id, for_update=True
        )
        if item.status == "archived":
            raise _archived_conflict("item")
        if item.version != payload.expected_version:
            raise _version_conflict("Menu item", payload.expected_version, item.version)

        fields = payload.model_fields_set - {"expected_version"}
        if "category_id" in fields and payload.category_id is not None:
            cat = self._get_category(
                organization_id=organization_id,
                menu_id=menu_id,
                category_id=payload.category_id,
            )
            if cat.status == "archived":
                raise _archived_conflict("category")
            item.category_id = payload.category_id

        direct_fields = (
            "name",
            "short_description",
            "full_description",
            "sku",
            "currency_code",
            "tax_reference_code",
            "prep_time_minutes",
            "notes",
            "is_visible",
            "status",
            "display_order",
            "availability_status",
            "availability_reason",
            "available_from",
            "available_until",
            "dietary_labels",
        )
        non_null_fields = {
            "name",
            "currency_code",
            "is_visible",
            "status",
            "display_order",
            "availability_status",
            "dietary_labels",
        }
        for field in direct_fields:
            if field in fields:
                val = getattr(payload, field)
                if field in non_null_fields and val is None:
                    continue
                setattr(item, field, val)

        # Pricing invariant validation after merge.
        new_has_variants = (
            payload.has_variants
            if "has_variants" in fields and payload.has_variants is not None
            else item.has_variants
        )
        new_base_price = payload.base_price if "base_price" in fields else item.base_price
        if new_has_variants:
            new_base_price = None
        elif new_base_price is None:
            raise AppError(
                code="invalid_pricing",
                message="base_price is required when has_variants is false.",
                status_code=422,
            )
        item.has_variants = new_has_variants
        item.base_price = new_base_price

        # Allergen invariant validation after merge.
        new_allergen_status = (
            payload.allergen_status
            if "allergen_status" in fields and payload.allergen_status is not None
            else item.allergen_status
        )
        new_allergen_codes = (
            payload.allergen_codes
            if "allergen_codes" in fields and payload.allergen_codes is not None
            else item.allergen_codes
        )
        if new_allergen_status == "declared" and not new_allergen_codes:
            raise AppError(
                code="invalid_allergens",
                message="allergen_codes must be non-empty when allergen_status is 'declared'.",
                status_code=422,
            )
        if new_allergen_status in {"unknown", "none_declared"} and new_allergen_codes:
            raise AppError(
                code="invalid_allergens",
                message="allergen_codes must be empty unless allergen_status is 'declared'.",
                status_code=422,
            )
        item.allergen_status = new_allergen_status
        item.allergen_codes = new_allergen_codes

        if (
            item.available_from
            and item.available_until
            and item.available_until <= item.available_from
        ):
            raise AppError(
                code="invalid_availability_window",
                message="available_until must be after available_from.",
                status_code=422,
            )

        item.version += 1
        item.updated_by_user_id = self._actor_uuid(context)
        try:
            self._db.flush()
        except IntegrityError as exc:
            self._db.rollback()
            raise ConflictError(
                "An item with this SKU already exists in this organization."
            ) from exc

        self._audit.record(
            context=context,
            action="menu.item.updated",
            entity_type="menu_item",
            entity_id=item.id,
            organization_id=organization_id,
            metadata={
                "menu_id": str(menu_id),
                "changed_fields": sorted(fields),
                "version": item.version,
            },
        )
        self._db.flush()
        result = self._hydrate_items(organization_id=organization_id, items=[item])[0]
        self._db.commit()
        return result

    def archive_item(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        item_id: uuid.UUID,
        expected_version: int,
    ) -> MenuItemResponse:
        apply_tenant_context(self._db, context)
        item = self._get_item(
            organization_id=organization_id, menu_id=menu_id, item_id=item_id, for_update=True
        )
        if item.status == "archived":
            raise _archived_conflict("item")
        if item.version != expected_version:
            raise _version_conflict("Menu item", expected_version, item.version)

        item.status = "archived"
        item.archived_at = datetime.now(UTC)
        item.version += 1
        item.updated_by_user_id = self._actor_uuid(context)
        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.item.archived",
            entity_type="menu_item",
            entity_id=item.id,
            organization_id=organization_id,
            metadata={"menu_id": str(menu_id), "version": item.version},
        )
        self._db.flush()
        result = self._hydrate_items(organization_id=organization_id, items=[item])[0]
        self._db.commit()
        return result

    def replace_variants(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        item_id: uuid.UUID,
        payload: ItemVariantsReplaceRequest,
    ) -> MenuItemResponse:
        apply_tenant_context(self._db, context)
        menu = self._get_menu(organization_id=organization_id, menu_id=menu_id)
        if menu.status == "archived":
            raise _archived_conflict("menu")
        item = self._get_item(
            organization_id=organization_id, menu_id=menu_id, item_id=item_id, for_update=True
        )
        if item.status == "archived":
            raise _archived_conflict("item")
        if item.version != payload.expected_version:
            raise _version_conflict("Menu item", payload.expected_version, item.version)

        existing = {
            v.id: v
            for v in self._db.execute(
                select(MenuItemVariant).where(
                    MenuItemVariant.organization_id == organization_id,
                    MenuItemVariant.item_id == item_id,
                )
            )
            .scalars()
            .all()
        }
        keep_ids: set[uuid.UUID] = set()
        for idx, entry in enumerate(payload.variants):
            if entry.id and entry.id in existing:
                var = existing[entry.id]
                var.name = entry.name
                var.sku = entry.sku
                var.price = entry.price
                var.is_default = entry.is_default
                var.is_active = entry.is_active
                var.display_order = entry.display_order if entry.display_order else idx
                keep_ids.add(var.id)
            else:
                self._db.add(
                    MenuItemVariant(
                        organization_id=organization_id,
                        item_id=item_id,
                        name=entry.name,
                        sku=entry.sku,
                        price=entry.price,
                        is_default=entry.is_default,
                        is_active=entry.is_active,
                        display_order=entry.display_order if entry.display_order else idx,
                    )
                )
        for vid, var in existing.items():
            if vid not in keep_ids:
                self._db.delete(var)

        item.has_variants = True
        item.base_price = None
        item.version += 1
        item.updated_by_user_id = self._actor_uuid(context)
        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.item.variants_updated",
            entity_type="menu_item",
            entity_id=item.id,
            organization_id=organization_id,
            metadata={"variant_count": len(payload.variants), "version": item.version},
        )
        self._db.flush()
        result = self._hydrate_items(organization_id=organization_id, items=[item])[0]
        self._db.commit()
        return result

    def replace_item_modifier_groups(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        item_id: uuid.UUID,
        payload: ItemModifierGroupsReplaceRequest,
    ) -> MenuItemResponse:
        apply_tenant_context(self._db, context)
        menu = self._get_menu(organization_id=organization_id, menu_id=menu_id)
        if menu.status == "archived":
            raise _archived_conflict("menu")
        item = self._get_item(
            organization_id=organization_id, menu_id=menu_id, item_id=item_id, for_update=True
        )
        if item.status == "archived":
            raise _archived_conflict("item")
        if item.version != payload.expected_version:
            raise _version_conflict("Menu item", payload.expected_version, item.version)

        group_ids = [lnk.modifier_group_id for lnk in payload.modifier_groups]
        if len(set(group_ids)) != len(group_ids):
            raise AppError(
                code="duplicate_modifier_group",
                message="Duplicate modifier group IDs in request.",
                status_code=422,
            )
        if group_ids:
            valid = set(
                self._db.execute(
                    select(ModifierGroup.id).where(
                        ModifierGroup.organization_id == organization_id,
                        ModifierGroup.id.in_(group_ids),
                    )
                )
                .scalars()
                .all()
            )
            if len(valid) != len(group_ids):
                raise AppError(
                    code="invalid_modifier_group",
                    message="One or more modifier groups do not belong to this organization.",
                    status_code=422,
                )

        existing = list(
            self._db.execute(
                select(MenuItemModifierGroup).where(
                    MenuItemModifierGroup.organization_id == organization_id,
                    MenuItemModifierGroup.item_id == item_id,
                )
            )
            .scalars()
            .all()
        )
        for row in existing:
            self._db.delete(row)
        self._db.flush()

        for idx, lnk in enumerate(payload.modifier_groups):
            self._db.add(
                MenuItemModifierGroup(
                    organization_id=organization_id,
                    item_id=item_id,
                    modifier_group_id=lnk.modifier_group_id,
                    display_order=lnk.display_order if lnk.display_order else idx,
                )
            )
        item.version += 1
        item.updated_by_user_id = self._actor_uuid(context)
        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.item.modifiers_updated",
            entity_type="menu_item",
            entity_id=item.id,
            organization_id=organization_id,
            metadata={"modifier_group_count": len(group_ids), "version": item.version},
        )
        self._db.flush()
        result = self._hydrate_items(organization_id=organization_id, items=[item])[0]
        self._db.commit()
        return result

    def attach_item_image(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        item_id: uuid.UUID,
        storage: StorageProvider,
        filename: str | None,
        content_type: str,
        data: bytes,
    ) -> StorageAssetResponse:
        apply_tenant_context(self._db, context)
        menu = self._get_menu(organization_id=organization_id, menu_id=menu_id)
        if menu.status == "archived":
            raise _archived_conflict("menu")
        item = self._get_item(
            organization_id=organization_id, menu_id=menu_id, item_id=item_id, for_update=True
        )
        if item.status == "archived":
            raise _archived_conflict("item")

        stored = storage.put_image(
            organization_id=organization_id,
            purpose="menu_item_image",
            filename=filename or "item-image",
            content_type=content_type,
            data=data,
        )
        asset = StorageAsset(
            organization_id=organization_id,
            brand_id=None,
            purpose="menu_item_image",
            storage_backend=stored.backend,
            object_key=stored.object_key,
            original_filename=stored.original_filename,
            content_type=stored.content_type,
            byte_size=stored.byte_size,
            sha256_checksum=stored.sha256_checksum,
            visibility="private",
            created_by_user_id=self._actor_uuid(context),
        )
        self._db.add(asset)
        self._db.flush()
        item.image_asset_id = asset.id
        item.version += 1
        item.updated_by_user_id = self._actor_uuid(context)
        self._audit.record(
            context=context,
            action="menu.item.image_uploaded",
            entity_type="menu_item",
            entity_id=item.id,
            organization_id=organization_id,
            metadata={"asset_id": str(asset.id), "content_type": asset.content_type},
        )
        self._db.flush()
        self._db.refresh(asset)
        result = StorageAssetResponse.model_validate(asset)
        self._db.commit()
        return result

    # --- Branch overrides ---

    def upsert_branch_override(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        item_id: uuid.UUID,
        branch_id: uuid.UUID,
        payload: BranchOverrideUpsertRequest,
    ) -> BranchOverrideResponse:
        apply_tenant_context(self._db, context)
        self._get_item(organization_id=organization_id, menu_id=menu_id, item_id=item_id)
        branch = self._db.execute(
            select(Branch).where(
                Branch.id == branch_id,
                Branch.organization_id == organization_id,
            )
        ).scalar_one_or_none()
        if branch is None:
            raise NotFoundError("Branch was not found in this organization.")

        ovr = self._db.execute(
            select(MenuItemBranchOverride).where(
                MenuItemBranchOverride.organization_id == organization_id,
                MenuItemBranchOverride.item_id == item_id,
                MenuItemBranchOverride.branch_id == branch_id,
            )
        ).scalar_one_or_none()
        if ovr is None:
            ovr = MenuItemBranchOverride(
                organization_id=organization_id,
                item_id=item_id,
                branch_id=branch_id,
                availability_status=payload.availability_status,
                availability_reason=payload.availability_reason,
                available_from=payload.available_from,
                available_until=payload.available_until,
                price_override=payload.price_override,
                is_visible_override=payload.is_visible_override,
            )
            self._db.add(ovr)
        else:
            ovr.availability_status = payload.availability_status
            ovr.availability_reason = payload.availability_reason
            ovr.available_from = payload.available_from
            ovr.available_until = payload.available_until
            ovr.price_override = payload.price_override
            ovr.is_visible_override = payload.is_visible_override

        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.branch_override.updated",
            entity_type="menu_item_branch_override",
            entity_id=ovr.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={
                "item_id": str(item_id),
                "availability_status": ovr.availability_status,
                "has_price_override": ovr.price_override is not None,
            },
        )
        self._db.flush()
        self._db.refresh(ovr)
        result = BranchOverrideResponse.model_validate(ovr)
        self._db.commit()
        return result

    # --- Modifier groups & options ---

    def list_modifier_groups(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
    ) -> list[ModifierGroupResponse]:
        apply_tenant_context(self._db, context)
        groups = (
            self._db.execute(
                select(ModifierGroup)
                .where(ModifierGroup.organization_id == organization_id)
                .order_by(ModifierGroup.display_order.asc(), ModifierGroup.name.asc())
            )
            .scalars()
            .all()
        )
        hydrated = self._load_modifier_groups_with_options(
            organization_id=organization_id, group_ids=[g.id for g in groups]
        )
        return [hydrated[g.id] for g in groups]

    def create_modifier_group(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        payload: ModifierGroupCreateRequest,
    ) -> ModifierGroupResponse:
        apply_tenant_context(self._db, context)
        grp = ModifierGroup(
            organization_id=organization_id,
            name=payload.name,
            description=payload.description,
            selection_type=payload.selection_type,
            is_required=payload.is_required,
            min_selections=payload.min_selections,
            max_selections=payload.max_selections,
            is_active=payload.is_active,
            display_order=payload.display_order,
        )
        self._db.add(grp)
        self._db.flush()
        for idx, opt in enumerate(payload.options):
            self._db.add(
                ModifierOption(
                    organization_id=organization_id,
                    modifier_group_id=grp.id,
                    name=opt.name,
                    price_adjustment=opt.price_adjustment,
                    is_default=opt.is_default,
                    is_active=opt.is_active,
                    display_order=opt.display_order if opt.display_order else idx,
                )
            )
        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.modifier_group.created",
            entity_type="modifier_group",
            entity_id=grp.id,
            organization_id=organization_id,
            metadata={"name": grp.name, "option_count": len(payload.options)},
        )
        self._db.flush()
        result = self._load_modifier_groups_with_options(
            organization_id=organization_id, group_ids=[grp.id]
        )[grp.id]
        self._db.commit()
        return result

    def update_modifier_group(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        group_id: uuid.UUID,
        payload: ModifierGroupUpdateRequest,
    ) -> ModifierGroupResponse:
        apply_tenant_context(self._db, context)
        grp = self._get_modifier_group(organization_id=organization_id, group_id=group_id)
        fields = payload.model_fields_set
        for field in (
            "name",
            "description",
            "selection_type",
            "is_required",
            "min_selections",
            "max_selections",
            "is_active",
            "display_order",
        ):
            if field in fields:
                val = getattr(payload, field)
                if field != "description" and val is None:
                    continue
                setattr(grp, field, val)

        if grp.max_selections < grp.min_selections:
            raise AppError(
                code="invalid_modifier_rules",
                message="max_selections must be >= min_selections.",
                status_code=422,
            )
        if grp.is_required and grp.min_selections < 1:
            raise AppError(
                code="invalid_modifier_rules",
                message="Required modifier groups must have min_selections >= 1.",
                status_code=422,
            )
        if grp.selection_type == "single" and grp.max_selections != 1:
            raise AppError(
                code="invalid_modifier_rules",
                message="Single-select modifier groups must have max_selections = 1.",
                status_code=422,
            )

        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.modifier_group.updated",
            entity_type="modifier_group",
            entity_id=grp.id,
            organization_id=organization_id,
            metadata={"changed_fields": sorted(fields)},
        )
        self._db.flush()
        result = self._load_modifier_groups_with_options(
            organization_id=organization_id, group_ids=[grp.id]
        )[grp.id]
        self._db.commit()
        return result

    def replace_modifier_options(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        group_id: uuid.UUID,
        payload: ModifierOptionsReplaceRequest,
    ) -> ModifierGroupResponse:
        apply_tenant_context(self._db, context)
        grp = self._get_modifier_group(organization_id=organization_id, group_id=group_id)
        existing = {
            o.id: o
            for o in self._db.execute(
                select(ModifierOption).where(
                    ModifierOption.organization_id == organization_id,
                    ModifierOption.modifier_group_id == group_id,
                )
            )
            .scalars()
            .all()
        }
        keep_ids: set[uuid.UUID] = set()
        for idx, opt in enumerate(payload.options):
            if opt.id and opt.id in existing:
                row = existing[opt.id]
                row.name = opt.name
                row.price_adjustment = opt.price_adjustment
                row.is_default = opt.is_default
                row.is_active = opt.is_active
                row.display_order = opt.display_order if opt.display_order else idx
                keep_ids.add(row.id)
            else:
                self._db.add(
                    ModifierOption(
                        organization_id=organization_id,
                        modifier_group_id=group_id,
                        name=opt.name,
                        price_adjustment=opt.price_adjustment,
                        is_default=opt.is_default,
                        is_active=opt.is_active,
                        display_order=opt.display_order if opt.display_order else idx,
                    )
                )
        for oid, row in existing.items():
            if oid not in keep_ids:
                self._db.delete(row)

        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.modifier_options.updated",
            entity_type="modifier_group",
            entity_id=grp.id,
            organization_id=organization_id,
            metadata={"option_count": len(payload.options)},
        )
        self._db.flush()
        result = self._load_modifier_groups_with_options(
            organization_id=organization_id, group_ids=[grp.id]
        )[grp.id]
        self._db.commit()
        return result

    # --- Draft preview, validation, atomic publish, version history ---

    def _build_snapshot_and_validate(
        self, *, organization_id: uuid.UUID, menu: Menu
    ) -> tuple[dict[str, Any], list[MenuValidationIssue]]:
        issues: list[MenuValidationIssue] = []

        if menu.status == "archived":
            issues.append(
                MenuValidationIssue(
                    code="menu_archived",
                    message="Archived menus cannot be published.",
                    entity_type="menu",
                    entity_id=menu.id,
                )
            )

        categories = list(
            self._db.execute(
                select(MenuCategory)
                .where(
                    MenuCategory.organization_id == organization_id,
                    MenuCategory.menu_id == menu.id,
                    MenuCategory.status == "active",
                )
                .order_by(MenuCategory.display_order.asc(), MenuCategory.name.asc())
            )
            .scalars()
            .all()
        )
        visible_categories = [c for c in categories if c.is_visible]
        if not visible_categories:
            issues.append(
                MenuValidationIssue(
                    code="no_active_categories",
                    message=(
                        "Menu must have at least one active, visible category before publishing."
                    ),
                    entity_type="menu",
                    entity_id=menu.id,
                )
            )

        raw_items = list(
            self._db.execute(
                select(MenuItem)
                .where(
                    MenuItem.organization_id == organization_id,
                    MenuItem.menu_id == menu.id,
                    MenuItem.status == "active",
                )
                .order_by(MenuItem.display_order.asc(), MenuItem.name.asc())
            )
            .scalars()
            .all()
        )
        hydrated_items = self._hydrate_items(organization_id=organization_id, items=raw_items)
        visible_cat_ids = {c.id for c in visible_categories}

        items_by_cat: dict[uuid.UUID, list[MenuItemResponse]] = {}
        publishable_item_count = 0
        for item in hydrated_items:
            if not item.is_visible or item.category_id not in visible_cat_ids:
                continue
            publishable_item_count += 1
            items_by_cat.setdefault(item.category_id, []).append(item)

            if item.has_variants:
                active_variants = [v for v in item.variants if v.is_active]
                if not active_variants:
                    issues.append(
                        MenuValidationIssue(
                            code="missing_active_variants",
                            message=f"Item '{item.name}' uses variants but has no active variants.",
                            entity_type="menu_item",
                            entity_id=item.id,
                        )
                    )
            elif item.base_price is None or item.base_price < Decimal("0"):
                issues.append(
                    MenuValidationIssue(
                        code="missing_base_price",
                        message=f"Item '{item.name}' must define a non-negative base price.",
                        entity_type="menu_item",
                        entity_id=item.id,
                    )
                )

            if item.allergen_status == "declared" and not item.allergen_codes:
                issues.append(
                    MenuValidationIssue(
                        code="empty_declared_allergens",
                        message=(
                            f"Item '{item.name}' declares allergens but lists no allergen codes."
                        ),
                        entity_type="menu_item",
                        entity_id=item.id,
                    )
                )

            if (
                item.availability_status == "scheduled"
                and item.available_from is None
                and item.available_until is None
            ):
                issues.append(
                    MenuValidationIssue(
                        code="missing_schedule_window",
                        message=(
                            f"Item '{item.name}' is marked scheduled without "
                            "available_from or available_until."
                        ),
                        entity_type="menu_item",
                        entity_id=item.id,
                    )
                )

            for grp in item.modifier_groups:
                if not grp.is_active:
                    continue
                active_opts = [o for o in grp.options if o.is_active]
                if not active_opts:
                    issues.append(
                        MenuValidationIssue(
                            code="modifier_group_empty",
                            message=(
                                f"Modifier group '{grp.name}' attached to '{item.name}' "
                                "has no active options."
                            ),
                            entity_type="modifier_group",
                            entity_id=grp.id,
                        )
                    )
                elif grp.is_required and len(active_opts) < grp.min_selections:
                    issues.append(
                        MenuValidationIssue(
                            code="modifier_group_insufficient_options",
                            message=(
                                f"Required modifier group '{grp.name}' on '{item.name}' requires "
                                f"{grp.min_selections} selections but has only {len(active_opts)} "
                                "active options."
                            ),
                            entity_type="modifier_group",
                            entity_id=grp.id,
                        )
                    )

        if publishable_item_count == 0:
            issues.append(
                MenuValidationIssue(
                    code="no_publishable_items",
                    message=(
                        "Menu must have at least one active, visible item in an active, "
                        "visible category before publishing."
                    ),
                    entity_type="menu",
                    entity_id=menu.id,
                )
            )

        branch_map = self._assigned_branch_map(
            organization_id=organization_id, menu_ids=[menu.id]
        )
        snapshot: dict[str, Any] = {
            "schema_version": 1,
            "menu_id": str(menu.id),
            "organization_id": str(organization_id),
            "name": menu.name,
            "description": menu.description,
            "menu_type": menu.menu_type,
            "locale": menu.locale,
            "timezone": menu.timezone,
            "currency_code": menu.currency_code,
            "assigned_branch_ids": [str(bid) for bid in branch_map.get(menu.id, [])],
            "categories": [
                {
                    "id": str(cat.id),
                    "parent_category_id": (
                        str(cat.parent_category_id) if cat.parent_category_id else None
                    ),
                    "name": cat.name,
                    "description": cat.description,
                    "display_order": cat.display_order,
                    "image_asset_id": str(cat.image_asset_id) if cat.image_asset_id else None,
                    "items": [
                        {
                            "id": str(it.id),
                            "name": it.name,
                            "short_description": it.short_description,
                            "full_description": it.full_description,
                            "sku": it.sku,
                            "image_asset_id": (
                                str(it.image_asset_id) if it.image_asset_id else None
                            ),
                            "has_variants": it.has_variants,
                            "base_price": _money_str(it.base_price),
                            "currency_code": it.currency_code,
                            "tax_reference_code": it.tax_reference_code,
                            "prep_time_minutes": it.prep_time_minutes,
                            "display_order": it.display_order,
                            "availability_status": it.availability_status,
                            "availability_reason": it.availability_reason,
                            "available_from": (
                                it.available_from.isoformat() if it.available_from else None
                            ),
                            "available_until": (
                                it.available_until.isoformat() if it.available_until else None
                            ),
                            "allergen_status": it.allergen_status,
                            "dietary_labels": it.dietary_labels,
                            "allergen_codes": it.allergen_codes,
                            "variants": [
                                {
                                    "id": str(v.id),
                                    "name": v.name,
                                    "sku": v.sku,
                                    "price": _money_str(v.price),
                                    "is_default": v.is_default,
                                    "display_order": v.display_order,
                                }
                                for v in it.variants
                                if v.is_active
                            ],
                            "modifier_groups": [
                                {
                                    "id": str(g.id),
                                    "name": g.name,
                                    "description": g.description,
                                    "selection_type": g.selection_type,
                                    "is_required": g.is_required,
                                    "min_selections": g.min_selections,
                                    "max_selections": g.max_selections,
                                    "options": [
                                        {
                                            "id": str(o.id),
                                            "name": o.name,
                                            "price_adjustment": _money_str(o.price_adjustment),
                                            "is_default": o.is_default,
                                            "display_order": o.display_order,
                                        }
                                        for o in g.options
                                        if o.is_active
                                    ],
                                }
                                for g in it.modifier_groups
                                if g.is_active
                            ],
                        }
                        for it in items_by_cat.get(cat.id, [])
                    ],
                }
                for cat in visible_categories
            ],
        }
        return snapshot, issues

    def preview_menu(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
    ) -> MenuPreviewResponse:
        apply_tenant_context(self._db, context)
        menu = self._get_menu(organization_id=organization_id, menu_id=menu_id)
        snapshot, issues = self._build_snapshot_and_validate(
            organization_id=organization_id, menu=menu
        )
        branch_map = self._assigned_branch_map(
            organization_id=organization_id, menu_ids=[menu.id]
        )
        return MenuPreviewResponse(
            menu=self._to_menu_response(menu, branch_map.get(menu.id, [])),
            is_publishable=len(issues) == 0,
            validation_issues=issues,
            snapshot=snapshot,
        )

    def publish_menu(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        expected_version: int,
        notes: str | None = None,
    ) -> MenuVersionDetailResponse:
        apply_tenant_context(self._db, context)
        menu = self._get_menu(organization_id=organization_id, menu_id=menu_id, for_update=True)
        if menu.status == "archived":
            raise _archived_conflict("menu")
        if menu.version != expected_version:
            raise _version_conflict("Menu", expected_version, menu.version)

        snapshot, issues = self._build_snapshot_and_validate(
            organization_id=organization_id, menu=menu
        )
        if issues:
            from app.schemas.common import ErrorDetail

            raise AppError(
                code="menu_validation_failed",
                message="Menu cannot be published until validation errors are resolved.",
                status_code=422,
                details=[
                    ErrorDetail(field=f"{issue.entity_type}.{issue.code}", reason=issue.message)
                    for issue in issues
                ],
            )

        next_version_number = (menu.current_published_version_number or 0) + 1
        snapshot["version_number"] = next_version_number
        snapshot["published_at"] = datetime.now(UTC).isoformat()

        version_row = MenuVersion(
            organization_id=organization_id,
            menu_id=menu.id,
            version_number=next_version_number,
            snapshot=snapshot,
            notes=notes.strip() if notes and notes.strip() else None,
            published_by_user_id=self._actor_uuid(context),
        )
        self._db.add(version_row)
        self._db.flush()

        menu.status = "published"
        menu.current_published_version_id = version_row.id
        menu.current_published_version_number = next_version_number
        menu.version += 1
        menu.updated_by_user_id = self._actor_uuid(context)

        self._db.flush()
        self._audit.record(
            context=context,
            action="menu.published",
            entity_type="menu_version",
            entity_id=version_row.id,
            organization_id=organization_id,
            metadata={
                "menu_id": str(menu.id),
                "version_number": next_version_number,
                "category_count": len(snapshot["categories"]),
            },
        )
        self._db.flush()
        self._db.refresh(version_row)
        result = MenuVersionDetailResponse.model_validate(version_row)
        self._db.commit()
        return result

    def list_versions(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
    ) -> list[MenuVersion]:
        apply_tenant_context(self._db, context)
        self._get_menu(organization_id=organization_id, menu_id=menu_id)
        return list(
            self._db.execute(
                select(MenuVersion)
                .where(
                    MenuVersion.organization_id == organization_id,
                    MenuVersion.menu_id == menu_id,
                )
                .order_by(MenuVersion.version_number.desc())
            )
            .scalars()
            .all()
        )

    def get_version(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        menu_id: uuid.UUID,
        version_id: uuid.UUID,
    ) -> MenuVersion:
        apply_tenant_context(self._db, context)
        ver = self._db.execute(
            select(MenuVersion).where(
                MenuVersion.id == version_id,
                MenuVersion.menu_id == menu_id,
                MenuVersion.organization_id == organization_id,
            )
        ).scalar_one_or_none()
        if ver is None:
            raise NotFoundError("Published menu version was not found.")
        return ver
