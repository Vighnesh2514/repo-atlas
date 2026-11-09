"""Path validation and containment tests."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.core.errors import AppError
from app.core.paths import (
    is_network_path,
    normalize_directory,
    normalize_relative_path,
    resolve_within_root,
)
from tests.helpers import make_directory_link


@pytest.mark.parametrize(
    "value",
    ["../secret.txt", "..\\secret.txt", "src/../../secret", "src/..", "/etc/passwd", "C:\\Windows\\win.ini"],
)
def test_relative_path_rejects_traversal_and_absolute(value: str) -> None:
    with pytest.raises(AppError) as caught:
        normalize_relative_path(value)
    assert caught.value.code in {"path_traversal", "invalid_path"}


def test_relative_path_accepts_nested_file() -> None:
    assert normalize_relative_path("src\\components\\Button.tsx") == (
        "src",
        "components",
        "Button.tsx",
    )


def test_relative_path_allows_empty_for_root() -> None:
    assert normalize_relative_path("", allow_empty=True) == ()


def test_normalize_directory_rejects_relative_path() -> None:
    with pytest.raises(AppError) as caught:
        normalize_directory("relative/folder")
    assert caught.value.code == "invalid_path"


def test_normalize_directory_rejects_missing_path(tmp_path: Path) -> None:
    with pytest.raises(AppError) as caught:
        normalize_directory(str(tmp_path / "does-not-exist"))
    assert caught.value.code == "path_not_found"


def test_normalize_directory_rejects_file(tmp_path: Path) -> None:
    file_path = tmp_path / "file.txt"
    file_path.write_text("x", encoding="utf-8")

    with pytest.raises(AppError) as caught:
        normalize_directory(str(file_path))
    assert caught.value.code == "not_a_directory"


def test_normalize_directory_returns_resolved_path(tmp_path: Path) -> None:
    directory = tmp_path / "repo"
    directory.mkdir()

    assert normalize_directory(str(directory)) == directory.resolve()


def test_unc_paths_are_rejected() -> None:
    if os.name != "nt":
        pytest.skip("UNC semantics are Windows-specific")

    with pytest.raises(AppError) as caught:
        normalize_directory("\\\\server\\share\\repo")
    assert caught.value.code == "network_path_unsupported"


def test_resolve_within_root_blocks_escape(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()

    with pytest.raises(AppError) as caught:
        resolve_within_root(root, ("..", "outside.txt"))
    assert caught.value.code in {"path_outside_repository", "path_traversal"}


def test_resolve_within_root_rejects_symlink_escape(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")

    make_directory_link(root / "linked", outside)

    with pytest.raises(AppError) as caught:
        resolve_within_root(root, ("linked", "secret.txt"))
    assert caught.value.code == "path_outside_repository"


def test_is_network_path_for_unc() -> None:
    assert is_network_path(Path("\\\\server\\share")) is True
    assert is_network_path(Path("C:\\local\\path")) is False
