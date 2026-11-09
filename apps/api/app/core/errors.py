"""Application-level errors.

`AppError` represents an expected, intentional failure with a stable machine
code. Anything else is a bug and is rendered as a generic 500 so internals
never reach the client.
"""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    """Expected failure rendered as ``{"error": {"code", "message"}}``."""

    def __init__(
        self,
        message: str,
        *,
        code: str = "internal_error",
        status_code: int = 500,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.status_code = status_code
        self.details = details
