"""Hardened, bounded, read-only Git subprocess execution.

No shell is used. The executable is resolved once from trusted server settings;
callers provide only validated subcommands, refs and repository-relative paths.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import threading
from pathlib import Path

from app.core.config import Settings
from app.git.errors import GitInspectionError
from app.git.models import GitExecution

_GIT_CONFIG = (
    ("core.fsmonitor", "false"),
    ("core.untrackedCache", "false"),
    ("core.hooksPath", ""),
    ("core.pager", "cat"),
    ("diff.external", ""),
    ("diff.renames", "true"),
    ("gc.auto", "0"),
    ("maintenance.auto", "false"),
)
_GIT_GLOBAL_FLAGS = (
    "--no-pager",
    "--no-optional-locks",
    "--no-replace-objects",
    "--literal-pathspecs",
)
_MAX_STDERR_BYTES = 65_536


class GitRunner:
    """Execute bounded, read-only Git commands with a controlled environment."""

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._executable = self._resolve_executable(settings.git_executable)
        self._timeout = settings.git_timeout_seconds
        self._max_output = settings.git_max_output_bytes

    @staticmethod
    def _resolve_executable(raw: str) -> str | None:
        value = (raw or "").strip()
        if not value:
            return None
        candidate = Path(value).expanduser()
        if candidate.is_absolute() or os.path.dirname(value):
            try:
                resolved = candidate.resolve(strict=True)
            except (OSError, ValueError):
                return None
            if not resolved.is_file():
                return None
            return str(resolved)
        resolved = shutil.which(value)
        return resolved if resolved else None

    @property
    def available(self) -> bool:
        return self._executable is not None

    def _environment(self) -> dict[str, str]:
        env = {
            key: value
            for key, value in os.environ.items()
            if not key.upper().startswith("GIT_")
        }
        env.update(
            {
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_ASKPASS": "",
                "SSH_ASKPASS": "",
                "GCM_INTERACTIVE": "Never",
                "GIT_PAGER": "cat",
                "PAGER": "cat",
                "GIT_OPTIONAL_LOCKS": "0",
                "GIT_NO_LAZY_FETCH": "1",
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_SYSTEM": os.devnull,
                "GIT_ATTR_NOSYSTEM": "1",
                "GIT_DISCOVERY_ACROSS_FILESYSTEM": "0",
                "LC_ALL": "C",
                "LANG": "C",
            }
        )
        return env

    def _command(self, args: list[str]) -> list[str]:
        if self._executable is None:
            raise GitInspectionError(
                "Git is not available on this machine.",
                code="git_not_available",
                status_code=503,
            )
        command = [self._executable, *_GIT_GLOBAL_FLAGS]
        for key, value in _GIT_CONFIG:
            command.extend(["-c", f"{key}={value}"])
        command.extend(args)
        return command

    @staticmethod
    def _terminate_tree(process: subprocess.Popen[bytes]) -> None:
        if process.poll() is not None:
            return
        try:
            if os.name == "nt":
                system_root = os.environ.get("SystemRoot", r"C:\Windows")
                taskkill = Path(system_root) / "System32" / "taskkill.exe"
                if taskkill.is_file():
                    subprocess.run(
                        [str(taskkill), "/PID", str(process.pid), "/T", "/F"],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        check=False,
                        timeout=3,
                    )
                else:
                    process.kill()
            else:
                os.killpg(os.getpgid(process.pid), signal.SIGKILL)
        except (OSError, ProcessLookupError, subprocess.TimeoutExpired):
            try:
                process.kill()
            except OSError:
                pass

    def _read_stream(
        self,
        stream,
        limit: int,
        sink: dict[str, object],
        process: subprocess.Popen[bytes],
    ) -> None:
        chunks: list[bytes] = []
        total = 0
        try:
            while True:
                chunk = stream.read(8192)
                if not chunk:
                    break
                remaining = limit - total
                if remaining > 0:
                    chunks.append(chunk[:remaining])
                    total += min(len(chunk), remaining)
                if total >= limit:
                    sink["truncated"] = True
                    self._terminate_tree(process)
                    break
        except (OSError, ValueError):
            pass
        finally:
            sink["data"] = b"".join(chunks)
            try:
                stream.close()
            except OSError:
                pass

    def run(
        self,
        cwd: Path,
        args: list[str],
        *,
        timeout_seconds: int | None = None,
        max_stdout: int | None = None,
    ) -> GitExecution:
        if not cwd.is_dir():
            raise GitInspectionError(
                "The repository working directory is unavailable.",
                code="git_worktree_required",
                status_code=422,
            )
        command = self._command(args)
        timeout = timeout_seconds or self._timeout
        stdout_limit = max_stdout or self._max_output
        stdout_sink: dict[str, object] = {"data": b"", "truncated": False}
        stderr_sink: dict[str, object] = {"data": b"", "truncated": False}

        try:
            process = subprocess.Popen(
                command,
                cwd=str(cwd),
                env=self._environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                start_new_session=(os.name != "nt"),
                creationflags=(
                    subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
                ),
            )
        except FileNotFoundError as exc:
            raise GitInspectionError(
                "Git is not available on this machine.",
                code="git_not_available",
                status_code=503,
            ) from exc
        except OSError as exc:
            raise GitInspectionError(
                "Git could not be started.",
                code="git_not_available",
                status_code=503,
            ) from exc

        stdout_thread = threading.Thread(
            target=self._read_stream,
            args=(process.stdout, stdout_limit, stdout_sink, process),
            daemon=True,
        )
        stderr_thread = threading.Thread(
            target=self._read_stream,
            args=(process.stderr, _MAX_STDERR_BYTES, stderr_sink, process),
            daemon=True,
        )
        stdout_thread.start()
        stderr_thread.start()

        timed_out = False
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            self._terminate_tree(process)
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass

        stdout_thread.join(timeout=3)
        stderr_thread.join(timeout=3)
        if process.poll() is None:
            self._terminate_tree(process)

        return GitExecution(
            stdout=bytes(stdout_sink["data"]),
            stderr=bytes(stderr_sink["data"]),
            returncode=int(process.returncode if process.returncode is not None else -1),
            timed_out=timed_out,
            truncated=bool(stdout_sink["truncated"] or stderr_sink["truncated"]),
        )
