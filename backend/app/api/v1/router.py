"""API v1 router aggregation."""

from fastapi import APIRouter

from app.api.v1.endpoints import (
    auth,
    billing,
    kitchen,
    menus,
    onboarding,
    orders,
    organizations,
    qr,
    system,
    venue,
)

api_v1_router = APIRouter()
api_v1_router.include_router(system.router, tags=["system"])
api_v1_router.include_router(auth.router)
api_v1_router.include_router(menus.router)
api_v1_router.include_router(onboarding.router)
api_v1_router.include_router(organizations.router)
api_v1_router.include_router(venue.router)
api_v1_router.include_router(qr.admin_router)
api_v1_router.include_router(qr.public_router)
api_v1_router.include_router(kitchen.public_stream_router)
api_v1_router.include_router(orders.public_router)
api_v1_router.include_router(orders.staff_router)
api_v1_router.include_router(kitchen.router)
api_v1_router.include_router(billing.staff_router)
api_v1_router.include_router(billing.public_router)
api_v1_router.include_router(billing.webhook_router)
