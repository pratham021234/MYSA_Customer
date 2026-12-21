"""Versioned REST API endpoints for the WHITE Menu & Catalog foundation."""

from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter, Depends, File, Query, UploadFile, status

from app.api.deps import (
    get_authorization_service,
    get_current_session,
    get_menu_service,
    get_storage_provider,
)
from app.core.logging import request_id_ctx
from app.schemas.menu import (
    BranchOverrideResponse,
    BranchOverrideUpsertRequest,
    CategoryCreateRequest,
    CategoryReorderRequest,
    CategoryResponse,
    CategoryUpdateRequest,
    ItemModifierGroupsReplaceRequest,
    ItemVariantsReplaceRequest,
    MenuArchiveRequest,
    MenuBranchAssignmentResponse,
    MenuBranchAssignmentsUpdateRequest,
    MenuCatalogMetadataResponse,
    MenuCreateRequest,
    MenuItemArchiveRequest,
    MenuItemCreateRequest,
    MenuItemListResponse,
    MenuItemResponse,
    MenuItemUpdateRequest,
    MenuListResponse,
    MenuPreviewResponse,
    MenuPublishRequest,
    MenuResponse,
    MenuUpdateRequest,
    MenuVersionDetailResponse,
    MenuVersionSummaryResponse,
    ModifierGroupCreateRequest,
    ModifierGroupResponse,
    ModifierGroupUpdateRequest,
    ModifierOptionsReplaceRequest,
)
from app.schemas.venue import StorageAssetResponse
from app.services.auth import AuthenticatedSession
from app.services.authorization import AuthorizationService
from app.services.menu import MenuService
from app.services.storage import StorageProvider

router = APIRouter(prefix="/organizations/{organization_id}", tags=["menus"])


@router.get(
    "/menus/metadata",
    response_model=MenuCatalogMetadataResponse,
    summary="Return allowlisted dietary labels, allergen codes, and catalog enums",
)
def get_catalog_metadata(
    organization_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
) -> MenuCatalogMetadataResponse:
    authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.read",
        request_id=request_id_ctx.get(),
    )
    return MenuCatalogMetadataResponse()


@router.get("/menus", response_model=MenuListResponse, summary="List organization menus")
def list_menus(
    organization_id: uuid.UUID,
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuListResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.read",
        request_id=request_id_ctx.get(),
    )
    items, total = menu_service.list_menus(
        context=ctx,
        organization_id=organization_id,
        status_filter=status_filter,
        limit=limit,
        offset=offset,
    )
    return MenuListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/menus",
    response_model=MenuResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a draft menu",
)
def create_menu(
    organization_id: uuid.UUID,
    payload: MenuCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.create",
        request_id=request_id_ctx.get(),
    )
    return menu_service.create_menu(
        context=ctx, organization_id=organization_id, payload=payload
    )


@router.get("/menus/{menu_id}", response_model=MenuResponse, summary="Get a single menu")
def get_menu(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.read",
        request_id=request_id_ctx.get(),
    )
    return menu_service.get_menu(
        context=ctx, organization_id=organization_id, menu_id=menu_id
    )


@router.patch("/menus/{menu_id}", response_model=MenuResponse, summary="Update menu metadata")
def update_menu(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    payload: MenuUpdateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.update",
        request_id=request_id_ctx.get(),
    )
    return menu_service.update_menu(
        context=ctx, organization_id=organization_id, menu_id=menu_id, payload=payload
    )


@router.post("/menus/{menu_id}/archive", response_model=MenuResponse, summary="Archive a menu")
def archive_menu(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    payload: MenuArchiveRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.archive",
        request_id=request_id_ctx.get(),
    )
    return menu_service.archive_menu(
        context=ctx,
        organization_id=organization_id,
        menu_id=menu_id,
        expected_version=payload.expected_version,
    )


# --- Branch assignments ---


@router.get(
    "/menus/{menu_id}/branches",
    response_model=list[MenuBranchAssignmentResponse],
    summary="List branch assignments for a menu",
)
def list_menu_branches(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> list[MenuBranchAssignmentResponse]:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.read",
        request_id=request_id_ctx.get(),
    )
    rows = menu_service.list_branch_assignments(
        context=ctx, organization_id=organization_id, menu_id=menu_id
    )
    return [MenuBranchAssignmentResponse.model_validate(r) for r in rows]


