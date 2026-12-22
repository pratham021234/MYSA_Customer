"""Architectural domain boundaries for the MYSA Hospitality Operating System.

These boundaries define future modular monolith packages without creating empty
placeholder modules prematurely. Shared platform domains support WHITE first and
remain decoupled from future verticals (BLACK — Nightlife & Lounges, GREY — Events
& Experiences).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

ScopeLevel = Literal["platform", "organization", "branch", "venue"]
VerticalTag = Literal["shared", "WHITE"]


@dataclass(frozen=True)
class DomainBoundary:
    key: str
    name: str
    scope: ScopeLevel
    vertical: VerticalTag
    responsibility: str
    implemented: bool = False


DOMAIN_BOUNDARIES: tuple[DomainBoundary, ...] = (
    DomainBoundary(
        "identity",
        "Identity & Access Management",
        "platform",
        "shared",
        "Users, credentials, sessions, roles, and permissions.",
        implemented=True,
    ),
    DomainBoundary(
        "organizations",
        "Organizations & Tenancy",
        "organization",
        "shared",
        "Tenant lifecycle, isolation boundaries, and subscription context.",
        implemented=True,
    ),
    DomainBoundary(
        "brands_branches",
        "Brands & Branches",
        "branch",
        "shared",
        "Brand definitions and operational branch locations under an organization.",
        implemented=True,
    ),
    DomainBoundary(
        "venues",
        "Venues & Operational Areas",
        "venue",
        "shared",
        "Dining rooms, sections, stations, and future lounge/event spaces.",
        implemented=True,
    ),
    DomainBoundary(
        "customers",
        "Customers & Guest Sessions",
        "branch",
        "shared",
        "Guest profiles, preferences, and active visit sessions.",
    ),
    DomainBoundary(
        "menus",
        "Menu Management",
        "branch",
        "WHITE",
        "Catalogs, categories, items, modifiers, pricing, and availability.",
        implemented=True,
    ),
    DomainBoundary(
        "orders",
        "Orders",
        "branch",
        "WHITE",
        "Order lifecycle, line items, routing, modifications, and cancellations.",
        implemented=True,
    ),
    DomainBoundary(
        "tables",
        "Tables & Sessions",
        "venue",
        "WHITE",
        "Table inventory, floor layout references, seating, and active table sessions.",
        implemented=True,
    ),
    DomainBoundary(
        "staff",
        "Staff Operations",
        "branch",
        "shared",
        "Staff assignments, shifts, floor ownership, and service workflows.",
    ),
    DomainBoundary(
        "kitchen",
        "Kitchen Operations",
        "branch",
        "WHITE",
        "Kitchen stations, ticket routing, prep states, and expedition workflows.",
        implemented=True,
    ),
    DomainBoundary(
        "billing",
        "Billing & Payments",
        "branch",
        "shared",
        "Checks, taxes, service charges, tenders, refunds, and reconciliation.",
        implemented=True,
    ),
    DomainBoundary(
        "inventory",
        "Inventory",
        "branch",
        "shared",
        "Stock items, recipes, deductions, suppliers, and wastage tracking.",
    ),
    DomainBoundary(
        "analytics",
        "Analytics",
        "organization",
        "shared",
        "Operational reporting, revenue summaries, and branch performance.",
    ),
    DomainBoundary(
        "notifications",
        "Notifications",
        "platform",
        "shared",
        "In-app, email, SMS, and real-time operational alerts.",
    ),
    DomainBoundary(
        "platform_admin",
        "Platform Administration",
        "platform",
        "shared",
        "Internal MYSA tenant provisioning, support, and system governance.",
    ),
)
