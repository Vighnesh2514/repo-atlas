"""In-memory live scan progress.

Progress is operational telemetry for the UI. It is deliberately *not* stored
in the database: it must never affect the published snapshot, repository
generation, or the final ``index_runs`` statistics, and it disappears on
restart (where startup reconciliation turns interrupted runs into terminal
state). The progress API falls back to the latest run row when no live state
exists.

Each repository has at most one live state, identified by ``run_id``. Updates
carry the run id they belong to, so a delayed update from a superseded scan is
ignored. Counters are monotonic and terminal states are immutable.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

PHASE_LABELS = {
    "queued": "Queued",
    "discovering": "Discovering repository files\u2026",
    "hashing": "Checking file changes\u2026",
    "classifying": "Classifying changes\u2026",
    "staging": "Preparing the new index\u2026",
    "parsing": "Analyzing source files\u2026",
    "resolving_imports": "Resolving dependencies\u2026",
    "publishing": "Publishing the updated index\u2026",
    "completed": "Repository index updated.",
    "failed": "Scan failed. Your previous index is still available.",
    "cancelled": "Scan cancelled. Your previous index is still available.",
}

TERMINAL_PHASES = frozenset({"completed", "failed", "cancelled"})

_COUNTER_FIELDS = (
    "files_discovered",
    "files_hashed",
    "files_staged",
    "files_parsed",
    "files_parse_failed",
    "symbols_extracted",
    "imports_extracted",
    "dependencies_resolved",
)

_lock = threading.Lock()
_states: dict[int, "ProgressState"] = {}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


@dataclass
class ProgressState:
    repo_id: int
    run_id: int
    status: str = "queued"
    phase: str = "queued"
    started_at: str = field(default_factory=_now_iso)
    started_monotonic: float = field(default_factory=time.monotonic)
    finished_monotonic: float | None = None
    counters: dict[str, int | None] = field(default_factory=dict)
    cancellation_requested: bool = False
    publication_started: bool = False
    error_code: str | None = None
    error_message: str | None = None
    terminal: bool = False
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def update(self, **fields: Any) -> None:
        with self._lock:
            if self.terminal:
                return
            phase = fields.pop("phase", None)
            if phase is not None:
                if phase in TERMINAL_PHASES:
                    return
                self.phase = phase
                self.status = "running"
            for name in _COUNTER_FIELDS:
                value = fields.pop(name, None)
                if value is None:
                    continue
                previous = self.counters.get(name)
                self.counters[name] = value if previous is None else max(previous, value)
            for name in ("cancellation_requested", "publication_started"):
                value = fields.pop(name, None)
                if value is not None:
                    setattr(self, name, bool(value))

    def finish(
        self,
        status: str,
        *,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> None:
        with self._lock:
            if self.terminal:
                return
            self.status = status
            self.phase = status
            self.terminal = True
            self.finished_monotonic = time.monotonic()
            self.error_code = error_code
            self.error_message = error_message
            if status == "cancelled":
                self.cancellation_requested = True

    def payload(self) -> dict[str, Any]:
        with self._lock:
            end = self.finished_monotonic or time.monotonic()
            elapsed = max(0.0, end - self.started_monotonic)
            payload: dict[str, Any] = {
                "repo_id": self.repo_id,
                "run_id": self.run_id,
                "status": self.status,
                "phase": self.phase,
                "phase_label": PHASE_LABELS.get(self.phase, self.phase),
                "started_at": self.started_at,
                "elapsed_seconds": round(elapsed, 2),
                "cancellation_requested": self.cancellation_requested,
                "publication_started": self.publication_started,
                "error_code": self.error_code,
                "error_message": self.error_message,
            }
            for name in _COUNTER_FIELDS:
                payload[name] = self.counters.get(name)
            return payload


def start(repo_id: int, run_id: int) -> ProgressState:
    with _lock:
        state = ProgressState(repo_id=repo_id, run_id=run_id)
        _states[repo_id] = state
        return state


def update(repo_id: int, run_id: int, **fields: Any) -> None:
    with _lock:
        state = _states.get(repo_id)
    if state is None or state.run_id != run_id:
        return
    state.update(**fields)


def finish(
    repo_id: int,
    run_id: int,
    status: str,
    *,
    error_code: str | None = None,
    error_message: str | None = None,
) -> None:
    with _lock:
        state = _states.get(repo_id)
    if state is None or state.run_id != run_id:
        return
    state.finish(status, error_code=error_code, error_message=error_message)


def mark_cancellation_requested(repo_id: int, run_id: int) -> None:
    update(repo_id, run_id, cancellation_requested=True)


def live_payload(repo_id: int) -> dict[str, Any] | None:
    with _lock:
        state = _states.get(repo_id)
    return state.payload() if state is not None else None


def reset_for_tests() -> None:
    with _lock:
        _states.clear()