@router.put(
    "/menus/{menu_id}/branches",
    response_model=list[MenuBranchAssignmentResponse],
    summary="Replace branch assignments for a menu",
)
def replace_menu_branches(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    payload: MenuBranchAssignmentsUpdateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> list[MenuBranchAssignmentResponse]:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.assign_branch",
        request_id=request_id_ctx.get(),
    )
    rows = menu_service.replace_branch_assignments(
        context=ctx, organization_id=organization_id, menu_id=menu_id, payload=payload
    )
    return [MenuBranchAssignmentResponse.model_validate(r) for r in rows]


# --- Preview, publish & version history ---


@router.get(
    "/menus/{menu_id}/preview",
    response_model=MenuPreviewResponse,
    summary="Preview draft menu snapshot and publish validation issues",
)
def preview_menu(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuPreviewResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.read",
        request_id=request_id_ctx.get(),
    )
    return menu_service.preview_menu(
        context=ctx, organization_id=organization_id, menu_id=menu_id
    )


@router.post(
    "/menus/{menu_id}/publish",
    response_model=MenuVersionDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Validate and atomically publish an immutable menu version",
)
def publish_menu(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    payload: MenuPublishRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuVersionDetailResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.publish",
        request_id=request_id_ctx.get(),
    )
    ver = menu_service.publish_menu(
        context=ctx,
        organization_id=organization_id,
        menu_id=menu_id,
        expected_version=payload.expected_version,
        notes=payload.notes,
    )
    return MenuVersionDetailResponse.model_validate(ver)


@router.get(
    "/menus/{menu_id}/versions",
    response_model=list[MenuVersionSummaryResponse],
    summary="List immutable published menu versions",
)
def list_menu_versions(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> list[MenuVersionSummaryResponse]:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.read",
        request_id=request_id_ctx.get(),
    )
    rows = menu_service.list_versions(
        context=ctx, organization_id=organization_id, menu_id=menu_id
    )
    return [MenuVersionSummaryResponse.model_validate(r) for r in rows]


@router.get(
    "/menus/{menu_id}/versions/{version_id}",
    response_model=MenuVersionDetailResponse,
    summary="Retrieve a specific immutable published menu snapshot",
)
def get_menu_version(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    version_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuVersionDetailResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.read",
        request_id=request_id_ctx.get(),
    )
    ver = menu_service.get_version(
        context=ctx,
        organization_id=organization_id,
        menu_id=menu_id,
        version_id=version_id,
    )
    return MenuVersionDetailResponse.model_validate(ver)


# --- Categories ---


@router.get(
    "/menus/{menu_id}/categories",
    response_model=list[CategoryResponse],
    summary="List categories for a menu",
)
def list_categories(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    include_archived: bool = False,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> list[CategoryResponse]:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.read",
        request_id=request_id_ctx.get(),
    )
    rows = menu_service.list_categories(
        context=ctx,
        organization_id=organization_id,
        menu_id=menu_id,
        include_archived=include_archived,
    )
    return [CategoryResponse.model_validate(r) for r in rows]


@router.post(
    "/menus/{menu_id}/categories",
    response_model=CategoryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a category inside a menu",
)
def create_category(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    payload: CategoryCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> CategoryResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.category.manage",
        request_id=request_id_ctx.get(),
    )
    row = menu_service.create_category(
        context=ctx, organization_id=organization_id, menu_id=menu_id, payload=payload
    )
    return CategoryResponse.model_validate(row)


@router.post(
    "/menus/{menu_id}/categories/reorder",
    response_model=list[CategoryResponse],
    summary="Persist display ordering for menu categories",
)
def reorder_categories(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    payload: CategoryReorderRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> list[CategoryResponse]:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.category.manage",
        request_id=request_id_ctx.get(),
    )
    rows = menu_service.reorder_categories(
        context=ctx, organization_id=organization_id, menu_id=menu_id, payload=payload
    )
    return [CategoryResponse.model_validate(r) for r in rows]


@router.patch(
    "/menus/{menu_id}/categories/{category_id}",
    response_model=CategoryResponse,
    summary="Update or archive a menu category",
)
def update_category(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    category_id: uuid.UUID,
    payload: CategoryUpdateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> CategoryResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.category.manage",
        request_id=request_id_ctx.get(),
    )
    row = menu_service.update_category(
        context=ctx,
        organization_id=organization_id,
        menu_id=menu_id,
        category_id=category_id,
        payload=payload,
    )
    return CategoryResponse.model_validate(row)


# --- Items ---


