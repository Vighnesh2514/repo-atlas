"""Service layer: repository registration, reads and scan orchestration."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator

from fastapi import Request

from app.core.config import Settings
from app.db.connection import connect


def get_db(request: Request) -> Iterator[sqlite3.Connection]:
    """FastAPI dependency: one short-lived connection per request."""
    settings: Settings = request.app.state.settings
    connection = connect(settings.database_path)
    try:
        yield connection
    finally:
        connection.close()
