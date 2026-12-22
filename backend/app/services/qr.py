"""Service layer for WHITE tables, secure QR credentials, guest sessions & public menu.

Security invariants:
- QR tokens and guest session tokens are 256-bit CSPRNG strings stored ONLY as SHA-256
  hex digests. Raw QR tokens are returned once upon creation or rotation.
- Public QR resolution uses narrow, fixed-search-path SECURITY DEFINER functions
  (`mysa_resolve_qr_by_hash`, `mysa_lookup_guest_session_by_hash`) with zero dynamic SQL.
- All subsequent queries run under branch-scoped `TenantContext` + PostgreSQL FORCE RLS.
- Only `published` menu versions assigned to the resolved branch are ever exposed.
  Drafts and archived menus are strictly excluded.
- Published snapshots are overlaid with branch-specific `menu_item_branch_overrides`.
- Zero internal database IDs, staff details, or private org data leak into public responses.
- Zero personal guest data is stored on `guest_sessions`.
"""

from __future__ import annotations

import io
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

import segno
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.catalog_ref import catalog_ref
from app.core.config import Settings
from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.security import generate_opaque_token, hash_token
from app.core.tenant import TenantContext, apply_tenant_context
from app.models.menu import Menu, MenuBranchAssignment, MenuItemBranchOverride, MenuVersion
from app.models.organization import Branch, Brand, Organization
from app.models.qr import DiningTable, GuestSession, QrIdentity
from app.schemas.qr import (
    DiningTableCreateRequest,
    DiningTableResponse,
    DiningTableUpdateRequest,
    PublicCustomerMenuResponse,
    PublicItemVariant,
    PublicMenuCategory,
    PublicMenuDetail,
    PublicMenuItem,
    PublicModifierGroup,
    PublicModifierOption,
    PublicQrResolveResponse,
    PublicTableInfo,
    PublicVenueInfo,
    QrIdentityCreateRequest,
    QrIdentityIssuedResponse,
    QrIdentityResponse,
)
from app.services.audit import AuditService

SELECTION_RULE = (
    "branch_assignment_order > menu_order > all_day_preferred > latest_published"
)


def _money_str(value: Decimal) -> str:
    return f"{value.quantize(Decimal('0.01'))}"


def _build_qr_svg(url: str) -> str:
    qr = segno.make(url, error="m")
    buf = io.BytesIO()
    qr.save(buf, kind="svg", xmldecl=False, scale=6, border=2, dark="#1b1a17", light="#faf8f4")
    return buf.getvalue().decode("utf-8")


def _new_qr_token() -> tuple[str, str, str]:
    raw = generate_opaque_token(32)
    return raw, hash_token(raw), raw[:8]


