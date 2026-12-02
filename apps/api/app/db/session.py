"""Database connections for request handlers.

Reads must observe one published snapshot: publication commits a whole
repository generation atomically, so a handler issuing several SELECTs without a
transaction can otherwise see part of the old generation and part of the new one.

Which dependency a route should use:

* ``get_db`` — writes, and long-running provider calls. Write requests must not
  start a read transaction, because upgrading a read snapshot to a write can
  fail under WAL if another connection committed in between.
* ``get_snapshot_db`` — local-only read-only handlers, whatever their HTTP
  method, including POST endpoints that only assemble a response.
* ``get_db`` on GET/HEAD also opens a snapshot, because those are read-only by
  convention and cheap.

Never hold a snapshot across a provider call or other long work: end the
transaction first. Do not add streaming or background work to a snapshot route;
the transaction is committed when the handler returns.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator

from fastapi import Request

from app.core.config import Settings
from app.db.connection import connect

_READ_METHODS = frozenset({"GET", "HEAD"})


def get_db(request: Request) -> Iterator[sqlite3.Connection]:
    """One connection per request; snapshots GET/HEAD only.

    Write requests keep autocommit behaviour: handlers commit their own work.
    """
    yield from _request_connection(
        request, snapshot=request.method in _READ_METHODS
    )


def get_snapshot_db(request: Request) -> Iterator[sqlite3.Connection]:
    """One connection per request, always inside a read transaction.

    Use for read-only handlers regardless of method. The handler must not write.
    """
    yield from _request_connection(request, snapshot=True)


def _request_connection(request: Request, *, snapshot: bool) -> Iterator[sqlite3.Connection]:
    settings: Settings = request.app.state.settings
    connection = connect(settings.database_path)
    if snapshot:
        connection.execute("BEGIN")
    try:
        yield connection
    except BaseException:
        if connection.in_transaction:
            connection.rollback()
        raise
    else:
        if snapshot:
            connection.commit()
    finally:
        connection.close()
