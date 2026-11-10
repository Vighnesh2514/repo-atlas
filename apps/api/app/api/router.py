"""Version 1 aggregate router."""

from fastapi import APIRouter

from app.api.v1 import browse, graph, health, intelligence, repos, search

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(repos.router)
api_router.include_router(intelligence.router)
api_router.include_router(graph.router)
api_router.include_router(search.router)
api_router.include_router(browse.router)
