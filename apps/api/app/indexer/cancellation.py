"""Cooperative cancellation for repository scans.

Each active scan owns one :class:`ScanCancellation` token, registered by
``service`` under its repository id. Work loops call :meth:`check` at safe
boundaries; it raises :class:`ScanCancelled` when a request has been accepted.

Publication is the one boundary that must never be interrupted. ``check`` and
``begin_publication`` share a lock, so the final checkpoint and the start of
publication resolve atomically:

* if a cancellation request wins, the next (or current) ``check`` raises and the
  scan never publishes;
* if ``begin_publication`` wins, the phase leaves ``scanning`` and later
  requests are reported as ``too_late`` without setting the event. The
  publication transaction then runs to completion and the committed database
  state decides the terminal result.

No thread is ever terminated; the worker stops at the next checkpoint.
"""

from __future__ import annotations

import threading
from enum import StrEnum


class ScanCancelled(Exception):
    """Raised at a cooperative checkpoint when the scan has been cancelled."""


class CancellationOutcome(StrEnum):
    """Result of a cancellation request, for the future API layer.

    ``accepted``       a running scan will stop at its next checkpoint.
    ``too_late``       publication has started or the scan is finishing; the
                       committed outcome stands.
    ``no_active_scan`` no scan is registered for that repository.
    ``stale_run``      an active scan exists but belongs to a different run;
                       the request was for a superseded scan.
    """

    ACCEPTED = "accepted"
    TOO_LATE = "too_late"
    NO_ACTIVE_SCAN = "no_active_scan"
    STALE_RUN = "stale_run"


class ScanCancellation:
    def __init__(self, run_id: int) -> None:
        self._lock = threading.Lock()
        self._event = threading.Event()
        self._phase = "scanning"
        self.run_id = run_id

    def check(self) -> None:
        """Raise ScanCancelled if a request was accepted. Cheap; no lock."""
        if self._event.is_set():
            raise ScanCancelled()

    def request(self) -> CancellationOutcome:
        """Accept a cancellation request unless publication has begun."""
        with self._lock:
            if self._phase != "scanning":
                return CancellationOutcome.TOO_LATE
            self._event.set()
            return CancellationOutcome.ACCEPTED

    def begin_publication(self) -> bool:
        """Atomically close cancellation and enter the publishing phase.

        Returns False when a cancellation was already accepted; the caller must
        not publish. Returns True exactly once per scan.
        """
        with self._lock:
            if self._event.is_set():
                return False
            self._phase = "publishing"
            return True

    def finish(self) -> None:
        """Mark the token terminal so later requests report ``too_late``."""
        with self._lock:
            self._phase = "finished"

    @property
    def requested(self) -> bool:
        return self._event.is_set()

    @property
    def phase(self) -> str:
        with self._lock:
            return self._phase
