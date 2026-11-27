"""Validate Git-returned repository-relative paths without trimming names.

Git permits filenames with leading/trailing spaces and other unusual characters.
The general API path helper trims input, so Git inspection uses this validator
while still rejecting traversal, absolute paths, drive prefixes and NUL bytes.
"""

from __future__ import annotations

import re

from app.git.errors import GitInspectionError

_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")


def normalize_git_path(raw: str, *, allow_empty: bool = False) -> str:
    value = raw.replace("\\", "/")
    if "\x00" in value:
        raise GitInspectionError(
            "The Git path contains invalid characters.",
            code="invalid_path",
            status_code=400,
        )
    if value.startswith("/"):
        raise GitInspectionError(
            "Git paths must be repository-relative.",
            code="invalid_path",
            status_code=400,
        )
    if _DRIVE_PREFIX.match(value):
        raise GitInspectionError(
            "Absolute Git paths are not accepted.",
            code="invalid_path",
            status_code=400,
        )
    parts = [part for part in value.split("/") if part not in ("", ".")]
    if any(part == ".." for part in parts):
        raise GitInspectionError(
            "Path traversal is not allowed.",
            code="path_traversal",
            status_code=400,
        )
    if not parts and not allow_empty:
        raise GitInspectionError(
            "A Git file path is required.",
            code="invalid_path",
            status_code=400,
        )
    return "/".join(parts)
