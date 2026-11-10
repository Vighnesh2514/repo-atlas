"""Application configuration.

Configuration comes from environment variables only, so no machine-specific
path or secret is ever committed. Settings are frozen at startup and stored on
``app.state``; they are never serialised by an endpoint.

Environment variables
---------------------
REPO_ATLAS_ENV              development | test | production   (default: development)
REPO_ATLAS_LOG_LEVEL        DEBUG | INFO | WARNING | ERROR    (default: INFO)
REPO_ATLAS_LOG_JSON         true | false                      (default: true)
REPO_ATLAS_DATA_DIR         absolute or relative directory    (default: <repo>/data)
REPO_ATLAS_MAX_FILE_BYTES   content read ceiling              (default: 1048576)
REPO_ATLAS_MAX_FILES        files stored per repository       (default: 50000)
REPO_ATLAS_MAX_DEPTH        directory recursion depth         (default: 32)
REPO_ATLAS_EXCLUDE_DIRS     extra directory names, comma separated
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

APP_NAME = "repo-atlas-api"
# Kept at 0.1.0 for the Phase 1 contract; bump at a release boundary, not per phase.
APP_VERSION = "0.1.0"
API_V1_PREFIX = "/api/v1"

# .../apps/api/app/core/config.py -> .../repo-atlas
PROJECT_ROOT = Path(__file__).resolve().parents[4]
# .../apps/api/app/core/config.py -> .../apps/api
API_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"

DEFAULT_MAX_FILE_BYTES = 1_048_576  # 1 MiB
DEFAULT_MAX_FILES = 50_000
DEFAULT_MAX_DEPTH = 32
DEFAULT_BROWSE_LIMIT = 500
DEFAULT_GRAPH_MAX_NODES = 150
DEFAULT_GRAPH_MAX_EDGES = 300
DEFAULT_GRAPH_NEIGHBORHOOD_NODES = 50
DEFAULT_GRAPH_NEIGHBORHOOD_EDGES = 100

_TRUE_VALUES = {"1", "true", "t", "yes", "on"}
_FALSE_VALUES = {"0", "false", "f", "no", "off"}
_LOG_LEVELS = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}


def _read_env(name: str, default: str) -> str:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip()


def _read_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    value = raw.strip().lower()
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    raise ValueError(f"{name} must be a boolean value, got {raw!r}")


def _read_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}, got {value}")
    return value


def _read_csv(name: str) -> tuple[str, ...]:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return ()
    parts = [part.strip() for part in raw.replace(";", ",").split(",")]
    return tuple(part for part in parts if part)


def _load_dotenv() -> None:
    """Load ``apps/api/.env`` when python-dotenv is available.

    Existing environment variables always win (``override=False``), so a shell
    or service definition can supersede the file.
    """
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - dotenv is a pinned dependency
        return
    load_dotenv(API_ROOT / ".env", override=False)


@dataclass(frozen=True, slots=True)
class Settings:
    app_name: str = APP_NAME
    app_version: str = APP_VERSION
    environment: str = "development"
    log_level: str = "INFO"
    log_json: bool = True
    data_dir: Path = DEFAULT_DATA_DIR

    # Repository scanning limits (Phase 2).
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    max_files: int = DEFAULT_MAX_FILES
    max_depth: int = DEFAULT_MAX_DEPTH
    browse_limit: int = DEFAULT_BROWSE_LIMIT
    exclude_dirs: tuple[str, ...] = ()

    # Graph view limits (Phase 4).
    graph_max_nodes: int = DEFAULT_GRAPH_MAX_NODES
    graph_max_edges: int = DEFAULT_GRAPH_MAX_EDGES
    graph_neighborhood_nodes: int = DEFAULT_GRAPH_NEIGHBORHOOD_NODES
    graph_neighborhood_edges: int = DEFAULT_GRAPH_NEIGHBORHOOD_EDGES

    @property
    def is_production(self) -> bool:
        return self.environment.lower() in {"prod", "production"}

    @property
    def database_path(self) -> Path:
        return self.data_dir / "atlas.db"

    @property
    def migrations_dir(self) -> Path:
        return Path(__file__).resolve().parent.parent / "db" / "migrations"


def build_settings(
    *,
    environment: str | None = None,
    log_level: str | None = None,
    log_json: bool | None = None,
    data_dir: Path | None = None,
    max_file_bytes: int | None = None,
    max_files: int | None = None,
    max_depth: int | None = None,
    exclude_dirs: tuple[str, ...] | None = None,
    graph_max_nodes: int | None = None,
    graph_max_edges: int | None = None,
    graph_neighborhood_nodes: int | None = None,
    graph_neighborhood_edges: int | None = None,
) -> Settings:
    """Build settings from the environment, with explicit overrides for tests."""
    _load_dotenv()

    resolved_level = (log_level or _read_env("REPO_ATLAS_LOG_LEVEL", "INFO")).upper()
    if resolved_level not in _LOG_LEVELS:
        raise ValueError(
            f"REPO_ATLAS_LOG_LEVEL must be one of {sorted(_LOG_LEVELS)}, got {resolved_level!r}"
        )

    return Settings(
        environment=environment or _read_env("REPO_ATLAS_ENV", "development"),
        log_level=resolved_level,
        log_json=_read_bool("REPO_ATLAS_LOG_JSON", True) if log_json is None else log_json,
        data_dir=Path(data_dir or _read_env("REPO_ATLAS_DATA_DIR", str(DEFAULT_DATA_DIR))),
        max_file_bytes=(
            _read_int("REPO_ATLAS_MAX_FILE_BYTES", DEFAULT_MAX_FILE_BYTES, minimum=1_024, maximum=64 * 1024 * 1024)
            if max_file_bytes is None
            else max_file_bytes
        ),
        max_files=(
            _read_int("REPO_ATLAS_MAX_FILES", DEFAULT_MAX_FILES, minimum=1, maximum=500_000)
            if max_files is None
            else max_files
        ),
        max_depth=(
            _read_int("REPO_ATLAS_MAX_DEPTH", DEFAULT_MAX_DEPTH, minimum=1, maximum=256)
            if max_depth is None
            else max_depth
        ),
        exclude_dirs=(
            _read_csv("REPO_ATLAS_EXCLUDE_DIRS")
            if exclude_dirs is None
            else exclude_dirs
        ),
        graph_max_nodes=(
            _read_int("REPO_ATLAS_GRAPH_MAX_NODES", DEFAULT_GRAPH_MAX_NODES, minimum=10, maximum=500)
            if graph_max_nodes is None
            else graph_max_nodes
        ),
        graph_max_edges=(
            _read_int("REPO_ATLAS_GRAPH_MAX_EDGES", DEFAULT_GRAPH_MAX_EDGES, minimum=10, maximum=1000)
            if graph_max_edges is None
            else graph_max_edges
        ),
        graph_neighborhood_nodes=(
            _read_int(
                "REPO_ATLAS_GRAPH_NEIGHBORHOOD_NODES",
                DEFAULT_GRAPH_NEIGHBORHOOD_NODES,
                minimum=5,
                maximum=200,
            )
            if graph_neighborhood_nodes is None
            else graph_neighborhood_nodes
        ),
        graph_neighborhood_edges=(
            _read_int(
                "REPO_ATLAS_GRAPH_NEIGHBORHOOD_EDGES",
                DEFAULT_GRAPH_NEIGHBORHOOD_EDGES,
                minimum=10,
                maximum=500,
            )
            if graph_neighborhood_edges is None
            else graph_neighborhood_edges
        ),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings, cached after the first call."""
    return build_settings()
