"""WHITE onboarding state machine and normalized restaurant venue configuration services.

Enforces:
- Server-authoritative onboarding progression:
    not_started -> organization_created -> brand_configured
                -> branch_created -> venue_configured -> completed
- Atomic organization + built-in `org_owner` membership provisioning via
  `public.mysa_provision_org_with_owner(...)` (never lets callers pass a role).
- Strict overlap validation for operating hours (including overnight intervals).
- Versioned, auditable venue policies (no hardcoded statutory tax rates).
- Tenant-scoped storage metadata with MIME/magic-byte/size validation.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError, ConflictError, NotFoundError
from app.core.tenant import TenantContext, apply_tenant_context
from app.models.organization import Branch, Brand, Organization
from app.models.venue import (
    OnboardingSession,
    StorageAsset,
    VenueOperatingHours,
    VenuePolicy,
    VenueProfile,
    VenueServiceMode,
)
from app.schemas.venue import (
    OnboardingBranchRequest,
    OnboardingBrandRequest,
    OnboardingOrganizationRequest,
    OnboardingVenuePayload,
    OperatingHoursInterval,
    PoliciesPayload,
    ServiceModesPayload,
    VenueProfilePayload,
)
from app.services.audit import AuditService
from app.services.storage import StorageProvider

_STEP_ORDER: dict[str, int] = {
    "not_started": 0,
    "organization_created": 1,
    "brand_configured": 2,
    "branch_created": 3,
    "venue_configured": 4,
    "completed": 5,
}


class InvalidTransitionError(AppError):
    def __init__(self, message: str) -> None:
        super().__init__(
            code="invalid_onboarding_transition",
            message=message,
            status_code=409,
        )


def _minutes_of_day(hour: int, minute: int) -> int:
    return hour * 60 + minute


def validate_operating_hours_no_overlap(intervals: list[OperatingHoursInterval]) -> None:
    """Reject closed/open conflicts and overlapping intervals within/across overnight days."""
    # Map each interval onto linear week minutes [0, 10080) and detect overlaps.
    by_day_closed: dict[int, bool] = {}
    by_day_open: dict[int, bool] = {}
    spans: list[tuple[int, int, int]] = []

    for item in intervals:
        if item.is_closed:
            if by_day_open.get(item.day_of_week):
                raise ConflictError(
                    f"Day {item.day_of_week} cannot have both closed and open intervals."
                )
            by_day_closed[item.day_of_week] = True
            continue

        if by_day_closed.get(item.day_of_week):
            raise ConflictError(
                f"Day {item.day_of_week} cannot have both closed and open intervals."
            )
        by_day_open[item.day_of_week] = True
        assert item.open_time is not None and item.close_time is not None
        start = item.day_of_week * 1440 + _minutes_of_day(
            item.open_time.hour, item.open_time.minute
        )
        end = item.day_of_week * 1440 + _minutes_of_day(
            item.close_time.hour, item.close_time.minute
        )
        if item.spans_overnight:
            end += 1440
        if end > 10080:
            # Split wrap-around from Sunday night into Monday morning.
            spans.append((start, 10080, item.day_of_week))
            spans.append((0, end - 10080, 0))
        else:
            spans.append((start, end, item.day_of_week))

    spans.sort(key=lambda s: (s[0], s[1]))
    for idx in range(1, len(spans)):
        prev_start, prev_end, prev_day = spans[idx - 1]
        cur_start, _cur_end, cur_day = spans[idx]
        if cur_start < prev_end:
            raise ConflictError(
                f"Overlapping operating hours detected between day {prev_day} and day {cur_day}."
            )


class VenueConfigService:
    """Manages normalized venue profile, operating hours, service modes, and versioned policies."""

    def __init__(self, session: Session) -> None:
        self._db = session
        self._audit = AuditService(session)

    def get_venue_config(
        self, *, context: TenantContext, organization_id: uuid.UUID, branch_id: uuid.UUID
    ) -> tuple[
        VenueProfile | None,
        list[VenueOperatingHours],
        list[VenueServiceMode],
        list[VenuePolicy],
    ]:
        apply_tenant_context(self._db, context)
        profile = self._db.execute(
            select(VenueProfile).where(
                VenueProfile.organization_id == organization_id,
                VenueProfile.branch_id == branch_id,
            )
        ).scalar_one_or_none()
        hours = list(
            self._db.execute(
                select(VenueOperatingHours)
                .where(
                    VenueOperatingHours.organization_id == organization_id,
                    VenueOperatingHours.branch_id == branch_id,
                )
                .order_by(VenueOperatingHours.day_of_week.asc(), VenueOperatingHours.interval_order)
            )
            .scalars()
            .all()
        )
        services = list(
            self._db.execute(
                select(VenueServiceMode)
                .where(
                    VenueServiceMode.organization_id == organization_id,
                    VenueServiceMode.branch_id == branch_id,
                )
                .order_by(VenueServiceMode.service_mode.asc())
            )
            .scalars()
            .all()
        )
        policies = list(
            self._db.execute(
                select(VenuePolicy)
                .where(
                    VenuePolicy.organization_id == organization_id,
                    VenuePolicy.branch_id == branch_id,
                    VenuePolicy.is_active.is_(True),
                )
                .order_by(VenuePolicy.policy_type.asc())
            )
            .scalars()
            .all()
        )
        return profile, hours, services, policies

    def upsert_profile(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        payload: VenueProfilePayload,
        commit: bool = True,
    ) -> VenueProfile:
        apply_tenant_context(self._db, context)
        profile = self._db.execute(
            select(VenueProfile).where(
                VenueProfile.organization_id == organization_id,
                VenueProfile.branch_id == branch_id,
            )
        ).scalar_one_or_none()

        if profile is None:
            profile = VenueProfile(
                organization_id=organization_id,
                branch_id=branch_id,
                restaurant_category=payload.restaurant_category.strip(),
                cuisine_categories=[c.strip() for c in payload.cuisine_categories if c.strip()],
                description=payload.description,
                public_contact_email=payload.public_contact_email,
                public_contact_phone=payload.public_contact_phone,
                website_url=payload.website_url,
                branding_preferences=payload.branding_preferences,
                locale=payload.locale.strip(),
                date_format=payload.date_format.strip(),
                time_format=payload.time_format,
                unit_system=payload.unit_system,
                default_settings=payload.default_settings,
            )
            self._db.add(profile)
        else:
            profile.restaurant_category = payload.restaurant_category.strip()
            profile.cuisine_categories = [
                c.strip() for c in payload.cuisine_categories if c.strip()
            ]
            profile.description = payload.description
            profile.public_contact_email = payload.public_contact_email
            profile.public_contact_phone = payload.public_contact_phone
            profile.website_url = payload.website_url
            profile.branding_preferences = payload.branding_preferences
            profile.locale = payload.locale.strip()
            profile.date_format = payload.date_format.strip()
            profile.time_format = payload.time_format
            profile.unit_system = payload.unit_system
            profile.default_settings = payload.default_settings

        self._db.flush()
        self._audit.record(
            context=context,
            action="venue.profile_updated",
            entity_type="venue_profile",
            entity_id=profile.id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"restaurant_category": profile.restaurant_category},
        )
        if commit:
            self._db.commit()
        return profile

    def replace_operating_hours(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        intervals: list[OperatingHoursInterval],
        commit: bool = True,
    ) -> list[VenueOperatingHours]:
        validate_operating_hours_no_overlap(intervals)
        apply_tenant_context(self._db, context)

        self._db.execute(
            delete(VenueOperatingHours).where(
                VenueOperatingHours.organization_id == organization_id,
                VenueOperatingHours.branch_id == branch_id,
            )
        )
        day_counters: dict[int, int] = {}
        rows: list[VenueOperatingHours] = []
        for item in intervals:
            order = day_counters.get(item.day_of_week, 0)
            day_counters[item.day_of_week] = order + 1
            row = VenueOperatingHours(
                organization_id=organization_id,
                branch_id=branch_id,
                day_of_week=item.day_of_week,
                is_closed=item.is_closed,
                open_time=item.open_time,
                close_time=item.close_time,
                spans_overnight=item.spans_overnight,
                interval_order=order,
            )
            self._db.add(row)
            rows.append(row)

        self._db.flush()
        self._audit.record(
            context=context,
            action="venue.operating_hours_updated",
            entity_type="branch",
            entity_id=branch_id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"interval_count": len(rows)},
        )
        if commit:
            self._db.commit()
        return rows

    def upsert_service_modes(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        payload: ServiceModesPayload,
        commit: bool = True,
    ) -> list[VenueServiceMode]:
        apply_tenant_context(self._db, context)
        existing = {
            row.service_mode: row
            for row in self._db.execute(
                select(VenueServiceMode).where(
                    VenueServiceMode.organization_id == organization_id,
                    VenueServiceMode.branch_id == branch_id,
                )
            )
            .scalars()
            .all()
        }
        changed: list[str] = []
        result: list[VenueServiceMode] = []
        for item in payload.modes:
            availability = item.availability_status
            # Never mark a mode enabled while leaving it labeled unconfigured.
            if item.enabled and availability == "unconfigured":
                availability = "configured"
            row = existing.get(item.service_mode)
            if row is None:
                row = VenueServiceMode(
                    organization_id=organization_id,
                    branch_id=branch_id,
                    service_mode=item.service_mode,
                    enabled=item.enabled,
                    availability_status=availability,
                    config=item.config,
                )
                self._db.add(row)
                changed.append(item.service_mode)
            else:
                row.enabled = item.enabled
                row.availability_status = availability
                row.config = item.config
                changed.append(item.service_mode)
            result.append(row)

        self._db.flush()
        self._audit.record(
            context=context,
            action="venue.service_modes_updated",
            entity_type="branch",
            entity_id=branch_id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"modes": sorted(set(changed))},
        )
        if commit:
            self._db.commit()
        return result

    def upsert_policies(
        self,
        *,
        context: TenantContext,
        organization_id: uuid.UUID,
        branch_id: uuid.UUID,
        payload: PoliciesPayload,
        commit: bool = True,
    ) -> list[VenuePolicy]:
        apply_tenant_context(self._db, context)
        created: list[VenuePolicy] = []
        for item in payload.policies:
            current_active = self._db.execute(
                select(VenuePolicy).where(
                    VenuePolicy.organization_id == organization_id,
                    VenuePolicy.branch_id == branch_id,
                    VenuePolicy.policy_type == item.policy_type,
                    VenuePolicy.is_active.is_(True),
                )
            ).scalar_one_or_none()

            max_version = self._db.execute(
                select(func.coalesce(func.max(VenuePolicy.version), 0)).where(
                    VenuePolicy.organization_id == organization_id,
                    VenuePolicy.branch_id == branch_id,
                    VenuePolicy.policy_type == item.policy_type,
                )
            ).scalar_one()

            if current_active is not None:
                current_active.is_active = False

            new_policy = VenuePolicy(
                organization_id=organization_id,
                branch_id=branch_id,
                policy_type=item.policy_type,
                version=int(max_version) + 1,
                is_active=True,
                settings=item.settings,
                updated_by_user_id=context.user_id,
            )
            self._db.add(new_policy)
            created.append(new_policy)

        self._db.flush()
        self._audit.record(
            context=context,
            action="venue.policies_updated",
            entity_type="branch",
            entity_id=branch_id,
            organization_id=organization_id,
            branch_id=branch_id,
            metadata={"policy_types": [p.policy_type for p in created]},
        )
        if commit:
            self._db.commit()
        return created


class OnboardingService:
    """Server-authoritative WHITE first-run onboarding workflow."""

    def __init__(self, session: Session) -> None:
        self._db = session
        self._audit = AuditService(session)
        self._venue = VenueConfigService(session)

    def _bind_user_auth(
        self, *, user_id: uuid.UUID, request_id: str | None = None
    ) -> TenantContext:
        ctx = TenantContext.for_auth(user_id=user_id, request_id=request_id)
        apply_tenant_context(self._db, ctx)
        return ctx

    def _lock_user_onboarding(self, *, user_id: uuid.UUID) -> None:
        # Serialize concurrent onboarding session creation/reads per user
        # so parallel /onboarding/status and /onboarding/organization calls
        # cannot insert duplicate 'not_started' rows.
        self._db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"mysa:onboarding:{user_id}"},
        )

    def get_or_start_session(
        self,
        *,
        user_id: uuid.UUID,
        idempotency_key: str | None = None,
        request_id: str | None = None,
        create_if_missing: bool = True,
    ) -> OnboardingSession | None:
        ctx = self._bind_user_auth(user_id=user_id, request_id=request_id)
        self._lock_user_onboarding(user_id=user_id)
        existing = self._db.execute(
            select(OnboardingSession)
            .where(OnboardingSession.user_id == user_id)
            .order_by(OnboardingSession.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        if not create_if_missing:
            return None

        session_row = OnboardingSession(
            user_id=user_id,
            vertical="WHITE",
            current_step="not_started",
            idempotency_key=idempotency_key,
        )
        self._db.add(session_row)
        self._db.flush()
        self._audit.record(
            context=ctx,
            action="onboarding.started",
            entity_type="onboarding_session",
            entity_id=session_row.id,
            organization_id=None,
            metadata={"vertical": "WHITE"},
        )
        self._db.commit()
        return session_row

    def create_organization(
        self,
        *,
        user_id: uuid.UUID,
        payload: OnboardingOrganizationRequest,
        request_id: str | None = None,
    ) -> tuple[OnboardingSession, Organization]:
        auth_ctx = self._bind_user_auth(user_id=user_id, request_id=request_id)
        ob = self._get_or_create_active_onboarding(
            user_id=user_id, idempotency_key=payload.idempotency_key
        )

        # Idempotent retry: return existing organization if already provisioned.
        if ob.organization_id is not None:
            org_ctx = TenantContext.for_organization(
                ob.organization_id, actor_type="user", user_id=user_id, request_id=request_id
            )
            apply_tenant_context(self._db, org_ctx)
            org = self._db.get(Organization, ob.organization_id)
            if org is not None:
                return ob, org

        try:
            org_id: uuid.UUID = self._db.execute(
                text(
                    """
                    SELECT public.mysa_provision_org_with_owner(
                        :legal_name, :display_name, :slug, :country_code,
                        :timezone, :contact_email, :contact_phone,
                        :default_language, :default_currency
                    )
                    """
                ),
                {
                    "legal_name": payload.legal_name,
                    "display_name": payload.display_name,
                    "slug": payload.slug,
                    "country_code": payload.country_code,
                    "timezone": payload.timezone,
                    "contact_email": payload.contact_email,
                    "contact_phone": payload.contact_phone,
                    "default_language": payload.default_language,
                    "default_currency": payload.default_currency,
                },
            ).scalar_one()

            # Switch to the new org scope to record audit & advance onboarding atomically.
            ob.organization_id = org_id
            ob.current_step = "organization_created"
            self._db.flush()

            org_ctx = TenantContext.for_organization(
                org_id, actor_type="user", user_id=user_id, request_id=request_id
            )
            apply_tenant_context(self._db, org_ctx)
            org = self._db.get(Organization, org_id)
            assert org is not None
            self._audit.record(
                context=org_ctx,
                action="organization.created",
                entity_type="organization",
                entity_id=org.id,
                organization_id=org.id,
                metadata={"slug": org.slug, "source": "onboarding", "owner_role": "org_owner"},
            )
            self._db.commit()
            return ob, org
        except IntegrityError as exc:
            self._db.rollback()
            apply_tenant_context(self._db, auth_ctx)
            raise ConflictError("An organization with this slug already exists.") from exc

    def configure_brand(
        self,
        *,
        user_id: uuid.UUID,
        payload: OnboardingBrandRequest,
        request_id: str | None = None,
    ) -> tuple[OnboardingSession, Brand]:
        ob = self._require_step_at_least(
            user_id=user_id,
            min_step="organization_created",
            request_id=request_id,
        )
        assert ob.organization_id is not None
        org_ctx = TenantContext.for_organization(
            ob.organization_id, actor_type="user", user_id=user_id, request_id=request_id
        )
        apply_tenant_context(self._db, org_ctx)

        branding_settings = {
            k: v
            for k, v in {
                "primary_color": payload.primary_color,
                "accent_color": payload.accent_color,
            }.items()
            if v is not None
        }

        try:
            if ob.brand_id is None:
                brand = Brand(
                    organization_id=ob.organization_id,
                    name=payload.name,
                    public_display_name=payload.public_display_name or payload.name,
                    slug=payload.slug,
                    description=payload.description,
                    website_url=payload.website_url,
                    social_links=payload.social_links,
                    branding_settings=branding_settings,
                )
                self._db.add(brand)
                self._db.flush()
                ob.brand_id = brand.id
                action = "brand.created"
            else:
                brand = self._db.get(Brand, ob.brand_id)
                assert brand is not None
                brand.name = payload.name
                brand.public_display_name = payload.public_display_name or payload.name
                brand.slug = payload.slug
                brand.description = payload.description
                brand.website_url = payload.website_url
                brand.social_links = payload.social_links
                brand.branding_settings = {**brand.branding_settings, **branding_settings}
                action = "brand.updated"

            if _STEP_ORDER[ob.current_step] < _STEP_ORDER["brand_configured"]:
                ob.current_step = "brand_configured"

            self._db.flush()
            self._audit.record(
                context=org_ctx,
                action=action,
                entity_type="brand",
                entity_id=brand.id,
                organization_id=ob.organization_id,
                metadata={"slug": brand.slug, "source": "onboarding"},
            )
            self._db.commit()
            return ob, brand
        except IntegrityError as exc:
            self._db.rollback()
            raise ConflictError(
                "A brand with this slug already exists in the organization."
            ) from exc

    def attach_brand_logo(
        self,
        *,
        user_id: uuid.UUID,
        storage: StorageProvider,
        filename: str,
        content_type: str,
        data: bytes,
        request_id: str | None = None,
    ) -> StorageAsset:
        ob = self._require_step_at_least(
            user_id=user_id,
            min_step="brand_configured",
            request_id=request_id,
        )
        assert ob.organization_id is not None and ob.brand_id is not None

        stored = storage.put_image(
            organization_id=ob.organization_id,
            purpose="brand-logo",
            filename=filename,
            content_type=content_type,
            data=data,
        )

        org_ctx = TenantContext.for_organization(
            ob.organization_id, actor_type="user", user_id=user_id, request_id=request_id
        )
        apply_tenant_context(self._db, org_ctx)
        asset = StorageAsset(
            organization_id=ob.organization_id,
            brand_id=ob.brand_id,
            purpose="brand_logo",
            storage_backend=stored.backend,
            object_key=stored.object_key,
            original_filename=stored.original_filename,
            content_type=stored.content_type,
            byte_size=stored.byte_size,
            sha256_checksum=stored.sha256_checksum,
            visibility="private",
            created_by_user_id=user_id,
        )
        self._db.add(asset)
        self._db.flush()

        brand = self._db.get(Brand, ob.brand_id)
        if brand is not None:
            brand.logo_asset_id = asset.id

        self._audit.record(
            context=org_ctx,
            action="brand.logo_uploaded",
            entity_type="storage_asset",
            entity_id=asset.id,
            organization_id=ob.organization_id,
            metadata={
                "brand_id": str(ob.brand_id),
                "content_type": asset.content_type,
                "byte_size": asset.byte_size,
            },
        )
        self._db.commit()
        return asset

    def create_or_update_branch(
        self,
        *,
        user_id: uuid.UUID,
        payload: OnboardingBranchRequest,
        request_id: str | None = None,
    ) -> tuple[OnboardingSession, Branch]:
        ob = self._require_step_at_least(
            user_id=user_id,
            min_step="brand_configured",
            request_id=request_id,
        )
        assert ob.organization_id is not None and ob.brand_id is not None
        org_ctx = TenantContext.for_organization(
            ob.organization_id, actor_type="user", user_id=user_id, request_id=request_id
        )
        apply_tenant_context(self._db, org_ctx)

        try:
            if ob.branch_id is None:
                branch = Branch(
                    organization_id=ob.organization_id,
                    brand_id=ob.brand_id,
                    name=payload.name,
                    branch_code=payload.branch_code,
                    address_line_1=payload.address_line_1,
                    address_line_2=payload.address_line_2,
                    locality=payload.locality,
                    city=payload.city,
                    state_region=payload.state_region,
                    postal_code=payload.postal_code,
                    country_code=payload.country_code,
                    latitude=payload.latitude,
                    longitude=payload.longitude,
                    timezone=payload.timezone,
                    currency_code=payload.currency_code,
                    tax_registration_number=payload.tax_registration_number,
                    business_registration_number=payload.business_registration_number,
                    contact_email=payload.contact_email,
                    contact_phone=payload.contact_phone,
                    status="onboarding",
                )
                self._db.add(branch)
                self._db.flush()
                ob.branch_id = branch.id
                action = "branch.created"
            else:
                branch = self._db.get(Branch, ob.branch_id)
                assert branch is not None
                for field in (
                    "name",
                    "branch_code",
                    "address_line_1",
                    "address_line_2",
                    "locality",
                    "city",
                    "state_region",
                    "postal_code",
                    "country_code",
                    "latitude",
                    "longitude",
                    "timezone",
                    "currency_code",
                    "tax_registration_number",
                    "business_registration_number",
                    "contact_email",
                    "contact_phone",
                ):
                    setattr(branch, field, getattr(payload, field))
                action = "branch.updated"

            if _STEP_ORDER[ob.current_step] < _STEP_ORDER["branch_created"]:
                ob.current_step = "branch_created"

            self._db.flush()
            self._audit.record(
                context=org_ctx,
                action=action,
                entity_type="branch",
                entity_id=branch.id,
                organization_id=ob.organization_id,
                branch_id=branch.id,
                metadata={"branch_code": branch.branch_code, "source": "onboarding"},
            )
            self._db.commit()
            return ob, branch
        except IntegrityError as exc:
            self._db.rollback()
            raise ConflictError(
                "A branch with this branch_code already exists in the organization."
            ) from exc

    def configure_venue(
        self,
        *,
        user_id: uuid.UUID,
        payload: OnboardingVenuePayload,
        request_id: str | None = None,
    ) -> OnboardingSession:
        ob = self._require_step_at_least(
            user_id=user_id,
            min_step="branch_created",
            request_id=request_id,
        )
        assert ob.organization_id is not None and ob.branch_id is not None
        org_ctx = TenantContext.for_organization(
            ob.organization_id, actor_type="user", user_id=user_id, request_id=request_id
        )
        apply_tenant_context(self._db, org_ctx)

        self._venue.upsert_profile(
            context=org_ctx,
            organization_id=ob.organization_id,
            branch_id=ob.branch_id,
            payload=payload.profile,
            commit=False,
        )
        self._venue.replace_operating_hours(
            context=org_ctx,
            organization_id=ob.organization_id,
            branch_id=ob.branch_id,
            intervals=payload.operating_hours.intervals,
            commit=False,
        )
        self._venue.upsert_service_modes(
            context=org_ctx,
            organization_id=ob.organization_id,
            branch_id=ob.branch_id,
            payload=payload.service_modes,
            commit=False,
        )
        self._venue.upsert_policies(
            context=org_ctx,
            organization_id=ob.organization_id,
            branch_id=ob.branch_id,
            payload=payload.policies,
            commit=False,
        )

        if _STEP_ORDER[ob.current_step] < _STEP_ORDER["venue_configured"]:
            ob.current_step = "venue_configured"

        self._db.commit()
        return ob

    def complete_onboarding(
        self,
        *,
        user_id: uuid.UUID,
        request_id: str | None = None,
    ) -> OnboardingSession:
        ob = self._require_step_at_least(
            user_id=user_id,
            min_step="venue_configured",
            request_id=request_id,
        )
        if ob.current_step == "completed":
            return ob

        assert ob.organization_id is not None and ob.branch_id is not None
        org_ctx = TenantContext.for_organization(
            ob.organization_id, actor_type="user", user_id=user_id, request_id=request_id
        )
        apply_tenant_context(self._db, org_ctx)

        now = datetime.now(UTC)
        branch = self._db.get(Branch, ob.branch_id)
        if branch is not None and branch.status == "onboarding":
            branch.status = "active"

        ob.current_step = "completed"
        ob.completed_at = now
        self._db.flush()

        self._audit.record(
            context=org_ctx,
            action="onboarding.completed",
            entity_type="onboarding_session",
            entity_id=ob.id,
            organization_id=ob.organization_id,
            branch_id=ob.branch_id,
            metadata={"branch_activated": branch is not None and branch.status == "active"},
        )
        self._db.commit()
        return ob

    def _get_or_create_active_onboarding(
        self, *, user_id: uuid.UUID, idempotency_key: str | None
    ) -> OnboardingSession:
        self._lock_user_onboarding(user_id=user_id)
        existing = self._db.execute(
            select(OnboardingSession)
            .where(OnboardingSession.user_id == user_id)
            .order_by(OnboardingSession.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        row = OnboardingSession(
            user_id=user_id,
            vertical="WHITE",
            current_step="not_started",
            idempotency_key=idempotency_key,
        )
        self._db.add(row)
        self._db.flush()
        return row

    def _require_step_at_least(
        self, *, user_id: uuid.UUID, min_step: str, request_id: str | None
    ) -> OnboardingSession:
        self._bind_user_auth(user_id=user_id, request_id=request_id)
        ob = self._db.execute(
            select(OnboardingSession)
            .where(OnboardingSession.user_id == user_id)
            .order_by(OnboardingSession.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()
        if ob is None:
            raise InvalidTransitionError("Onboarding has not been started yet.")
        if _STEP_ORDER[ob.current_step] < _STEP_ORDER[min_step]:
            raise InvalidTransitionError(
                f"Cannot perform this step while onboarding is at '{ob.current_step}'. "
                f"Required minimum step: '{min_step}'."
            )
        return ob

    def build_status_snapshot(
        self,
        *,
        user_id: uuid.UUID,
        ob: OnboardingSession,
        storage_configured: bool,
        request_id: str | None = None,
    ) -> dict[str, object]:
        org_dict = None
        brand_dict = None
        branch_dict = None
        venue_tuple = None

        if ob.organization_id is not None:
            org_ctx = TenantContext.for_organization(
                ob.organization_id, actor_type="user", user_id=user_id, request_id=request_id
            )
            apply_tenant_context(self._db, org_ctx)
            org = self._db.get(Organization, ob.organization_id)
            if org is not None:
                org_dict = {
                    "id": str(org.id),
                    "legal_name": org.legal_name,
                    "display_name": org.display_name,
                    "slug": org.slug,
                    "country_code": org.country_code,
                    "timezone": org.timezone,
                    "default_language": org.default_language,
                    "default_currency": org.default_currency,
                    "contact_email": org.contact_email,
                    "contact_phone": org.contact_phone,
                    "status": org.status,
                }
            if ob.brand_id is not None:
                brand = self._db.get(Brand, ob.brand_id)
                if brand is not None:
                    brand_dict = {
                        "id": str(brand.id),
                        "name": brand.name,
                        "public_display_name": brand.public_display_name,
                        "slug": brand.slug,
                        "description": brand.description,
                        "website_url": brand.website_url,
                        "social_links": brand.social_links,
                        "branding_settings": brand.branding_settings,
                        "logo_asset_id": str(brand.logo_asset_id) if brand.logo_asset_id else None,
                    }
            if ob.branch_id is not None:
                branch = self._db.get(Branch, ob.branch_id)
                if branch is not None:
                    branch_dict = {
                        "id": str(branch.id),
                        "name": branch.name,
                        "branch_code": branch.branch_code,
                        "address_line_1": branch.address_line_1,
                        "address_line_2": branch.address_line_2,
                        "locality": branch.locality,
                        "city": branch.city,
                        "state_region": branch.state_region,
                        "postal_code": branch.postal_code,
                        "country_code": branch.country_code,
                        "latitude": branch.latitude,
                        "longitude": branch.longitude,
                        "timezone": branch.timezone,
                        "currency_code": branch.currency_code,
                        "tax_registration_number": branch.tax_registration_number,
                        "business_registration_number": branch.business_registration_number,
                        "contact_email": branch.contact_email,
                        "contact_phone": branch.contact_phone,
                        "status": branch.status,
                    }
                    venue_tuple = self._venue.get_venue_config(
                        context=org_ctx,
                        organization_id=ob.organization_id,
                        branch_id=ob.branch_id,
                    )

        return {
            "session_id": ob.id,
            "vertical": ob.vertical,
            "current_step": ob.current_step,
            "organization_id": ob.organization_id,
            "brand_id": ob.brand_id,
            "branch_id": ob.branch_id,
            "storage_configured": storage_configured,
            "completed_at": ob.completed_at,
            "organization": org_dict,
            "brand": brand_dict,
            "branch": branch_dict,
            "venue_tuple": venue_tuple,
        }

    def get_asset_for_org(
        self, *, context: TenantContext, organization_id: uuid.UUID, asset_id: uuid.UUID
    ) -> StorageAsset:
        apply_tenant_context(self._db, context)
        asset = self._db.execute(
            select(StorageAsset).where(
                StorageAsset.organization_id == organization_id,
                StorageAsset.id == asset_id,
            )
        ).scalar_one_or_none()
        if asset is None:
            raise NotFoundError("Storage asset not found.")
        return asset
