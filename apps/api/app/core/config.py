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
REPO_ATLAS_GIT_EXECUTABLE   absolute or PATH-resolved Git executable (default: git)
REPO_ATLAS_GIT_TIMEOUT_SECONDS     1-60 (default: 10)
REPO_ATLAS_GIT_MAX_OUTPUT_BYTES    4096-8388608 (default: 1048576)
REPO_ATLAS_GIT_MAX_DIFF_BYTES      4096-8388608 (default: 512000)
REPO_ATLAS_GIT_MAX_FILES           10-2000 (default: 200)
REPO_ATLAS_GIT_MAX_COMMITS         1-200 (default: 50)

AI configuration (all disabled by default; API keys are environment-only)
REPO_ATLAS_AI_ENABLED       true | false                      (default: false)
REPO_ATLAS_AI_PROVIDER      none | mock | openai_compatible   (default: none)
REPO_ATLAS_AI_MODEL         provider model id                 (default: empty)
REPO_ATLAS_AI_BASE_URL      provider endpoint                 (default: empty)
REPO_ATLAS_AI_API_KEY       provider key; never persisted     (default: empty)
REPO_ATLAS_AI_TIMEOUT_SECONDS      5–120                     (default: 30)
REPO_ATLAS_AI_MAX_CONTEXT_TOKENS   256–32000                 (default: 6000)
REPO_ATLAS_AI_MAX_OUTPUT_TOKENS    64–4096                   (default: 800)
REPO_ATLAS_AI_TEMPERATURE          0.0–1.0                   (default: 0.1)
REPO_ATLAS_AI_MAX_RETRIES          0–2                       (default: 1)
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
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
DEFAULT_GIT_TIMEOUT_SECONDS = 10
DEFAULT_GIT_MAX_OUTPUT_BYTES = 1_048_576
DEFAULT_GIT_MAX_DIFF_BYTES = 512_000
DEFAULT_GIT_MAX_FILES = 200
DEFAULT_GIT_MAX_COMMITS = 50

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