@router.get(
    "/menus/{menu_id}/items",
    response_model=MenuItemListResponse,
    summary="List menu items with search and filtering",
)
def list_items(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    category_id: uuid.UUID | None = None,
    search: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    availability_status: str | None = None,
    dietary_label: str | None = None,
    include_archived: bool = False,
    limit: int = Query(default=100, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuItemListResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.read",
        request_id=request_id_ctx.get(),
    )
    items, total = menu_service.list_items(
        context=ctx,
        organization_id=organization_id,
        menu_id=menu_id,
        category_id=category_id,
        search=search,
        status_filter=status_filter,
        availability_filter=availability_status,
        dietary_label=dietary_label,
        include_archived=include_archived,
        limit=limit,
        offset=offset,
    )
    return MenuItemListResponse(items=items, total=total, limit=limit, offset=offset)


@router.post(
    "/menus/{menu_id}/items",
    response_model=MenuItemResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a menu item with optional variants and modifiers",
)
def create_item(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    payload: MenuItemCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuItemResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.item.manage",
        request_id=request_id_ctx.get(),
    )
    # Enforce explicit pricing permission when creating priced items/variants.
    if payload.base_price is not None or payload.variants:
        authz.authorize_organization(
            user=auth.user,
            mfa_verified=auth.session.mfa_verified,
            organization_id=organization_id,
            permission="menu.pricing.manage",
            request_id=request_id_ctx.get(),
        )
    return menu_service.create_item(
        context=ctx, organization_id=organization_id, menu_id=menu_id, payload=payload
    )


@router.get(
    "/menus/{menu_id}/items/{item_id}",
    response_model=MenuItemResponse,
    summary="Get a single hydrated menu item",
)
def get_item(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    item_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuItemResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.read",
        request_id=request_id_ctx.get(),
    )
    return menu_service.get_item(
        context=ctx, organization_id=organization_id, menu_id=menu_id, item_id=item_id
    )


@router.patch(
    "/menus/{menu_id}/items/{item_id}",
    response_model=MenuItemResponse,
    summary="Update a menu item (requires menu.pricing.manage if pricing changes)",
)
def update_item(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: MenuItemUpdateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuItemResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.item.manage",
        request_id=request_id_ctx.get(),
    )
    pricing_fields = {"base_price", "currency_code", "has_variants", "tax_reference_code"}
    if payload.model_fields_set & pricing_fields:
        authz.authorize_organization(
            user=auth.user,
            mfa_verified=auth.session.mfa_verified,
            organization_id=organization_id,
            permission="menu.pricing.manage",
            request_id=request_id_ctx.get(),
        )
    return menu_service.update_item(
        context=ctx,
        organization_id=organization_id,
        menu_id=menu_id,
        item_id=item_id,
        payload=payload,
    )


@router.post(
    "/menus/{menu_id}/items/{item_id}/archive",
    response_model=MenuItemResponse,
    summary="Archive a menu item",
)
def archive_item(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: MenuItemArchiveRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuItemResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.item.manage",
        request_id=request_id_ctx.get(),
    )
    return menu_service.archive_item(
        context=ctx,
        organization_id=organization_id,
        menu_id=menu_id,
        item_id=item_id,
        expected_version=payload.expected_version,
    )


@router.put(
    "/menus/{menu_id}/items/{item_id}/variants",
    response_model=MenuItemResponse,
    summary="Replace variants for an item (requires menu.item.manage & menu.pricing.manage)",
)
def replace_item_variants(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: ItemVariantsReplaceRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuItemResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.item.manage",
        request_id=request_id_ctx.get(),
    )
    authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.pricing.manage",
        request_id=request_id_ctx.get(),
    )
    return menu_service.replace_variants(
        context=ctx,
        organization_id=organization_id,
        menu_id=menu_id,
        item_id=item_id,
        payload=payload,
    )


@router.put(
    "/menus/{menu_id}/items/{item_id}/modifiers",
    response_model=MenuItemResponse,
    summary="Replace modifier groups attached to an item",
)
def replace_item_modifiers(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    item_id: uuid.UUID,
    payload: ItemModifierGroupsReplaceRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> MenuItemResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.item.manage",
        request_id=request_id_ctx.get(),
    )
    return menu_service.replace_item_modifier_groups(
        context=ctx,
        organization_id=organization_id,
        menu_id=menu_id,
        item_id=item_id,
        payload=payload,
    )


