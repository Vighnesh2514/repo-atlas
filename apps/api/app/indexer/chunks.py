"""Bounded source chunking for SQLite FTS5 search.

One chunk covers a small line window (with overlap) rather than a whole file, so
matches keep accurate line ranges and snippets stay small. Secret-shaped files
are never chunked. The existing ``code_chunks`` + ``code_chunks_fts`` schema and
triggers (migration 0001) are reused; no schema change is required.
"""

from __future__ import annotations

import hashlib
import sqlite3

from app.core.security import contains_secret_patterns

CHUNK_LINES = 12
OVERLAP_LINES = 3
MAX_CHUNKS_PER_FILE = 600
MAX_CHUNK_CHARS = 4_000


def decode_source(source: bytes) -> str:
    try:
        return source.decode("utf-8")
    except UnicodeDecodeError:
        return source.decode("latin-1")


def hash_source(source: bytes) -> str:
    """SHA-256 of the raw indexed bytes.

    This is a full-file fingerprint, unlike ``code_chunks.chunk_hash`` which
    covers only a window's text.
    """
    return hashlib.sha256(source).hexdigest()


def split_chunks(text: str) -> list[tuple[int, int, str]]:
    """Return ``(start_line, end_line, text)`` windows, 1-based inclusive."""
    if not text:
        return []

    lines = text.splitlines()
    if not lines:
        return []

    step = max(1, CHUNK_LINES - OVERLAP_LINES)
    chunks: list[tuple[int, int, str]] = []
    index = 0
    while index < len(lines) and len(chunks) < MAX_CHUNKS_PER_FILE:
        end = min(len(lines), index + CHUNK_LINES)
        chunk_text = "\n".join(lines[index:end])
        if len(chunk_text) > MAX_CHUNK_CHARS:
            chunk_text = chunk_text[:MAX_CHUNK_CHARS]
        chunks.append((index + 1, end, chunk_text))
        if end >= len(lines):
            break
        index += step

    return chunks


def index_code_chunks(
    connection: sqlite3.Connection,
    *,
    repo_id: int,
    file_id: int,
    source: bytes,
) -> int:
    """Replace the file's search chunks. Returns the number inserted.

    The caller owns the transaction/savepoint. Files whose full content matches a
    credential pattern are not indexed at all.
    """
    text = decode_source(source)
    if not text or contains_secret_patterns(text):
        connection.execute("DELETE FROM code_chunks WHERE file_id = ?", (file_id,))
        return 0

    chunks = split_chunks(text)
    connection.execute("DELETE FROM code_chunks WHERE file_id = ?", (file_id,))
    if not chunks:
        return 0

    rows = []
    for start_line, end_line, chunk_text in chunks:
        rows.append(
            (
                repo_id,
                file_id,
                None,
                start_line,
                end_line,
                chunk_text,
                max(1, len(chunk_text) // 4),
                hashlib.sha256(chunk_text.encode("utf-8", "replace")).hexdigest(),
            )
        )

    connection.executemany(
        """
        INSERT INTO code_chunks (
            repo_id, file_id, symbol_id, start_line, end_line, text,
            token_estimate, chunk_hash
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    return len(rows)