class QrService:
    """Admin table/QR management plus anonymous customer QR resolution and menu serving."""

    def __init__(self, *, session: Session, settings: Settings) -> None:
        self._db = session
        self._settings = settings
        self._audit = AuditService(session)

    # --- Helpers ---

    def _public_qr_url(self, raw_token: str) -> str:
        base = self._settings.FRONTEND_BASE_URL.rstrip("/")
        return f"{base}/m/{raw_token}"

    def _get_table(
        self,
        *,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        table_id: uuid.UUID,
        for_update: bool = False,
    ) -> DiningTable:
        stmt = select(DiningTable).where(
            DiningTable.id == table_id,
            DiningTable.organization_id == organization_id,
            DiningTable.branch_id == branch_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        row = self._db.execute(stmt).scalar_one_or_none()
        if row is None:
            raise NotFoundError("Dining table was not found.")
        return row

    def _get_qr(
        self,
        *,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        qr_id: uuid.UUID,
        for_update: bool = False,
    ) -> QrIdentity:
        stmt = select(QrIdentity).where(
            QrIdentity.id == qr_id,
            QrIdentity.organization_id == organization_id,
            QrIdentity.branch_id == branch_id,
        )
        if for_update:
            stmt = stmt.with_for_update()
        row = self._db.execute(stmt).scalar_one_or_none()
        if row is None:
            raise NotFoundError("QR identity was not found.")
        return row

    def _ensure_branch_in_org(self, *, organization_id: uuid.UUID, branch_id: uuid.UUID) -> Branch:
        branch = self._db.execute(
            select(Branch).where(
                Branch.id == branch_id,
                Branch.organization_id == organization_id,
            )
        ).scalar_one_or_none()
        if branch is None:
            raise NotFoundError("Branch was not found in this organization.")
        return branch

    def _select_published_menu(
        self, *, organization_id: uuid.UUID, branch_id: uuid.UUID
    ) -> tuple[Menu, MenuVersion] | None:
        """Deterministically resolve the active published menu assigned to a branch."""
        row = (
            self._db.execute(
                select(Menu, MenuVersion)
                .join(
                    MenuBranchAssignment,
                    (MenuBranchAssignment.menu_id == Menu.id)
                    & (MenuBranchAssignment.organization_id == Menu.organization_id),
                )
                .join(
                    MenuVersion,
                    MenuVersion.id == Menu.current_published_version_id,
                )
                .where(
                    MenuBranchAssignment.organization_id == organization_id,
                    MenuBranchAssignment.branch_id == branch_id,
                    MenuBranchAssignment.is_active.is_(True),
                    Menu.status == "published",
                    Menu.archived_at.is_(None),
                    Menu.current_published_version_id.is_not(None),
                )
                .order_by(
                    MenuBranchAssignment.display_order.asc(),
                    Menu.display_order.asc(),
                    # Prefer all_day menus deterministically when order ties.
                    text("CASE WHEN menus.menu_type = 'all_day' THEN 0 ELSE 1 END ASC"),
                    Menu.updated_at.desc(),
                    Menu.id.asc(),
                )
                .limit(1)
            )
            .first()
        )
        if row is None:
            return None
        return row[0], row[1]

    def _build_public_menu_detail(
        self,
        *,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        menu: Menu,
        version: MenuVersion,
    ) -> PublicMenuDetail:
        overrides_rows = (
            self._db.execute(
                select(MenuItemBranchOverride).where(
                    MenuItemBranchOverride.organization_id == organization_id,
                    MenuItemBranchOverride.branch_id == branch_id,
                )
            )
            .scalars()
            .all()
        )
        overrides: dict[str, MenuItemBranchOverride] = {
            str(o.item_id): o for o in overrides_rows
        }

        snap: dict[str, Any] = version.snapshot
        public_categories: list[PublicMenuCategory] = []

        for cat in snap.get("categories", []):
            public_items: list[PublicMenuItem] = []
            for it in cat.get("items", []):
                item_id = str(it.get("id", ""))
                ovr = overrides.get(item_id)
                if ovr is not None and ovr.is_visible_override is False:
                    continue

                avail_status = str(it.get("availability_status", "available"))
                avail_reason = it.get("availability_reason")
                base_price = it.get("base_price")
                has_variants = bool(it.get("has_variants", False))

                if ovr is not None:
                    avail_status = ovr.availability_status
                    avail_reason = ovr.availability_reason
                    if not has_variants and ovr.price_override is not None:
                        base_price = _money_str(ovr.price_override)

                public_items.append(
                    PublicMenuItem(
                        item_ref=catalog_ref(version.id, "item", item_id),
                        name=str(it.get("name", "")),
                        short_description=it.get("short_description"),
                        full_description=it.get("full_description"),
                        has_variants=has_variants,
                        base_price=base_price,
                        currency_code=str(it.get("currency_code", menu.currency_code)),
                        prep_time_minutes=it.get("prep_time_minutes"),
                        availability_status=avail_status,
                        availability_reason=avail_reason,
                        allergen_status=str(it.get("allergen_status", "unknown")),
                        dietary_labels=list(it.get("dietary_labels", [])),
                        allergen_codes=list(it.get("allergen_codes", [])),
                        variants=[
                            PublicItemVariant(
                                variant_ref=catalog_ref(
                                    version.id, "variant", str(v.get("id", ""))
                                ),
                                name=str(v.get("name", "")),
                                price=str(v.get("price", "0.00")),
                                is_default=bool(v.get("is_default", False)),
                            )
                            for v in it.get("variants", [])
                        ],
                        modifier_groups=[
                            PublicModifierGroup(
                                group_ref=catalog_ref(version.id, "group", str(g.get("id", ""))),
                                name=str(g.get("name", "")),
                                description=g.get("description"),
                                selection_type=str(g.get("selection_type", "single")),
                                is_required=bool(g.get("is_required", False)),
                                min_selections=int(g.get("min_selections", 0)),
                                max_selections=int(g.get("max_selections", 1)),
                                options=[
                                    PublicModifierOption(
                                        option_ref=catalog_ref(
                                            version.id, "option", str(o.get("id", ""))
                                        ),
                                        name=str(o.get("name", "")),
                                        price_adjustment=str(o.get("price_adjustment", "0.00")),
                                        is_default=bool(o.get("is_default", False)),
                                    )
                                    for o in g.get("options", [])
                                ],
                            )
                            for g in it.get("modifier_groups", [])
                        ],
                    )
                )

            if public_items:
                public_categories.append(
                    PublicMenuCategory(
                        name=str(cat.get("name", "")),
                        description=cat.get("description"),
                        items=public_items,
                    )
                )

        return PublicMenuDetail(
            name=str(snap.get("name", menu.name)),
            description=snap.get("description"),
            menu_type=str(snap.get("menu_type", menu.menu_type)),
            locale=str(snap.get("locale", menu.locale)),
            timezone=str(snap.get("timezone", menu.timezone)),
            currency_code=str(snap.get("currency_code", menu.currency_code)),
            published_version_number=version.version_number,
            published_at=snap.get("published_at") or version.published_at.isoformat(),
            selection_rule=SELECTION_RULE,
            categories=public_categories,
        )

    # --- Admin: Dining Tables ---

    def list_tables(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        include_archived: bool = False,
    ) -> list[DiningTableResponse]:
        apply_tenant_context(self._db, context)
        self._ensure_branch_in_org(organization_id=organization_id, branch_id=branch_id)
        stmt = select(DiningTable).where(
            DiningTable.organization_id == organization_id,
            DiningTable.branch_id == branch_id,
        )
        if not include_archived:
            stmt = stmt.where(DiningTable.status != "archived")
        stmt = stmt.order_by(DiningTable.display_order.asc(), DiningTable.table_code.asc())
        rows = self._db.execute(stmt).scalars().all()
        return [DiningTableResponse.model_validate(r) for r in rows]

    def create_table(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        payload: DiningTableCreateRequest,
    ) -> DiningTableResponse:
        apply_tenant_context(self._db, context)
        self._ensure_branch_in_org(organization_id=organization_id, branch_id=branch_id)
        tbl = DiningTable(
            organization_id=organization_id,
            branch_id=branch_id,
            table_code=payload.table_code.strip(),
            label=payload.label,
            area_section=payload.area_section,
            capacity=payload.capacity,
            display_order=payload.display_order,
            status="active",
        )
        self._db.add(tbl)
        try:
            self._db.flush()
        except IntegrityError as exc:
            self._db.rollback()
            raise ConflictError("A table with this code already exists in this branch.") from exc

        self._audit.record(
            context=context,
            action="table.created",
            entity_type="dining_table",
            entity_id=tbl.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"table_code": tbl.table_code, "label": tbl.label},
        )
        self._db.flush()
        self._db.refresh(tbl)
        result = DiningTableResponse.model_validate(tbl)
        self._db.commit()
        return result

    def update_table(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        table_id: uuid.UUID,
        payload: DiningTableUpdateRequest,
    ) -> DiningTableResponse:
        apply_tenant_context(self._db, context)
        tbl = self._get_table(
            organization_id=organization_id,
            branch_id=branch_id,
            table_id=table_id,
            for_update=True,
        )
        if tbl.status == "archived":
            raise AppError(
                code="resource_archived",
                message="Archived tables cannot be modified.",
                status_code=409,
            )
        fields = payload.model_fields_set
        for field in ("label", "area_section", "capacity", "display_order", "status"):
            if field in fields:
                val = getattr(payload, field)
                if field in {"label", "display_order", "status"} and val is None:
                    continue
                setattr(tbl, field, val)
        self._db.flush()
        self._audit.record(
            context=context,
            action="table.updated",
            entity_type="dining_table",
            entity_id=tbl.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"changed_fields": sorted(fields), "status": tbl.status},
        )
        self._db.flush()
        self._db.refresh(tbl)
        result = DiningTableResponse.model_validate(tbl)
        self._db.commit()
        return result

    def deactivate_table(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        table_id: uuid.UUID,
    ) -> DiningTableResponse:
        apply_tenant_context(self._db, context)
        tbl = self._get_table(
            organization_id=organization_id,
            branch_id=branch_id,
            table_id=table_id,
            for_update=True,
        )
        tbl.status = "inactive"
        self._db.flush()
        self._audit.record(
            context=context,
            action="table.deactivated",
            entity_type="dining_table",
            entity_id=tbl.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"table_code": tbl.table_code},
        )
        self._db.flush()
        self._db.refresh(tbl)
        result = DiningTableResponse.model_validate(tbl)
        self._db.commit()
        return result

    # --- Admin: QR Identities ---

    def list_qrs(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
    ) -> list[QrIdentityResponse]:
        apply_tenant_context(self._db, context)
        self._ensure_branch_in_org(organization_id=organization_id, branch_id=branch_id)
        rows = (
            self._db.execute(
                select(QrIdentity)
                .where(
                    QrIdentity.organization_id == organization_id,
                    QrIdentity.branch_id == branch_id,
                )
                .order_by(QrIdentity.created_at.desc())
            )
            .scalars()
            .all()
        )
        return [QrIdentityResponse.model_validate(r) for r in rows]

    def get_qr(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        qr_id: uuid.UUID,
    ) -> QrIdentityResponse:
        apply_tenant_context(self._db, context)
        row = self._get_qr(organization_id=organization_id, branch_id=branch_id, qr_id=qr_id)
        return QrIdentityResponse.model_validate(row)

    def create_qr(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        payload: QrIdentityCreateRequest,
    ) -> QrIdentityIssuedResponse:
        apply_tenant_context(self._db, context)
        self._ensure_branch_in_org(organization_id=organization_id, branch_id=branch_id)

        if payload.target_type == "table":
            if payload.table_id is None:
                raise AppError(
                    code="table_required",
                    message="table_id is required when target_type is 'table'.",
                    status_code=422,
                )
            table = self._get_table(
                organization_id=organization_id,
                branch_id=branch_id,
                table_id=payload.table_id,
            )
            if table.status != "active":
                raise AppError(
                    code="table_inactive",
                    message="Cannot issue a QR credential for an inactive or archived table.",
                    status_code=409,
                )
        elif payload.table_id is not None:
            raise AppError(
                code="invalid_target",
                message="table_id must be null when target_type is 'branch'.",
                status_code=422,
            )

        if payload.expires_at is not None and payload.expires_at <= datetime.now(UTC):
            raise AppError(
                code="invalid_expiry",
                message="expires_at must be in the future.",
                status_code=422,
            )

        raw_token, token_hash, token_prefix = _new_qr_token()
        qr = QrIdentity(
            organization_id=organization_id,
            branch_id=branch_id,
            table_id=payload.table_id,
            target_type=payload.target_type,
            label=payload.label.strip() if payload.label and payload.label.strip() else None,
            token_hash=token_hash,
            token_prefix=token_prefix,
            status="active",
            expires_at=payload.expires_at,
            created_by_user_id=context.user_id,
        )
        self._db.add(qr)
        self._db.flush()
        self._audit.record(
            context=context,
            action="qr.created",
            entity_type="qr_identity",
            entity_id=qr.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={
                "target_type": qr.target_type,
                "table_id": str(qr.table_id) if qr.table_id else None,
                "token_prefix": qr.token_prefix,
            },
        )
        self._db.flush()
        self._db.refresh(qr)
        public_url = self._public_qr_url(raw_token)
        result = QrIdentityIssuedResponse(
            qr=QrIdentityResponse.model_validate(qr),
            raw_token=raw_token,
            public_url=public_url,
            qr_svg=_build_qr_svg(public_url),
        )
        self._db.commit()
        return result

    def set_qr_status(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        qr_id: uuid.UUID,
        status: str,
    ) -> QrIdentityResponse:
        apply_tenant_context(self._db, context)
        qr = self._get_qr(
            organization_id=organization_id,
            branch_id=branch_id,
            qr_id=qr_id,
            for_update=True,
        )
        if qr.status == "revoked":
            raise AppError(
                code="qr_revoked",
                message="Revoked QR credentials cannot be reactivated. Issue or rotate a new QR.",
                status_code=409,
            )
        qr.status = status
        self._db.flush()
        self._audit.record(
            context=context,
            action="qr.status_updated",
            entity_type="qr_identity",
            entity_id=qr.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"status": status, "token_prefix": qr.token_prefix},
        )
        self._db.flush()
        self._db.refresh(qr)
        result = QrIdentityResponse.model_validate(qr)
        self._db.commit()
        return result

    def revoke_qr(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        qr_id: uuid.UUID,
    ) -> QrIdentityResponse:
        apply_tenant_context(self._db, context)
        qr = self._get_qr(
            organization_id=organization_id,
            branch_id=branch_id,
            qr_id=qr_id,
            for_update=True,
        )
        if qr.status != "revoked":
            qr.status = "revoked"
            qr.revoked_at = datetime.now(UTC)
            qr.revoked_by_user_id = context.user_id
        self._db.flush()
        self._audit.record(
            context=context,
            action="qr.revoked",
            entity_type="qr_identity",
            entity_id=qr.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"token_prefix": qr.token_prefix},
        )
        self._db.flush()
        self._db.refresh(qr)
        result = QrIdentityResponse.model_validate(qr)
        self._db.commit()
        return result

    def rotate_qr(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        qr_id: uuid.UUID,
    ) -> QrIdentityIssuedResponse:
        """Atomically revoke the existing QR identity and issue a replacement token."""
        apply_tenant_context(self._db, context)
        old_qr = self._get_qr(
            organization_id=organization_id,
            branch_id=branch_id,
            qr_id=qr_id,
            for_update=True,
        )
        now = datetime.now(UTC)
        if old_qr.status != "revoked":
            old_qr.status = "revoked"
            old_qr.revoked_at = now
            old_qr.revoked_by_user_id = context.user_id

        raw_token, token_hash, token_prefix = _new_qr_token()
        new_qr = QrIdentity(
            organization_id=organization_id,
            branch_id=branch_id,
            table_id=old_qr.table_id,
            target_type=old_qr.target_type,
            label=old_qr.label,
            token_hash=token_hash,
            token_prefix=token_prefix,
            status="active",
            expires_at=old_qr.expires_at if old_qr.expires_at and old_qr.expires_at > now else None,
            rotated_from_qr_id=old_qr.id,
            created_by_user_id=context.user_id,
        )
        self._db.add(new_qr)
        self._db.flush()
        self._audit.record(
            context=context,
            action="qr.rotated",
            entity_type="qr_identity",
            entity_id=new_qr.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={
                "rotated_from_qr_id": str(old_qr.id),
                "old_prefix": old_qr.token_prefix,
                "new_prefix": new_qr.token_prefix,
            },
        )
        self._db.flush()
        self._db.refresh(new_qr)
        public_url = self._public_qr_url(raw_token)
        result = QrIdentityIssuedResponse(
            qr=QrIdentityResponse.model_validate(new_qr),
            raw_token=raw_token,
            public_url=public_url,
            qr_svg=_build_qr_svg(public_url),
        )
        self._db.commit()
        return result

    # --- Public Anonymous Customer Resolution & Menu ---

    def resolve_qr(
        self,
        *,
        raw_token: str,
        existing_session_token: str | None,
    ) -> tuple[PublicQrResolveResponse, str | None]:
        """Resolve an opaque QR token and create/renew an independent anonymous guest session.

        Returns `(response, new_session_cookie_token_or_none)`.
        """
        cleaned = raw_token.strip()
        if len(cleaned) < 16 or len(cleaned) > 128:
            raise AppError(
                code="invalid_qr",
                message="This QR code is not valid.",
                status_code=404,
            )

        row = (
            self._db.execute(
                text("SELECT * FROM public.mysa_resolve_qr_by_hash(:h)"),
                {"h": hash_token(cleaned)},
            )
            .mappings()
            .first()
        )
        if row is None:
            raise AppError(
                code="invalid_qr",
                message="This QR code is not valid.",
                status_code=404,
            )

        now = datetime.now(UTC)
        if row["qr_status"] == "revoked":
            raise AppError(
                code="qr_revoked",
                message="This QR code is no longer valid. Please ask the venue for a new code.",
                status_code=410,
            )
        if row["qr_status"] != "active":
            raise AppError(
                code="qr_inactive",
                message="This QR code is currently inactive.",
                status_code=410,
            )
        if row["qr_expires_at"] is not None and row["qr_expires_at"] <= now:
            raise AppError(
                code="qr_expired",
                message="This QR code has expired.",
                status_code=410,
            )
        if row["org_status"] != "active" or row["branch_status"] != "active":
            raise AppError(
                code="venue_unavailable",
                message="This venue is currently unavailable for digital menu access.",
                status_code=410,
            )
        if row["target_type"] == "table" and row["table_status"] != "active":
            raise AppError(
                code="table_inactive",
                message="This table is currently inactive. Please speak with a host.",
                status_code=410,
            )

        org_id: uuid.UUID = row["organization_id"]
        branch_id: uuid.UUID = row["branch_id"]
        table_id: uuid.UUID | None = row["table_id"]
        qr_id: uuid.UUID = row["qr_id"]

        ctx = TenantContext.for_branch(
            org_id,
            branch_id,
            actor_type="guest",
            actor_id="anonymous",
        )
        apply_tenant_context(self._db, ctx)

        # Increment scan counters safely.
        qr_row = self._db.execute(
            select(QrIdentity).where(QrIdentity.id == qr_id).with_for_update()
        ).scalar_one()
        qr_row.scan_count += 1
        qr_row.last_scanned_at = now

        selected = self._select_published_menu(organization_id=org_id, branch_id=branch_id)
        menu_id = selected[0].id if selected else None
        version_id = selected[1].id if selected else None
        expires_at = now + timedelta(seconds=self._settings.GUEST_SESSION_TTL_SECONDS)

        # Reuse ONLY if this browser already has an active session for the exact same QR.
        session_row: GuestSession | None = None
        new_cookie_token: str | None = None
        if existing_session_token:
            existing = self._db.execute(
                select(GuestSession).where(
                    GuestSession.session_token_hash == hash_token(existing_session_token),
                    GuestSession.qr_identity_id == qr_id,
                    GuestSession.status == "active",
                )
            ).scalar_one_or_none()
            if existing is not None and existing.expires_at > now:
                session_row = existing
                session_row.last_seen_at = now
                session_row.expires_at = expires_at
                session_row.resolved_menu_id = menu_id
                session_row.resolved_menu_version_id = version_id

        if session_row is None:
            new_cookie_token = generate_opaque_token(32)
            public_ref = secrets.token_urlsafe(18)
            session_row = GuestSession(
                organization_id=org_id,
                branch_id=branch_id,
                table_id=table_id,
                qr_identity_id=qr_id,
                public_reference=public_ref,
                session_token_hash=hash_token(new_cookie_token),
                status="active",
                resolved_menu_id=menu_id,
                resolved_menu_version_id=version_id,
                expires_at=expires_at,
                last_seen_at=now,
            )
            self._db.add(session_row)

        self._db.flush()
        venue = PublicVenueInfo(
            brand_name=str(row["brand_public_display_name"] or row["brand_name"]),
            branch_name=str(row["branch_name"]),
            city=str(row["branch_city"]),
            state_region=str(row["branch_state_region"]),
            timezone=str(row["branch_timezone"]),
            currency_code=str(row["branch_currency_code"]),
        )
        table_info = (
            PublicTableInfo(
                label=str(row["table_label"]),
                area_section=row["table_area_section"],
            )
            if table_id is not None and row["table_label"] is not None
            else None
        )
        result = PublicQrResolveResponse(
            public_reference=session_row.public_reference,
            expires_at=session_row.expires_at,
            venue=venue,
            table=table_info,
            has_published_menu=selected is not None,
        )
        self._db.commit()
        return result, new_cookie_token

    def get_public_menu(
        self,
        *,
        public_reference: str,
        session_cookie_token: str | None,
    ) -> PublicCustomerMenuResponse:
        if not session_cookie_token:
            raise AppError(
                code="guest_session_required",
                message="Please scan a valid venue QR code to open the digital menu.",
                status_code=401,
            )

        sess = (
            self._db.execute(
                text("SELECT * FROM public.mysa_lookup_guest_session_by_hash(:h)"),
                {"h": hash_token(session_cookie_token)},
            )
            .mappings()
            .first()
        )
        if sess is None or sess["public_reference"] != public_reference:
            raise AppError(
                code="guest_session_invalid",
                message="Your menu session is invalid or does not match this link.",
                status_code=401,
            )

        now = datetime.now(UTC)
        if sess["status"] != "active" or sess["expires_at"] <= now:
            raise AppError(
                code="guest_session_expired",
                message="Your menu session has expired. Please scan the QR code again.",
                status_code=401,
            )

        org_id: uuid.UUID = sess["organization_id"]
        branch_id: uuid.UUID = sess["branch_id"]
        table_id: uuid.UUID | None = sess["table_id"]
        qr_id: uuid.UUID = sess["qr_identity_id"]

        ctx = TenantContext.for_branch(
            org_id,
            branch_id,
            actor_type="guest",
            actor_id="anonymous",
        )
        apply_tenant_context(self._db, ctx)

        qr_row = self._db.execute(
            select(QrIdentity).where(QrIdentity.id == qr_id)
        ).scalar_one_or_none()
        if qr_row is None or qr_row.status == "revoked":
            raise AppError(
                code="qr_revoked",
                message="This QR code has been revoked. Please request a fresh code from staff.",
                status_code=410,
            )

        org = self._db.execute(
            select(Organization).where(Organization.id == org_id)
        ).scalar_one_or_none()
        branch = self._db.execute(
            select(Branch).where(Branch.id == branch_id, Branch.organization_id == org_id)
        ).scalar_one_or_none()
        if org is None or branch is None or org.status != "active" or branch.status != "active":
            raise AppError(
                code="venue_unavailable",
                message="This venue is currently unavailable.",
                status_code=410,
            )
        brand = self._db.execute(
            select(Brand).where(Brand.id == branch.brand_id, Brand.organization_id == org_id)
        ).scalar_one()

        table_info: PublicTableInfo | None = None
        if table_id is not None:
            table_row = self._db.execute(
                select(DiningTable).where(
                    DiningTable.id == table_id,
                    DiningTable.organization_id == org_id,
                    DiningTable.branch_id == branch_id,
                )
            ).scalar_one_or_none()
            if table_row is None or table_row.status != "active":
                raise AppError(
                    code="table_inactive",
                    message="This table is currently inactive.",
                    status_code=410,
                )
            table_info = PublicTableInfo(label=table_row.label, area_section=table_row.area_section)

        selected = self._select_published_menu(organization_id=org_id, branch_id=branch_id)
        menu_detail: PublicMenuDetail | None = None
        unavailable_reason: str | None = None
        if selected is None:
            unavailable_reason = "no_published_menu"
        else:
            menu_row, version_row = selected
            menu_detail = self._build_public_menu_detail(
                organization_id=org_id,
                branch_id=branch_id,
                menu=menu_row,
                version=version_row,
            )
            if not menu_detail.categories:
                unavailable_reason = "menu_empty"

        venue = PublicVenueInfo(
            brand_name=brand.public_display_name or brand.name,
            branch_name=branch.name,
            city=branch.city,
            state_region=branch.state_region,
            timezone=branch.timezone,
            currency_code=branch.currency_code,
        )
        return PublicCustomerMenuResponse(
            public_reference=public_reference,
            session_expires_at=sess["expires_at"],
            venue=venue,
            table=table_info,
            menu=menu_detail,
            unavailable_reason=unavailable_reason,
        )

    def end_guest_session(self, *, session_cookie_token: str | None) -> None:
        if not session_cookie_token:
            return
        sess = (
            self._db.execute(
                text("SELECT * FROM public.mysa_lookup_guest_session_by_hash(:h)"),
                {"h": hash_token(session_cookie_token)},
            )
            .mappings()
            .first()
        )
        if sess is None:
            return
        ctx = TenantContext.for_branch(
            sess["organization_id"],
            sess["branch_id"],
            actor_type="guest",
            actor_id="anonymous",
        )
        apply_tenant_context(self._db, ctx)
        row = self._db.execute(
            select(GuestSession).where(GuestSession.id == sess["session_id"]).with_for_update()
        ).scalar_one_or_none()
        if row is not None and row.status != "revoked":
            row.status = "revoked"
            row.revoked_at = datetime.now(UTC)
            self._db.commit()
