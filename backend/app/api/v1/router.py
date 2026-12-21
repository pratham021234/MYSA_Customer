"""API v1 router aggregation."""

from fastapi import APIRouter

from app.api.v1.endpoints import auth, menus, onboarding, organizations, system, venue

api_v1_router = APIRouter()
api_v1_router.include_router(system.router, tags=["system"])
api_v1_router.include_router(auth.router)
api_v1_router.include_router(menus.router)
api_v1_router.include_router(onboarding.router)
api_v1_router.include_router(organizations.router)
api_v1_router.include_router(venue.router)
