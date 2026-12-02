"""Path validation and containment.

Every path that reaches the filesystem passes through this module. The rules:

* Repository roots must be absolute, existing, readable directories on a local
  drive. UNC paths and mapped network drives are rejected.
* Client-supplied file paths are repository-relative, POSIX-style, and rejected
  if they contain traversal segments, drive letters, or a leading slash.
* Resolved paths must stay inside the repository root; symlinks are resolved
  before the containment check so a link cannot escape.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from app.core.errors import AppError

_DRIVE_PREFIX = re.compile(r"^[A-Za-z]:")
_MAX_PATH_LENGTH = 4096


def is_network_path(path: Path) -> bool:
    """True for UNC paths and (on Windows) mapped network drives."""
    text = str(path)
    if text.startswith("\\\\") or text.startswith("//"):
        return True

    if os.name == "nt":
        drive = os.path.splitdrive(text)[0]
        if not drive:
            return False
        try:
            import ctypes

            drive_root = f"{drive}\\"
            # 4 == DRIVE_REMOTE
            return int(ctypes.windll.kernel32.GetDriveTypeW(drive_root)) == 4
        except Exception:
            return False

    return False


def normalize_directory(raw_path: str) -> Path:
    """Validate a user-supplied directory path and return its resolved form.

    Raises ``AppError`` with a stable code for every rejection reason.
    """
    candidate = (raw_path or "").strip()
    if not candidate or "\x00" in candidate:
        raise AppError("A directory path is required.", code="invalid_path", status_code=400)
    if len(candidate) > _MAX_PATH_LENGTH:
        raise AppError("The directory path is too long.", code="invalid_path", status_code=400)

    try:
        path = Path(candidate).expanduser()
    except (OSError, ValueError) as exc:
        raise AppError("The directory path is not valid.", code="invalid_path", status_code=400) from exc

    if not path.is_absolute():
        raise AppError(
            "Enter an absolute directory path (for example C:\\projects\\my-app).",
            code="invalid_path",
            status_code=400,
        )

    try:
        resolved = path.resolve(strict=False)
    except (OSError, ValueError) as exc:
        raise AppError("The directory path could not be resolved.", code="invalid_path", status_code=400) from exc

    if is_network_path(resolved):
        raise AppError(
            "Network shares are not supported. Choose a directory on a local drive.",
            code="network_path_unsupported",
            status_code=400,
        )

    try:
        exists = resolved.exists()
    except OSError as exc:
        raise AppError("The directory could not be accessed.", code="permission_denied", status_code=403) from exc

    if not exists:
        raise AppError("That directory does not exist.", code="path_not_found", status_code=404)

    if not resolved.is_dir():
        raise AppError("That path is a file, not a directory.", code="not_a_directory", status_code=400)

    _assert_readable_directory(resolved)
    return resolved


def _assert_readable_directory(path: Path) -> None:
    try:
        with os.scandir(path) as iterator:
            next(iterator, None)
    except PermissionError as exc:
        raise AppError(
            "Permission denied while reading that directory.",
            code="permission_denied",
            status_code=403,
        ) from exc
    except OSError as exc:
        raise AppError(
            "That directory could not be read.",
            code="directory_unreadable",
            status_code=400,
        ) from exc


def normalize_relative_path(raw_path: str, *, allow_empty: bool = False) -> tuple[str, ...]:
    """Validate a repository-relative path and return its segments."""
    candidate = (raw_path or "").strip()
    if "\x00" in candidate:
        raise AppError("The path contains invalid characters.", code="invalid_path", status_code=400)

    candidate = candidate.replace("\\", "/")
    if candidate.startswith("/"):
        raise AppError("Paths must be relative to the repository root.", code="invalid_path", status_code=400)
    if _DRIVE_PREFIX.match(candidate):
        raise AppError("Absolute paths are not accepted here.", code="invalid_path", status_code=400)

    segments = [segment for segment in candidate.split("/") if segment not in ("", ".")]
    if any(segment == ".." for segment in segments):
        raise AppError("Path traversal is not allowed.", code="path_traversal", status_code=400)

    if not segments and not allow_empty:
        raise AppError("A file path is required.", code="invalid_path", status_code=400)

    return tuple(segments)


def relative_to_posix(segments: tuple[str, ...]) -> str:
    return "/".join(segments)


def canonical_relative_path(raw_path: str) -> str:
    """Return the canonical POSIX form of a repository-relative path.

    Absolute paths and traversal are rejected by ``normalize_relative_path``.
    """
    return relative_to_posix(normalize_relative_path(raw_path))


def resolve_within_root(root: Path, segments: tuple[str, ...]) -> Path:
    """Resolve a relative path and guarantee it stays inside ``root``."""
    root_resolved = root.resolve()
    candidate = root_resolved.joinpath(*segments)

    try:
        resolved = candidate.resolve(strict=False)
    except (OSError, ValueError) as exc:
        raise AppError("The path could not be resolved.", code="invalid_path", status_code=400) from exc

    try:
        common = os.path.commonpath([str(root_resolved), str(resolved)])
    except ValueError as exc:
        raise AppError("The path is outside the repository.", code="path_outside_repository", status_code=400) from exc

    if os.path.normcase(common) != os.path.normcase(str(root_resolved)):
        raise AppError(
            "The path resolves outside the repository.",
            code="path_outside_repository",
            status_code=400,
        )

    return resolved
