"""Local directory browsing for the import picker.

This is intentionally narrow: it lists directory *names* only. It never returns
file contents, never follows links, and hides credential directories.
"""

from __future__ import annotations

import os
import string
from pathlib import Path

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from app.core.config import Settings
from app.core.errors import AppError
from app.core.paths import normalize_directory
from app.indexer.filters import is_excluded_dir

router = APIRouter(prefix="/fs", tags=["filesystem"])


class RootEntry(BaseModel):
    label: str
    path: str


class RootsResponse(BaseModel):
    roots: list[RootEntry]
    home: str | None


class DirectoryEntry(BaseModel):
    name: str
    path: str


class DirectoryListingResponse(BaseModel):
    path: str
    parent: str | None
    directories: list[DirectoryEntry]
    truncated: bool


def _local_roots() -> list[RootEntry]:
    roots: list[RootEntry] = []
    if os.name == "nt":
        for letter in string.ascii_uppercase:
            candidate = f"{letter}:\\"
            if os.path.exists(candidate):
                roots.append(RootEntry(label=candidate, path=candidate))
    else:
        roots.append(RootEntry(label="/", path="/"))
    return roots


@router.get("/roots", response_model=RootsResponse, summary="Local drives and home directory")
def list_roots() -> dict[str, object]:
    home = Path.home()
    home_path = str(home) if home.exists() else None
    return {"roots": _local_roots(), "home": home_path}


@router.get("/directories", response_model=DirectoryListingResponse, summary="List subdirectories")
def list_directories(
    request: Request,
    path: str = Query(min_length=1, max_length=4096),
) -> dict[str, object]:
    settings: Settings = request.app.state.settings
    directory = normalize_directory(path)

    entries: list[DirectoryEntry] = []
    truncated = False

    try:
        with os.scandir(directory) as iterator:
            for entry in iterator:
                if len(entries) >= settings.browse_limit:
                    truncated = True
                    break
                try:
                    if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                        continue
                except OSError:
                    continue
                if is_excluded_dir(entry.name, settings.exclude_dirs):
                    continue
                entries.append(DirectoryEntry(name=entry.name, path=str(directory / entry.name)))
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

    entries.sort(key=lambda item: item.name.lower())
    parent = directory.parent if directory.parent != directory else None

    return {
        "path": str(directory),
        "parent": str(parent) if parent is not None else None,
        "directories": entries,
        "truncated": truncated,
    }
