"""FastAPI application factory.

Run locally::

    uvicorn app.main:app --host 127.0.0.1 --reload --port 8000 --app-dir apps/api

The application object does not open sockets or control its bind address.
Supported launch commands must pass ``--host 127.0.0.1``; direct Uvicorn users
can override that at the process level, so do not expose this unauthenticated
single-user API to a LAN or public network.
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
from app.core.middleware import (
    OriginValidationMiddleware,
    RequestBodyLimitMiddleware,
    RequestContextMiddleware,
    StrictTrustedHostMiddleware,
)
from app.db.connection import apply_migrations, connect
from app.indexer.service import reconcile_interrupted_scans
from app.indexer.staging import sweep_staging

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
        staging_removed = sweep_staging(resolved)
        logger.info(
            "startup_complete",
            extra={
                "event": "startup_complete",
                "environment": resolved.environment,
                "migrations_applied": applied,
                "interrupted_runs_failed": recovered,
                "staging_files_removed": staging_removed,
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

    allowed_hosts = ["127.0.0.1", "localhost", "[::1]"]
    if resolved.environment.lower() == "test":
        allowed_hosts.append("testserver")

    # Middleware is registered inner-to-outer: request context applies headers
    # and metadata logging even to security rejections.
    app.add_middleware(RequestBodyLimitMiddleware)
    app.add_middleware(StrictTrustedHostMiddleware, allowed_hosts=allowed_hosts)
    app.add_middleware(OriginValidationMiddleware)
    app.add_middleware(RequestContextMiddleware)
    register_exception_handlers(app)
    app.include_router(api_router, prefix=API_V1_PREFIX)

    return app


app = create_app()
