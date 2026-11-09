"""FastAPI application factory.

Run locally::

    uvicorn app.main:app --reload --port 8000 --app-dir apps/api

The app is intentionally bound to the loopback interface by the start command;
nothing in this module listens on a public interface.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing

from fastapi import FastAPI

from app.api.error_handlers import register_exception_handlers
from app.api.router import api_router
from app.core.config import API_V1_PREFIX, Settings, get_settings
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.db.connection import apply_migrations, connect
from app.indexer.service import reconcile_interrupted_scans

logger = logging.getLogger("repo_atlas.app")


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build an application instance.

    Accepting settings explicitly keeps tests hermetic: they pass a temporary
    data directory instead of writing to the repository's ``data/`` folder.
    """
    resolved = settings or get_settings()
    configure_logging(resolved)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        resolved.data_dir.mkdir(parents=True, exist_ok=True)
        with closing(connect(resolved.database_path)) as connection:
            applied = apply_migrations(connection, resolved.migrations_dir)
            recovered = reconcile_interrupted_scans(connection)
        logger.info(
            "startup_complete",
            extra={
                "event": "startup_complete",
                "environment": resolved.environment,
                "migrations_applied": applied,
                "interrupted_runs_failed": recovered,
            },
        )
        yield
        logger.info("shutdown_complete", extra={"event": "shutdown_complete"})

    app = FastAPI(
        title="RepoAtlas API",
        description="Local-first codebase intelligence API.",
        version=resolved.app_version,
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.settings = resolved

    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)
    app.include_router(api_router, prefix=API_V1_PREFIX)

    return app


app = create_app()
