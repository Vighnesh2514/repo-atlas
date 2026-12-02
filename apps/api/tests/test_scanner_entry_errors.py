"""Scanner behaviour when individual entries cannot be inspected.

Each failure is injected for one entry so the counters can be compared with a
clean control scan of the same tree.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from app.indexer import scanner as scanner_module
from app.indexer.scanner import ScanLimits, ScanStats, iter_scan


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    root = tmp_path / "root"
    (root / "sub").mkdir(parents=True)
    (root / "sub" / "a.py").write_text("def a():\n    return 1\n", encoding="utf-8")
    (root / "sub" / "b.py").write_text("def b():\n    return 2\n", encoding="utf-8")
    (root / "top.txt").write_text("plain text\n", encoding="utf-8")
    (root / "unknown.zzz").write_text("opaque payload\n", encoding="utf-8")
    return root


def scan(root: Path) -> tuple[ScanStats, set[str]]:
    stats = ScanStats()
    names: set[str] = set()
    for event, payload in iter_scan(root, ScanLimits(), stats):
        if event == "files":
            names.update(item.rel_path for item in payload)
    return stats, names


class _FailingEntry:
    """Wraps a real DirEntry and raises OSError from one chosen method."""

    def __init__(self, entry, failing_method: str | None) -> None:
        self._entry = entry
        self._failing = failing_method
        self.name = entry.name
        self.path = entry.path

    def _maybe_fail(self, method: str) -> None:
        if self._failing == method:
            raise OSError(f"{method} unavailable for {self.name}")

    def is_dir(self, follow_symlinks: bool = True) -> bool:
        self._maybe_fail("is_dir")
        return self._entry.is_dir(follow_symlinks=follow_symlinks)

    def is_file(self, follow_symlinks: bool = True) -> bool:
        return self._entry.is_file(follow_symlinks=follow_symlinks)

    def is_symlink(self) -> bool:
        return self._entry.is_symlink()

    def stat(self, follow_symlinks: bool = True):
        self._maybe_fail("stat")
        return self._entry.stat(follow_symlinks=follow_symlinks)


def _wrap_scandir(monkeypatch: pytest.MonkeyPatch, target: str, method: str) -> None:
    original = scanner_module._scandir

    @contextmanager
    def scandir(path: Path) -> Iterator[list[_FailingEntry]]:
        with original(path) as iterator:
            yield [
                _FailingEntry(entry, method if entry.name == target else None)
                for entry in iterator
            ]

    monkeypatch.setattr(scanner_module, "_scandir", scandir)


def test_control_scan_has_no_skips(tree: Path) -> None:
    stats, names = scan(tree)

    assert names == {"sub/a.py", "sub/b.py", "top.txt", "unknown.zzz"}
    assert stats.files_indexed == 4
    assert stats.skipped_files == 0
    assert stats.skipped_directories == 0
    assert stats.unreadable_paths == []


def test_is_dir_oserror_skips_only_that_entry(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _wrap_scandir(monkeypatch, "a.py", "is_dir")

    stats, names = scan(tree)

    assert "sub/a.py" not in names
    assert names == {"sub/b.py", "top.txt", "unknown.zzz"}
    assert stats.files_indexed == 3
    assert stats.skipped_files == 1
    assert stats.skipped_directories == 0
    assert stats.unreadable_paths == ["sub/a.py"]


def test_stat_oserror_skips_only_that_entry(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _wrap_scandir(monkeypatch, "a.py", "stat")

    stats, names = scan(tree)

    assert "sub/a.py" not in names
    assert names == {"sub/b.py", "top.txt", "unknown.zzz"}
    assert stats.files_indexed == 3
    assert stats.skipped_files == 1
    assert stats.skipped_directories == 0
    assert stats.unreadable_paths == ["sub/a.py"]


def test_sniff_oserror_skips_only_that_entry(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    original = scanner_module._sniff_binary

    def unreadable(path: str) -> bool:
        if Path(path).name == "unknown.zzz":
            raise OSError("sniff failed")
        return original(path)

    monkeypatch.setattr(scanner_module, "_sniff_binary", unreadable)

    stats, names = scan(tree)

    assert "unknown.zzz" not in names
    assert names == {"sub/a.py", "sub/b.py", "top.txt"}
    assert stats.files_indexed == 3
    assert stats.skipped_files == 1
    assert stats.skipped_directories == 0
    assert stats.unreadable_paths == ["unknown.zzz"]


def test_link_inspection_oserror_on_directory_counts_as_directory(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = scanner_module._is_link

    def unreadable_link(entry) -> bool:
        if entry.name == "sub":
            raise OSError("link status unavailable")
        return original(entry)

    monkeypatch.setattr(scanner_module, "_is_link", unreadable_link)

    stats, names = scan(tree)

    assert not {"sub/a.py", "sub/b.py"} & names
    assert names == {"top.txt", "unknown.zzz"}
    assert stats.files_indexed == 2
    assert stats.skipped_directories == 1
    assert stats.skipped_files == 0
    assert stats.unreadable_paths == ["sub"]


def test_link_inspection_oserror_on_file_counts_as_file(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = scanner_module._is_link

    def unreadable_link(entry) -> bool:
        if entry.name == "top.txt":
            raise OSError("link status unavailable")
        return original(entry)

    monkeypatch.setattr(scanner_module, "_is_link", unreadable_link)

    stats, names = scan(tree)

    assert "top.txt" not in names
    assert stats.skipped_files == 1
    assert stats.skipped_directories == 0
    assert stats.unreadable_paths == ["top.txt"]
