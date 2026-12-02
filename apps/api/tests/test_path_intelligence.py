"""Path-based intelligence: staged files produce symbols and edges without main-database ids."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.errors import AppError
from app.core.paths import canonical_relative_path
from app.indexer.intelligence import IdImportTargets, PathImportTargets, run_intelligence
from app.indexer.staging import staging_database

REPO_ID = 1


def write_repo(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))


def stage_files(staged: sqlite3.Connection, root: Path, files: dict[str, str]) -> None:
    for rel in files:
        name = rel.rsplit("/", 1)[-1]
        directory = rel.rsplit("/", 1)[0] if "/" in rel else ""
        suffix = Path(name).suffix.lower()
        language = {".ts": "typescript", ".py": "python"}.get(suffix)
        staged.execute(
            """
            INSERT INTO files (repo_id, rel_path, dir_path, name, ext, language,
                               size_bytes, mtime_ns, parse_status)
            VALUES (?, ?, ?, ?, ?, ?, ?, 0, 'pending')
            """,
            (REPO_ID, rel, directory, name, suffix, language, (root / rel).stat().st_size),
        )
    staged.commit()


def file_ids(staged: sqlite3.Connection) -> dict[str, int]:
    return {
        str(row["rel_path"]): int(row["id"])
        for row in staged.execute("SELECT id, rel_path FROM files WHERE repo_id = ?", (REPO_ID,))
    }


def symbols_with_parents(staged: sqlite3.Connection, rel_path: str) -> set[tuple[str, str | None]]:
    rows = staged.execute(
        """
        SELECT s.qualname, p.qualname AS parent
        FROM symbols s
        JOIN files f ON f.id = s.file_id
        LEFT JOIN symbols p ON p.id = s.parent_symbol_id
        WHERE f.rel_path = ?
        """,
        (rel_path,),
    ).fetchall()
    return {(str(row["qualname"]), row["parent"]) for row in rows}


def edge_rows(staged: sqlite3.Connection) -> list[sqlite3.Row]:
    has_reference = staged.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'staged_edge_reference'"
    ).fetchone()
    if has_reference is None:
        return staged.execute(
            """
            SELECT e.id, e.repo_id, e.src_file_id, e.dst_file_id, e.kind, e.target_specifier,
                   e.target_kind, e.resolution, e.reason, e.line, e.col, e.status,
                   e.imported_name, NULL AS src_path, NULL AS target_path
            FROM edges e ORDER BY e.id
            """
        ).fetchall()
    return staged.execute(
        """
        SELECT e.id, e.repo_id, e.src_file_id, e.dst_file_id, e.kind, e.target_specifier,
               e.target_kind, e.resolution, e.reason, e.line, e.col, e.status,
               e.imported_name, r.src_path, r.target_path
        FROM edges e
        LEFT JOIN staged_edge_reference r ON r.edge_id = e.id
        ORDER BY e.id
        """
    ).fetchall()


TS_FIXTURE = {
    "src/a.ts": 'import { helper } from "./b";\nimport { missing } from "./nowhere";\n'
    'import express from "express";\nexport const a = helper;\n',
    "src/b.ts": "export function helper() { return 1; }\n",
}

PY_FIXTURE = {
    "pkg/models.py": (
        "class Alpha:\n    def run(self):\n        return 1\n\n"
        "class Beta:\n    def run(self):\n        return 2\n\n"
        "def run():\n    return 3\n"
    ),
}


def test_staged_import_resolves_by_path_without_main_ids(
    tmp_path: Path, settings: Settings
) -> None:
    root = tmp_path / "repo"
    write_repo(root, TS_FIXTURE)
    known = list(TS_FIXTURE)

    with staging_database(settings, REPO_ID, run_id=1) as staged:
        stage_files(staged, root, TS_FIXTURE)
        run_intelligence(
            staged, REPO_ID, root, 1, settings, targets=PathImportTargets(known)
        )

        resolved = [
            row for row in edge_rows(staged) if row["target_specifier"] == "./b"
        ]
        assert len(resolved) == 1
        edge = resolved[0]
        assert edge["src_path"] == "src/a.ts"
        assert edge["target_path"] == "src/b.ts"
        assert edge["status"] == "resolved"
        assert edge["dst_file_id"] is None
        assert edge["src_file_id"] == file_ids(staged)["src/a.ts"]


def test_unresolved_and_external_imports_keep_their_status(
    tmp_path: Path, settings: Settings
) -> None:
    root = tmp_path / "repo"
    write_repo(root, TS_FIXTURE)

    with staging_database(settings, REPO_ID, run_id=2) as staged:
        stage_files(staged, root, TS_FIXTURE)
        run_intelligence(
            staged, REPO_ID, root, 2, settings, targets=PathImportTargets(list(TS_FIXTURE))
        )

        missing = next(row for row in edge_rows(staged) if row["target_specifier"] == "./nowhere")
        assert missing["status"] == "unresolved"
        assert missing["target_path"] is None
        assert missing["dst_file_id"] is None

        external = next(row for row in edge_rows(staged) if row["target_specifier"] == "express")
        assert external["status"] == "external"
        assert external["target_kind"] == "package"
        assert external["target_path"] is None
        assert external["dst_file_id"] is None


def test_parent_child_symbols_map_to_their_own_class(tmp_path: Path, settings: Settings) -> None:
    root = tmp_path / "repo"
    write_repo(root, PY_FIXTURE)

    with staging_database(settings, REPO_ID, run_id=3) as staged:
        stage_files(staged, root, PY_FIXTURE)
        run_intelligence(
            staged, REPO_ID, root, 3, settings, targets=PathImportTargets(list(PY_FIXTURE))
        )

        pairs = symbols_with_parents(staged, "pkg/models.py")

    assert ("Alpha.run", "Alpha") in pairs
    assert ("Beta.run", "Beta") in pairs
    assert ("Alpha", None) in pairs
    assert ("Beta", None) in pairs
    assert ("run", None) in pairs
    assert ("Alpha.run", "Beta") not in pairs
    assert ("Beta.run", "Alpha") not in pairs


def test_duplicate_symbol_names_do_not_map_to_the_wrong_parent(
    tmp_path: Path, settings: Settings
) -> None:
    root = tmp_path / "repo"
    write_repo(root, PY_FIXTURE)

    with staging_database(settings, REPO_ID, run_id=4) as staged:
        stage_files(staged, root, PY_FIXTURE)
        run_intelligence(
            staged, REPO_ID, root, 4, settings, targets=PathImportTargets(list(PY_FIXTURE))
        )
        rows = staged.execute(
            """
            SELECT s.name, s.start_line, p.name AS parent_name, p.start_line AS parent_line
            FROM symbols s
            LEFT JOIN symbols p ON p.id = s.parent_symbol_id
            WHERE s.name = 'run'
            ORDER BY s.start_line
            """
        ).fetchall()

    assert [(row["parent_name"], row["parent_line"]) for row in rows] == [
        ("Alpha", 1),
        ("Beta", 5),
        (None, None),
    ]


def test_staged_symbols_are_deterministic_across_runs(tmp_path: Path, settings: Settings) -> None:
    root = tmp_path / "repo"
    write_repo(root, PY_FIXTURE)

    snapshots = []
    for run_id in (5, 6):
        with staging_database(settings, REPO_ID, run_id=run_id) as staged:
            stage_files(staged, root, PY_FIXTURE)
            run_intelligence(
                staged, REPO_ID, root, run_id, settings, targets=PathImportTargets(list(PY_FIXTURE))
            )
            snapshots.append(
                staged.execute(
                    """
                    SELECT s.qualname, s.kind, s.start_line, s.end_line,
                           p.qualname AS parent
                    FROM symbols s LEFT JOIN symbols p ON p.id = s.parent_symbol_id
                    ORDER BY s.start_line, s.qualname
                    """
                ).fetchall()
            )

    assert [tuple(row) for row in snapshots[0]] == [tuple(row) for row in snapshots[1]]


def test_id_and_path_modes_produce_the_same_resolution(tmp_path: Path, settings: Settings) -> None:
    root = tmp_path / "repo"
    write_repo(root, TS_FIXTURE)

    def normalized(staged: sqlite3.Connection, mode: str) -> list[tuple[object, ...]]:
        ids = file_ids(staged)
        path_of = {file_id: rel for rel, file_id in ids.items()}
        out = []
        for row in edge_rows(staged):
            src = path_of[int(row["src_file_id"])]
            if mode == "id":
                dst = path_of.get(int(row["dst_file_id"])) if row["dst_file_id"] is not None else None
            else:
                dst = row["target_path"]
            out.append(
                (
                    src,
                    dst,
                    row["target_specifier"],
                    row["kind"],
                    row["target_kind"],
                    row["resolution"],
                    row["reason"],
                    row["line"],
                    row["col"],
                    row["status"],
                )
            )
        return out

    with staging_database(settings, REPO_ID, run_id=7) as id_mode:
        stage_files(id_mode, root, TS_FIXTURE)
        run_intelligence(id_mode, REPO_ID, root, 7, settings)
        id_result = normalized(id_mode, "id")

    with staging_database(settings, REPO_ID, run_id=8) as path_mode:
        stage_files(path_mode, root, TS_FIXTURE)
        run_intelligence(
            path_mode, REPO_ID, root, 8, settings, targets=PathImportTargets(list(TS_FIXTURE))
        )
        path_result = normalized(path_mode, "path")

    assert id_result == path_result
    assert any(item[1] == "src/b.ts" for item in id_result)


@pytest.mark.parametrize(
    "raw",
    ["/etc/passwd", "C:/Windows/win.ini", "C:\\Windows\\win.ini", "../outside.ts", "src/../../x.ts", "a\x00b.ts"],
)
def test_absolute_and_traversal_paths_are_rejected(raw: str) -> None:
    with pytest.raises(AppError):
        PathImportTargets([raw])


def test_paths_are_canonicalised_consistently() -> None:
    assert canonical_relative_path("src\\a.ts") == "src/a.ts"
    assert canonical_relative_path("./src//a.ts") == "src/a.ts"
    assert canonical_relative_path("src/./a.ts") == "src/a.ts"

    targets = PathImportTargets(["src/a.ts"])
    assert targets.contains("src/a.ts")
    assert not targets.contains("src/./a.ts")


def test_colliding_paths_after_normalisation_are_rejected() -> None:
    with pytest.raises(ValueError, match="not unique"):
        PathImportTargets(["src/a.ts", "src/./a.ts"])


def test_staged_file_outside_the_known_paths_is_refused(
    tmp_path: Path, settings: Settings
) -> None:
    root = tmp_path / "repo"
    write_repo(root, TS_FIXTURE)

    with staging_database(settings, REPO_ID, run_id=9) as staged:
        stage_files(staged, root, TS_FIXTURE)
        with pytest.raises(ValueError, match="not in the repository path index"):
            run_intelligence(
                staged, REPO_ID, root, 9, settings, targets=PathImportTargets(["src/a.ts"])
            )


def test_traversal_in_an_import_specifier_stays_unresolved(
    tmp_path: Path, settings: Settings
) -> None:
    root = tmp_path / "repo"
    files = {"src/a.ts": 'import { secret } from "../../../etc/passwd";\nexport const a = secret;\n'}
    write_repo(root, files)

    with staging_database(settings, REPO_ID, run_id=10) as staged:
        stage_files(staged, root, files)
        run_intelligence(
            staged, REPO_ID, root, 10, settings, targets=PathImportTargets(list(files))
        )
        edge = edge_rows(staged)[0]

    assert edge["status"] != "resolved"
    assert edge["target_path"] is None
    assert edge["dst_file_id"] is None


def test_two_repositories_cannot_cross_reference(tmp_path: Path, settings: Settings) -> None:
    repo_one = tmp_path / "one"
    repo_two = tmp_path / "two"
    write_repo(repo_one, {"src/a.ts": 'import { x } from "./shared";\nexport const a = x;\n'})
    write_repo(repo_two, {"src/shared.ts": "export const x = 1;\n"})

    with staging_database(settings, REPO_ID, run_id=11) as staged:
        stage_files(staged, repo_one, {"src/a.ts": ""})
        run_intelligence(
            staged, REPO_ID, repo_one, 11, settings, targets=PathImportTargets(["src/a.ts"])
        )
        edge = edge_rows(staged)[0]

    assert edge["status"] == "unresolved"
    assert edge["target_path"] is None
    assert int(edge["repo_id"]) == REPO_ID
    assert not PathImportTargets(["src/a.ts"]).contains("src/shared.ts")


def test_id_based_import_targets_remain_available(tmp_path: Path, settings: Settings) -> None:
    root = tmp_path / "repo"
    write_repo(root, TS_FIXTURE)

    with staging_database(settings, REPO_ID, run_id=12) as staged:
        stage_files(staged, root, TS_FIXTURE)
        ids = file_ids(staged)
        targets = IdImportTargets(ids)
        assert targets.contains("src/b.ts")
        run_intelligence(staged, REPO_ID, root, 12, settings, targets=targets)
        resolved = next(row for row in edge_rows(staged) if row["target_specifier"] == "./b")

    assert resolved["dst_file_id"] == ids["src/b.ts"]
    assert resolved["target_path"] is None