@router.post(
    "/menus/{menu_id}/items/{item_id}/image",
    response_model=StorageAssetResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Upload menu item image via configured StorageProvider (503 when unconfigured)",
)
async def upload_item_image(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    item_id: uuid.UUID,
    file: UploadFile = File(...),  # noqa: B008
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
    storage: StorageProvider = Depends(get_storage_provider),  # noqa: B008
) -> StorageAssetResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.item.manage",
        request_id=request_id_ctx.get(),
    )
    data = await file.read()
    asset = menu_service.attach_item_image(
        context=ctx,
        organization_id=organization_id,
        menu_id=menu_id,
        item_id=item_id,
        storage=storage,
        filename=file.filename,
        content_type=file.content_type or "application/octet-stream",
        data=data,
    )
    return StorageAssetResponse.model_validate(asset)


@router.put(
    "/menus/{menu_id}/items/{item_id}/branch-overrides/{branch_id}",
    response_model=BranchOverrideResponse,
    summary="Upsert branch-specific item availability, visibility, or price override",
)
def upsert_branch_override(
    organization_id: uuid.UUID,
    menu_id: uuid.UUID,
    item_id: uuid.UUID,
    branch_id: uuid.UUID,
    payload: BranchOverrideUpsertRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> BranchOverrideResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.item.manage",
        request_id=request_id_ctx.get(),
    )
    if payload.price_override is not None:
        authz.authorize_organization(
            user=auth.user,
            mfa_verified=auth.session.mfa_verified,
            organization_id=organization_id,
            permission="menu.pricing.manage",
            request_id=request_id_ctx.get(),
        )
    row = menu_service.upsert_branch_override(
        context=ctx,
        organization_id=organization_id,
        menu_id=menu_id,
        item_id=item_id,
        branch_id=branch_id,
        payload=payload,
    )
    return BranchOverrideResponse.model_validate(row)


# --- Reusable modifier groups ---


@router.get(
    "/modifier-groups",
    response_model=list[ModifierGroupResponse],
    summary="List organization modifier groups with options",
)
def list_modifier_groups(
    organization_id: uuid.UUID,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> list[ModifierGroupResponse]:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.read",
        request_id=request_id_ctx.get(),
    )
    return menu_service.list_modifier_groups(context=ctx, organization_id=organization_id)


@router.post(
    "/modifier-groups",
    response_model=ModifierGroupResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a reusable modifier group",
)
def create_modifier_group(
    organization_id: uuid.UUID,
    payload: ModifierGroupCreateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> ModifierGroupResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.modifier.manage",
        request_id=request_id_ctx.get(),
    )
    if any(opt.price_adjustment != Decimal("0.00") for opt in payload.options):
        authz.authorize_organization(
            user=auth.user,
            mfa_verified=auth.session.mfa_verified,
            organization_id=organization_id,
            permission="menu.pricing.manage",
            request_id=request_id_ctx.get(),
        )
    return menu_service.create_modifier_group(
        context=ctx, organization_id=organization_id, payload=payload
    )


@router.patch(
    "/modifier-groups/{group_id}",
    response_model=ModifierGroupResponse,
    summary="Update modifier group metadata or selection rules",
)
def update_modifier_group(
    organization_id: uuid.UUID,
    group_id: uuid.UUID,
    payload: ModifierGroupUpdateRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> ModifierGroupResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.modifier.manage",
        request_id=request_id_ctx.get(),
    )
    return menu_service.update_modifier_group(
        context=ctx, organization_id=organization_id, group_id=group_id, payload=payload
    )


@router.put(
    "/modifier-groups/{group_id}/options",
    response_model=ModifierGroupResponse,
    summary="Replace options for a modifier group",
)
def replace_modifier_options(
    organization_id: uuid.UUID,
    group_id: uuid.UUID,
    payload: ModifierOptionsReplaceRequest,
    auth: AuthenticatedSession = Depends(get_current_session),  # noqa: B008
    authz: AuthorizationService = Depends(get_authorization_service),  # noqa: B008
    menu_service: MenuService = Depends(get_menu_service),  # noqa: B008
) -> ModifierGroupResponse:
    ctx = authz.authorize_organization(
        user=auth.user,
        mfa_verified=auth.session.mfa_verified,
        organization_id=organization_id,
        permission="menu.modifier.manage",
        request_id=request_id_ctx.get(),
    )
    if any(opt.price_adjustment != Decimal("0.00") for opt in payload.options):
        authz.authorize_organization(
            user=auth.user,
            mfa_verified=auth.session.mfa_verified,
            organization_id=organization_id,
            permission="menu.pricing.manage",
            request_id=request_id_ctx.get(),
        )
    return menu_service.replace_modifier_options(
        context=ctx, organization_id=organization_id, group_id=group_id, payload=payload
    )