def _read_float(
    name: str, default: float, *, minimum: float, maximum: float
) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        value = float(raw.strip())
    except ValueError as exc:
        raise ValueError(f"{name} must be a number, got {raw!r}") from exc
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}, got {value}")
    return value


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

    # Read-only Git inspection limits (Phase 8.1).
    git_executable: str = "git"
    git_timeout_seconds: int = DEFAULT_GIT_TIMEOUT_SECONDS
    git_max_output_bytes: int = DEFAULT_GIT_MAX_OUTPUT_BYTES
    git_max_diff_bytes: int = DEFAULT_GIT_MAX_DIFF_BYTES
    git_max_files: int = DEFAULT_GIT_MAX_FILES
    git_max_commits: int = DEFAULT_GIT_MAX_COMMITS

    # AI configuration (Phase 5.3). Disabled by default; no provider is
    # constructed until the enable flag, a valid configuration and per-repo
    # consent all exist. The API key is environment-only and never serialized.
    ai_enabled: bool = False
    ai_provider: str = "none"
    ai_model: str = ""
    ai_base_url: str = ""
    ai_api_key: str | None = field(default=None, repr=False)
    ai_timeout_seconds: int = 30
    ai_max_context_tokens: int = 6_000
    ai_max_output_tokens: int = 800
    ai_temperature: float = 0.1
    ai_max_retries: int = 1

    @property
    def is_production(self) -> bool:
        return self.environment.lower() in {"prod", "production"}

    @property
    def database_path(self) -> Path:
        return self.data_dir / "atlas.db"

    @property
    def staging_dir(self) -> Path:
        return self.data_dir / "staging"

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
    git_executable: str | None = None,
    git_timeout_seconds: int | None = None,
    git_max_output_bytes: int | None = None,
    git_max_diff_bytes: int | None = None,
    git_max_files: int | None = None,
    git_max_commits: int | None = None,
    ai_enabled: bool | None = None,
    ai_provider: str | None = None,
    ai_model: str | None = None,
    ai_base_url: str | None = None,
    ai_api_key: str | None = None,
    ai_timeout_seconds: int | None = None,
    ai_max_context_tokens: int | None = None,
    ai_max_output_tokens: int | None = None,
    ai_temperature: float | None = None,
    ai_max_retries: int | None = None,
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
        git_executable=(
            _read_env("REPO_ATLAS_GIT_EXECUTABLE", "git")
            if git_executable is None
            else git_executable.strip()
        ),
        git_timeout_seconds=(
            _read_int(
                "REPO_ATLAS_GIT_TIMEOUT_SECONDS",
                DEFAULT_GIT_TIMEOUT_SECONDS,
                minimum=1,
                maximum=60,
            )
            if git_timeout_seconds is None
            else git_timeout_seconds
        ),
        git_max_output_bytes=(
            _read_int(
                "REPO_ATLAS_GIT_MAX_OUTPUT_BYTES",
                DEFAULT_GIT_MAX_OUTPUT_BYTES,
                minimum=4_096,
                maximum=8 * 1024 * 1024,
            )
            if git_max_output_bytes is None
            else git_max_output_bytes
        ),
        git_max_diff_bytes=(
            _read_int(
                "REPO_ATLAS_GIT_MAX_DIFF_BYTES",
                DEFAULT_GIT_MAX_DIFF_BYTES,
                minimum=4_096,
                maximum=8 * 1024 * 1024,
            )
            if git_max_diff_bytes is None
            else git_max_diff_bytes
        ),
        git_max_files=(
            _read_int(
                "REPO_ATLAS_GIT_MAX_FILES",
                DEFAULT_GIT_MAX_FILES,
                minimum=10,
                maximum=2_000,
            )
            if git_max_files is None
            else git_max_files
        ),
        git_max_commits=(
            _read_int(
                "REPO_ATLAS_GIT_MAX_COMMITS",
                DEFAULT_GIT_MAX_COMMITS,
                minimum=1,
                maximum=200,
            )
            if git_max_commits is None
            else git_max_commits
        ),
        ai_enabled=(
            _read_bool("REPO_ATLAS_AI_ENABLED", False)
            if ai_enabled is None
            else ai_enabled
        ),
        ai_provider=(
            _read_env("REPO_ATLAS_AI_PROVIDER", "none").lower()
            if ai_provider is None
            else ai_provider.strip().lower()
        ),
        ai_model=(
            _read_env("REPO_ATLAS_AI_MODEL", "")
            if ai_model is None
            else ai_model.strip()
        ),
        ai_base_url=(
            _read_env("REPO_ATLAS_AI_BASE_URL", "")
            if ai_base_url is None
            else ai_base_url.strip()
        ),
        ai_api_key=(
            (_read_env("REPO_ATLAS_AI_API_KEY", "") or None)
            if ai_api_key is None
            else (ai_api_key.strip() or None)
        ),
        ai_timeout_seconds=(
            _read_int("REPO_ATLAS_AI_TIMEOUT_SECONDS", 30, minimum=5, maximum=120)
            if ai_timeout_seconds is None
            else ai_timeout_seconds
        ),
        ai_max_context_tokens=(
            _read_int(
                "REPO_ATLAS_AI_MAX_CONTEXT_TOKENS",
                6_000,
                minimum=256,
                maximum=32_000,
            )
            if ai_max_context_tokens is None
            else ai_max_context_tokens
        ),
        ai_max_output_tokens=(
            _read_int(
                "REPO_ATLAS_AI_MAX_OUTPUT_TOKENS",
                800,
                minimum=64,
                maximum=4_096,
            )
            if ai_max_output_tokens is None
            else ai_max_output_tokens
        ),
        ai_temperature=(
            _read_float("REPO_ATLAS_AI_TEMPERATURE", 0.1, minimum=0.0, maximum=1.0)
            if ai_temperature is None
            else ai_temperature
        ),
        ai_max_retries=(
            _read_int("REPO_ATLAS_AI_MAX_RETRIES", 1, minimum=0, maximum=2)
            if ai_max_retries is None
            else ai_max_retries
        ),
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings, cached after the first call."""
    return build_settings()
