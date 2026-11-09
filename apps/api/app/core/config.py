"""Application configuration.

Configuration comes from environment variables only, so no machine-specific
path or secret is ever committed. Settings are frozen at startup and stored on
``app.state``; they are never serialised by an endpoint.

Environment variables
---------------------
REPO_ATLAS_ENV          development | test | production   (default: development)
REPO_ATLAS_LOG_LEVEL    DEBUG | INFO | WARNING | ERROR    (default: INFO)
REPO_ATLAS_LOG_JSON     true | false                      (default: true)
REPO_ATLAS_DATA_DIR     absolute or relative directory    (default: <repo>/data)
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

APP_NAME = "repo-atlas-api"
APP_VERSION = "0.1.0"
API_V1_PREFIX = "/api/v1"

# .../apps/api/app/core/config.py -> .../repo-atlas
PROJECT_ROOT = Path(__file__).resolve().parents[4]
# .../apps/api/app/core/config.py -> .../apps/api
API_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"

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
    )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings, cached after the first call."""
    return build_settings()
