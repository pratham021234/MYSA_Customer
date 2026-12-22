"""ORM model registry imported by Alembic for migration metadata discovery."""

from app.db.base import Base
from app.models.audit import AuditEvent
from app.models.identity import (
    AuthSession,
    AuthToken,
    MembershipBranchAccess,
    MembershipRole,
    MfaRecoveryCode,
    OrganizationMembership,
    Permission,
    Role,
    RolePermission,
    User,
)
from app.models.kitchen import (
    KitchenStation,
    KitchenStationAssignment,
    KitchenTicket,
    KitchenTicketEvent,
    KitchenTicketItem,
)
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
from app.models.order import Order, OrderCancellation, OrderEvent, OrderItem, OrderSequence
from app.models.organization import Branch, Brand, Organization
from app.models.qr import DiningTable, GuestSession, QrIdentity
from app.models.venue import (
    OnboardingSession,
    StorageAsset,
    VenueOperatingHours,
    VenuePolicy,
    VenueProfile,
    VenueServiceMode,
)

__all__ = [
    "AuditEvent",
    "AuthSession",
    "AuthToken",
    "Base",
    "Branch",
    "Brand",
    "MembershipBranchAccess",
    "MembershipRole",
    "Order",
    "OrderCancellation",
    "OrderEvent",
    "OrderItem",
    "OrderSequence",
    "DiningTable",
    "GuestSession",
    "QrIdentity",
    "KitchenStation",
    "KitchenStationAssignment",
    "KitchenTicket",
    "KitchenTicketEvent",
    "KitchenTicketItem",
    "Menu",
    "MenuBranchAssignment",
    "MenuCategory",
    "MenuItem",
    "MenuItemBranchOverride",
    "MenuItemModifierGroup",
    "MenuItemVariant",
    "MenuVersion",
    "MfaRecoveryCode",
    "ModifierGroup",
    "ModifierOption",
    "OnboardingSession",
    "Organization",
    "OrganizationMembership",
    "Permission",
    "Role",
    "RolePermission",
    "StorageAsset",
    "User",
    "VenueOperatingHours",
    "VenuePolicy",
    "VenueProfile",
    "VenueServiceMode",
]
