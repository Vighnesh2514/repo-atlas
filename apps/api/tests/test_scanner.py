"""Scanner-level tests: exclusions, limits and failure tolerance."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.indexer import scanner as scanner_module
from app.indexer.scanner import ScanLimits, ScanStats, iter_scan
from tests.helpers import make_directory_link


def collect(root: Path, limits: ScanLimits | None = None):
    stats = ScanStats()
    directories = []
    files = []
    for event, payload in iter_scan(root, limits or ScanLimits(), stats):
        if event == "directory":
            directories.append(payload)
        else:
            files.extend(payload)
    return directories, files, stats


def file_names(files) -> set[str]:
    return {item.name for item in files}


def test_scan_collects_tree_and_stats(sample_repo: Path) -> None:
    directories, files, stats = collect(sample_repo)

    dir_names = {directory.rel_path for directory in directories}
    assert "" in dir_names
    assert {"src", "src/components", "nested", "nested/deep", "empty-dir"} <= dir_names

    assert {"app.ts", "util.py", "Button.tsx", "README.md", "leaf.ts", "large.txt"} == file_names(files)
    assert stats.files_indexed == 6
    assert stats.supported_files == 4
    assert stats.directories_seen == 6
    assert stats.truncated is False


def test_scan_excludes_internal_secret_binary_and_generated(sample_repo: Path) -> None:
    _, files, stats = collect(sample_repo)

    excluded = {
        ".env",
        "secrets.json",
        "id_rsa",
        "package-lock.json",
        "logo.png",
        "index.js",
        "config",
    }
    assert not excluded & file_names(files)
    assert stats.skipped_files >= 5


def test_large_files_are_kept_as_metadata_only(sample_repo: Path) -> None:
    _, files, _ = collect(sample_repo, ScanLimits(max_file_bytes=1024))

    large = next(item for item in files if item.name == "large.txt")
    assert large.skip_reason == "too_large"
    assert large.parse_status == "skipped"
    assert large.size_bytes == 4096


def test_unsupported_text_is_kept_but_marked(sample_repo: Path) -> None:
    _, files, _ = collect(sample_repo)

    readme = next(item for item in files if item.name == "README.md")
    assert readme.language is None
    assert readme.parse_status == "skipped"
    assert readme.skip_reason == "unsupported"


def test_unknown_binary_is_sniffed_and_excluded(tmp_path: Path) -> None:
    root = tmp_path / "sniff"
    root.mkdir()
    (root / "blob.dat2").write_bytes(b"\x00\x01\x02\x03binary")
    (root / "notes.weird").write_text("plain text\n", encoding="utf-8")

    _, files, _ = collect(root)

    assert "blob.dat2" not in file_names(files)
    assert "notes.weird" in file_names(files)


def test_depth_limit_stops_descent(sample_repo: Path) -> None:
    directories, files, stats = collect(sample_repo, ScanLimits(max_depth=1))

    dir_paths = {directory.rel_path for directory in directories}
    assert "nested" in dir_paths
    assert "nested/deep" not in dir_paths
    assert "leaf.ts" not in file_names(files)
    assert stats.skipped_directories >= 1


def test_file_limit_truncates(sample_repo: Path) -> None:
    _, files, stats = collect(sample_repo, ScanLimits(max_files=2))

    assert stats.truncated is True
    assert len(files) == 2


def test_permission_error_is_counted_not_raised(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "permission"
    locked = root / "locked"
    locked.mkdir(parents=True)
    (locked / "hidden.ts").write_text("export {};\n", encoding="utf-8")
    (root / "visible.ts").write_text("export {};\n", encoding="utf-8")

    real_scandir = scanner_module._scandir

    def guarded_scandir(path: Path):
        if Path(path).resolve() == locked.resolve():
            raise PermissionError("denied")
        return real_scandir(path)

    monkeypatch.setattr(scanner_module, "_scandir", guarded_scandir)

    _, files, stats = collect(root)

    assert "visible.ts" in file_names(files)
    assert "hidden.ts" not in file_names(files)
    assert stats.skipped_directories >= 1


def test_symlinked_directories_are_not_followed(tmp_path: Path) -> None:
    root = tmp_path / "links"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.ts").write_text("export {};\n", encoding="utf-8")

    make_directory_link(root / "linked", outside)

    _, files, stats = collect(root)

    assert "secret.ts" not in file_names(files)
    # A Windows junction can be reported as a directory on one filesystem and
    # as a link entry on another. The security guarantee is that it is skipped,
    # not which counter classifies it.
    assert stats.skipped_directories + stats.skipped_files >= 1


def test_scanner_does_not_read_large_file_contents(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "big"
    root.mkdir()
    (root / "big.ts").write_text("x" * 100_000, encoding="utf-8")

    opened: list[str] = []
    real_open = open

    def tracking_open(file, *args, **kwargs):
        opened.append(str(file))
        return real_open(file, *args, **kwargs)

    monkeypatch.setattr("builtins.open", tracking_open)

    _, files, _ = collect(root, ScanLimits(max_file_bytes=1024))

    # Known text extensions are trusted; the scanner must not open them at all.
    assert opened == []
    assert files[0].skip_reason == "too_large"
