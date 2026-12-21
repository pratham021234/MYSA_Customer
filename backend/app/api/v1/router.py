"""API v1 router aggregation."""

from fastapi import APIRouter

from app.api.v1.endpoints import organizations, system

api_v1_router = APIRouter()
api_v1_router.include_router(system.router, tags=["system"])
api_v1_router.include_router(organizations.router)
