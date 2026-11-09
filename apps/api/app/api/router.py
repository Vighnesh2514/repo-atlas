"""Version 1 aggregate router."""

from fastapi import APIRouter

from app.api.v1 import browse, health, repos

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(repos.router)
api_router.include_router(browse.router)
