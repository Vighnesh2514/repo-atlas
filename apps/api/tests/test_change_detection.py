"""Change planning tests: hash-based classification, renames and failure cases."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from app.indexer.change_detection import (
    ChangePlan,
    IndexedFile,
    ObservedFile,
    RenamedFile,
    hash_file,
    observe_file,
    plan_changes,
)
from app.indexer.chunks import hash_source


def indexed(path: str, content: bytes | None) -> IndexedFile:
    return IndexedFile(rel_path=path, content_hash=None if content is None else hash_source(content))


def observed(path: str, content: bytes | None) -> ObservedFile:
    return ObservedFile(rel_path=path, content_hash=None if content is None else hash_source(content))


def test_empty_repository_produces_empty_plan() -> None:
    assert plan_changes([], []) == ChangePlan()


def test_all_files_new_when_nothing_was_indexed() -> None:
    plan = plan_changes([], [observed("b.py", b"b"), observed("a.py", b"a")])

    assert plan.new == ("a.py", "b.py")
    assert plan.modified == plan.unchanged == plan.deleted == plan.renamed == ()


def test_all_files_unchanged_when_hashes_match() -> None:
    previous = [indexed("a.py", b"a"), indexed("b.py", b"b")]
    plan = plan_changes(previous, [observed("a.py", b"a"), observed("b.py", b"b")])

    assert plan.unchanged == ("a.py", "b.py")
    assert plan.new == plan.modified == plan.deleted == ()


def test_one_modified_file_is_detected() -> None:
    plan = plan_changes(
        [indexed("a.py", b"a"), indexed("b.py", b"b")],
        [observed("a.py", b"a"), observed("b.py", b"changed")],
    )

    assert plan.modified == ("b.py",)
    assert plan.unchanged == ("a.py",)


def test_multiple_modified_files_are_sorted() -> None:
    plan = plan_changes(
        [indexed("z.py", b"1"), indexed("a.py", b"2"), indexed("m.py", b"3")],
        [observed("z.py", b"x"), observed("a.py", b"y"), observed("m.py", b"3")],
    )

    assert plan.modified == ("a.py", "z.py")
    assert plan.unchanged == ("m.py",)


def test_new_file_alongside_existing_files() -> None:
    plan = plan_changes(
        [indexed("a.py", b"a")],
        [observed("a.py", b"a"), observed("added.py", b"new")],
    )

    assert plan.new == ("added.py",)
    assert plan.unchanged == ("a.py",)


def test_deleted_file_is_reported() -> None:
    plan = plan_changes(
        [indexed("a.py", b"a"), indexed("gone.py", b"g")],
        [observed("a.py", b"a")],
    )

    assert plan.deleted == ("gone.py",)
    assert plan.unchanged == ("a.py",)


def test_same_size_content_modification_is_detected(tmp_path: Path) -> None:
    target = tmp_path / "module.py"
    target.write_bytes(b"value = 1\n")
    previous = IndexedFile("module.py", hash_file(target))

    target.write_bytes(b"value = 2\n")
    plan = plan_changes([previous], [observe_file("module.py", target)])

    assert len(b"value = 1\n") == len(b"value = 2\n")
    assert plan.modified == ("module.py",)
    assert plan.unchanged == ()


def test_modification_with_restored_mtime_is_detected(tmp_path: Path) -> None:
    target = tmp_path / "module.py"
    target.write_bytes(b"value = 1\n")
    original_mtime = os.stat(target).st_mtime_ns
    previous = IndexedFile("module.py", hash_file(target))

    target.write_bytes(b"value = 2\n")
    os.utime(target, ns=(original_mtime, original_mtime))
    plan = plan_changes([previous], [observe_file("module.py", target)])

    assert os.stat(target).st_mtime_ns == original_mtime
    assert plan.modified == ("module.py",)


def test_touched_but_identical_file_is_unchanged(tmp_path: Path) -> None:
    target = tmp_path / "module.py"
    target.write_bytes(b"value = 1\n")
    previous = IndexedFile("module.py", hash_file(target))

    os.utime(target, ns=(1_000_000_000, 1_000_000_000))
    plan = plan_changes([previous], [observe_file("module.py", target)])

    assert plan.unchanged == ("module.py",)
    assert plan.modified == ()


def test_unsupported_file_is_compared_by_hash(tmp_path: Path) -> None:
    target = tmp_path / "notes.xyz"
    target.write_bytes(b"plain notes")
    previous = IndexedFile("notes.xyz", hash_file(target))

    unchanged_plan = plan_changes([previous], [observe_file("notes.xyz", target)])
    assert unchanged_plan.unchanged == ("notes.xyz",)

    target.write_bytes(b"edited notes")
    modified_plan = plan_changes([previous], [observe_file("notes.xyz", target)])
    assert modified_plan.modified == ("notes.xyz",)


def test_previous_record_without_hash_is_reprocessed() -> None:
    plan = plan_changes(
        [IndexedFile("skipped.bin", None)],
        [observed("skipped.bin", b"now readable")],
    )

    assert plan.modified == ("skipped.bin",)
    assert plan.unchanged == ()


def test_unreadable_file_is_not_deleted_or_unchanged(tmp_path: Path) -> None:
    directory_as_file = tmp_path / "locked.py"
    directory_as_file.mkdir()

    observed_file = observe_file("locked.py", directory_as_file)
    assert observed_file.content_hash is None

    plan = plan_changes([IndexedFile("locked.py", hash_source(b"old"))], [observed_file])

    assert plan.unreadable == ("locked.py",)
    assert plan.deleted == ()
    assert plan.unchanged == ()
    assert plan.modified == ()
    assert plan.new == ()


def test_missing_path_with_unreadable_observation_is_still_reported_unreadable() -> None:
    plan = plan_changes(
        [IndexedFile("a.py", hash_source(b"a"))],
        [ObservedFile("a.py", None)],
    )

    assert plan.unreadable == ("a.py",)
    assert plan.deleted == ()


def test_unambiguous_rename_is_paired() -> None:
    plan = plan_changes(
        [indexed("old/name.py", b"same body")],
        [observed("new/name.py", b"same body")],
    )

    assert plan.renamed == (
        RenamedFile("old/name.py", "new/name.py", hash_source(b"same body")),
    )
    assert plan.new == ()
    assert plan.deleted == ()


def test_rename_with_edits_is_not_paired() -> None:
    plan = plan_changes(
        [indexed("old.py", b"original body")],
        [observed("new.py", b"edited body")],
    )

    assert plan.renamed == ()
    assert plan.new == ("new.py",)
    assert plan.deleted == ("old.py",)


def test_duplicate_content_on_both_sides_is_ambiguous_and_not_paired() -> None:
    body = b"shared"
    plan = plan_changes(
        [indexed("a.py", body), indexed("b.py", body)],
        [observed("c.py", body)],
    )

    assert plan.renamed == ()
    assert plan.new == ("c.py",)
    assert plan.deleted == ("a.py", "b.py")
    assert plan.ambiguous_hashes == (hash_source(body),)


def test_copy_while_original_is_retained_is_not_a_rename() -> None:
    body = b"copied body"
    plan = plan_changes(
        [indexed("original.py", body), indexed("moved.py", body)],
        [observed("original.py", body), observed("copy.py", body)],
    )

    assert plan.renamed == ()
    assert plan.unchanged == ("original.py",)
    assert plan.new == ("copy.py",)
    assert plan.deleted == ("moved.py",)
    assert plan.ambiguous_hashes == (hash_source(body),)


def test_plan_is_independent_of_input_order() -> None:
    previous = [
        indexed("a.py", b"a"),
        indexed("b.py", b"b"),
        indexed("old.py", b"moved"),
        indexed("gone.py", b"gone"),
    ]
    current = [
        observed("b.py", b"changed"),
        observed("a.py", b"a"),
        observed("new.py", b"moved"),
        observed("fresh.py", b"fresh"),
    ]

    first = plan_changes(previous, current)
    second = plan_changes(list(reversed(previous)), list(reversed(current)))

    assert first == second
    assert plan_changes(previous, current) == first
    assert first.renamed == (RenamedFile("old.py", "new.py", hash_source(b"moved")),)
    assert first.modified == ("b.py",)
    assert first.new == ("fresh.py",)
    assert first.deleted == ("gone.py",)


def test_duplicate_observed_paths_are_rejected() -> None:
    with pytest.raises(ValueError, match="Duplicate observed path: a.py"):
        plan_changes([], [observed("a.py", b"1"), observed("a.py", b"2")])


def test_duplicate_previous_paths_are_rejected() -> None:
    with pytest.raises(ValueError, match="Duplicate previous path: a.py"):
        plan_changes([indexed("a.py", b"1"), indexed("a.py", b"2")], [])


def test_hash_file_matches_hash_source_across_chunk_boundaries(tmp_path: Path) -> None:
    payload = b"x" * (2 * (1 << 20) + 17)
    target = tmp_path / "large.bin"
    target.write_bytes(payload)

    assert hash_file(target) == hash_source(payload)


def test_observe_file_returns_hash_for_empty_file(tmp_path: Path) -> None:
    target = tmp_path / "empty.py"
    target.write_bytes(b"")

    assert observe_file("empty.py", target).content_hash == hash_source(b"")
