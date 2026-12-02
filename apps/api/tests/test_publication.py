"""Atomic publication: staging in, one transaction out, real database assertions."""

from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import pytest

from app.analysis.resolver import ImportResolver
from app.core.config import Settings
from app.db.connection import apply_migrations, connect
from app.indexer import publication as publication_module
from app.indexer.intelligence import PathImportTargets, run_intelligence
from app.indexer.publication import (
    GenerationConflict,
    PublicationError,
    RepositoryMissing,
    mark_scan_failed,
    publish,
)
from app.indexer.staging import stage_import_edges, staging_database, staging_path
from app.parsers.engine import parse_source
from app.parsers.base import ParsedImport

LANGUAGES = {".ts": "typescript", ".tsx": "typescript", ".py": "python"}


# --------------------------------------------------------------------------- setup


def open_main(settings: Settings) -> sqlite3.Connection:
    connection = connect(settings.database_path)
    apply_migrations(connection, settings.migrations_dir)
    return connection


def add_repo(main: sqlite3.Connection, name: str) -> int:
    cursor = main.execute(
        "INSERT INTO repos (name, root_path) VALUES (?, ?)", (name, f"C:/repos/{name}")
    )
    main.commit()
    return int(cursor.lastrowid)


def add_run(main: sqlite3.Connection, repo_id: int, status: str = "running") -> int:
    cursor = main.execute(
        "INSERT INTO index_runs (repo_id, status, trigger) VALUES (?, ?, 'manual')",
        (repo_id, status),
    )
    main.commit()
    return int(cursor.lastrowid)


def write_files(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))


def stage_file_row(staged: sqlite3.Connection, repo_id: int, root: Path, rel: str) -> None:
    path = root / rel
    name = Path(rel).name
    parent = str(Path(rel).parent).replace("\\", "/")
    dir_path = "" if parent == "." else parent
    suffix = Path(rel).suffix.lower()
    language = LANGUAGES.get(suffix)
    status = "pending" if language else "skipped"
    skip_reason = None if language else "unsupported"
    staged.execute(
        """
        INSERT INTO files (
            repo_id, rel_path, dir_path, name, ext, language, size_bytes, mtime_ns,
            parse_status, skip_reason
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?)
        """,
        (repo_id, rel, dir_path, name, suffix, language, path.stat().st_size, status, skip_reason),
    )


def stage_directories(staged: sqlite3.Connection, repo_id: int, rel_dirs: list[str]) -> None:
    for rel in rel_dirs:
        parent = rel.rpartition("/")[0]
        name = rel.rsplit("/", 1)[-1] if rel else "root"
        depth = 0 if not rel else rel.count("/") + 1
        staged.execute(
            "INSERT INTO directories (repo_id, rel_path, parent_path, name, depth) VALUES (?, ?, ?, ?, ?)",
            (repo_id, rel, parent if rel else "", name, depth),
        )


def stage(
    staged: sqlite3.Connection,
    settings: Settings,
    repo_id: int,
    run_id: int,
    root: Path,
    *,
    files: dict[str, str],
    known_paths: list[str],
) -> None:
    for rel in files:
        stage_file_row(staged, repo_id, root, rel)
    staged.commit()
    if files:
        run_intelligence(
            staged,
            repo_id,
            root,
            run_id,
            settings,
            targets=PathImportTargets(known_paths),
        )
        staged.commit()


def stage_importer(
    staged: sqlite3.Connection, root: Path, rel_path: str, known_paths: list[str], repo_id: int
) -> None:
    """Stage the import edges of an unchanged file from its real source."""
    language = LANGUAGES[Path(rel_path).suffix.lower()]
    result = parse_source(language, (root / rel_path).read_bytes())
    stage_import_edges(
        staged,
        repo_id=repo_id,
        rel_path=rel_path,
        language=language,
        imports=result.imports,
        resolver=ImportResolver(root, known_paths),
        known_paths=known_paths,
    )


def aggregate_row(main: sqlite3.Connection, repo_id: int) -> sqlite3.Row:
    return main.execute(
        """
        SELECT file_count, directory_count, supported_file_count, total_size_bytes,
               symbol_count, import_count, dependency_count, index_generation, status
        FROM repos WHERE id = ?
        """,
        (repo_id,),
    ).fetchone()


def computed_aggregates(main: sqlite3.Connection, repo_id: int) -> dict[str, int]:
    files = main.execute(
        """
        SELECT COUNT(*) AS files,
               COALESCE(SUM(size_bytes), 0) AS bytes,
               COALESCE(SUM(CASE WHEN language IS NOT NULL THEN 1 ELSE 0 END), 0) AS supported
        FROM files WHERE repo_id = ?
        """,
        (repo_id,),
    ).fetchone()
    directories = main.execute(
        "SELECT COUNT(*) FROM directories WHERE repo_id = ? AND rel_path <> ''", (repo_id,)
    ).fetchone()[0]
    symbols = main.execute("SELECT COUNT(*) FROM symbols WHERE repo_id = ?", (repo_id,)).fetchone()[0]
    imports = main.execute(
        "SELECT COUNT(*) FROM edges WHERE repo_id = ? AND kind IN ('imports','re_exports')",
        (repo_id,),
    ).fetchone()[0]
    dependencies = main.execute(
        """
        SELECT COUNT(DISTINCT dst_file_id) FROM edges
        WHERE repo_id = ? AND status = 'resolved' AND dst_file_id IS NOT NULL
        """,
        (repo_id,),
    ).fetchone()[0]
    return {
        "files": int(files["files"]),
        "bytes": int(files["bytes"]),
        "supported": int(files["supported"]),
        "directories": int(directories),
        "symbols": int(symbols),
        "imports": int(imports),
        "dependencies": int(dependencies),
    }


def file_map(main: sqlite3.Connection, repo_id: int) -> dict[str, int]:
    return {
        str(row["rel_path"]): int(row["id"])
        for row in main.execute("SELECT id, rel_path FROM files WHERE repo_id = ?", (repo_id,))
    }


def symbol_rows(main: sqlite3.Connection, repo_id: int, rel_path: str) -> list[sqlite3.Row]:
    return main.execute(
        """
        SELECT s.* FROM symbols s JOIN files f ON f.id = s.file_id
        WHERE f.repo_id = ? AND f.rel_path = ? ORDER BY s.start_line, s.qualname
        """,
        (repo_id, rel_path),
    ).fetchall()


def edge_rows(main: sqlite3.Connection, repo_id: int, rel_path: str) -> list[sqlite3.Row]:
    return main.execute(
        """
        SELECT e.* FROM edges e JOIN files f ON f.id = e.src_file_id
        WHERE f.repo_id = ? AND f.rel_path = ? ORDER BY e.line, e.col
        """,
        (repo_id, rel_path),
    ).fetchall()


def assert_integrity(main: sqlite3.Connection) -> None:
    assert main.execute("PRAGMA foreign_key_check").fetchall() == []
    main.execute("INSERT INTO code_chunks_fts(code_chunks_fts) VALUES('integrity-check')")
    checks = {
        "symbols": "SELECT COUNT(*) FROM symbols WHERE file_id NOT IN (SELECT id FROM files)",
        "chunks": "SELECT COUNT(*) FROM code_chunks WHERE file_id NOT IN (SELECT id FROM files)",
        "edges_src": "SELECT COUNT(*) FROM edges WHERE src_file_id NOT IN (SELECT id FROM files)",
        "edges_dst": (
            "SELECT COUNT(*) FROM edges WHERE dst_file_id IS NOT NULL "
            "AND dst_file_id NOT IN (SELECT id FROM files)"
        ),
        "parents": (
            "SELECT COUNT(*) FROM symbols WHERE parent_symbol_id IS NOT NULL "
            "AND parent_symbol_id NOT IN (SELECT id FROM symbols)"
        ),
        "fts": "SELECT (SELECT COUNT(*) FROM code_chunks_fts) - (SELECT COUNT(*) FROM code_chunks)",
    }
    for label, sql in checks.items():
        assert int(main.execute(sql).fetchone()[0]) == 0, label


TS_INITIAL = {
    "src/a.ts": 'import { helper } from "./b";\nexport const a = helper;\n',
    "src/b.ts": "export function helper() { return 1; }\n",
    "README.md": "# repo\n",
}

PY_INITIAL = {
    "pkg/models.py": (
        "class Alpha:\n    def run(self):\n        return 1\n\n"
        "class Beta:\n    def run(self):\n        return 2\n"
    ),
}


@pytest.fixture
def main(settings: Settings):
    connection = open_main(settings)
    try:
        yield connection
    finally:
        connection.close()


# --------------------------------------------------------------------------- tests


def test_initial_publication_is_complete_and_consistent(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    repo_id = add_repo(main, "initial")
    run_id = add_run(main, repo_id)

    with staging_database(settings, repo_id, run_id) as staged:
        stage(staged, settings, repo_id, run_id, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        result = publish(
            main, staging_path(settings, repo_id, run_id), repo_id=repo_id,
            run_id=run_id, baseline_generation=0,
        )

    assert result.generation == 1
    assert result.files_new == 3 and result.files_modified == 0
    repo = aggregate_row(main, repo_id)
    expected = computed_aggregates(main, repo_id)
    assert repo["status"] == "ready"
    assert repo["index_generation"] == 1
    assert repo["file_count"] == expected["files"] == 3
    assert repo["directory_count"] == expected["directories"] == 1
    assert repo["symbol_count"] == expected["symbols"]
    assert repo["import_count"] == expected["imports"]
    assert repo["total_size_bytes"] == expected["bytes"]
    run = main.execute("SELECT status, files_indexed FROM index_runs WHERE id = ?", (run_id,)).fetchone()
    assert run["status"] == "completed" and run["files_indexed"] == 3
    assert_integrity(main)


def test_unchanged_publication_keeps_rows_and_bumps_generation(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    repo_id = add_repo(main, "unchanged")
    first = add_run(main, repo_id)
    with staging_database(settings, repo_id, first) as staged:
        stage(staged, settings, repo_id, first, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, first), repo_id=repo_id, run_id=first, baseline_generation=0)
    before_files = file_map(main, repo_id)
    before_symbols = main.execute("SELECT COUNT(*) FROM symbols WHERE repo_id = ?", (repo_id,)).fetchone()[0]

    second = add_run(main, repo_id)
    with staging_database(settings, repo_id, second) as staged:
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        result = publish(
            main, staging_path(settings, repo_id, second), repo_id=repo_id,
            run_id=second, baseline_generation=1,
        )

    assert result.files_new == 0 and result.files_modified == 0 and result.files_deleted == 0
    assert file_map(main, repo_id) == before_files
    assert main.execute("SELECT COUNT(*) FROM symbols WHERE repo_id = ?", (repo_id,)).fetchone()[0] == before_symbols
    assert aggregate_row(main, repo_id)["index_generation"] == 2
    assert_integrity(main)


def test_modified_file_keeps_its_id_and_replaces_its_symbols(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    repo_id = add_repo(main, "modified")
    first = add_run(main, repo_id)
    with staging_database(settings, repo_id, first) as staged:
        stage(staged, settings, repo_id, first, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, first), repo_id=repo_id, run_id=first, baseline_generation=0)
    before = file_map(main, repo_id)
    a_symbols_before = [row["id"] for row in symbol_rows(main, repo_id, "src/a.ts")]

    changed = {"src/b.ts": "export function helper() { return 2; }\nexport const extra = 3;\n"}
    write_files(root, changed)
    second = add_run(main, repo_id)
    with staging_database(settings, repo_id, second) as staged:
        stage(staged, settings, repo_id, second, root, files=changed, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        result = publish(
            main, staging_path(settings, repo_id, second), repo_id=repo_id,
            run_id=second, baseline_generation=1,
        )

    after = file_map(main, repo_id)
    assert result.files_modified == 1 and result.files_new == 0
    assert after["src/b.ts"] == before["src/b.ts"]
    assert [row["name"] for row in symbol_rows(main, repo_id, "src/b.ts")] == ["helper", "extra"]
    assert [row["id"] for row in symbol_rows(main, repo_id, "src/a.ts")] == a_symbols_before
    assert_integrity(main)


def test_new_and_deleted_files_are_applied_together(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    repo_id = add_repo(main, "new-delete")
    first = add_run(main, repo_id)
    with staging_database(settings, repo_id, first) as staged:
        stage(staged, settings, repo_id, first, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src", "lib"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, first), repo_id=repo_id, run_id=first, baseline_generation=0)
    before = file_map(main, repo_id)

    (root / "README.md").unlink()
    write_files(root, {"src/c.ts": "export const c = 1;\n"})
    second = add_run(main, repo_id)
    with staging_database(settings, repo_id, second) as staged:
        stage(staged, settings, repo_id, second, root, files={"src/c.ts": "export const c = 1;\n"}, known_paths=["src/a.ts", "src/b.ts", "src/c.ts"])
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        result = publish(
            main, staging_path(settings, repo_id, second), repo_id=repo_id,
            run_id=second, baseline_generation=1, deleted_paths=["README.md"],
        )

    after = file_map(main, repo_id)
    assert result.files_new == 1 and result.files_deleted == 1
    assert "README.md" not in after
    assert after["src/a.ts"] == before["src/a.ts"]
    assert "src/c.ts" in after
    assert main.execute(
        "SELECT COUNT(*) FROM code_chunks WHERE file_id = ?", (before["README.md"],)
    ).fetchone()[0] == 0
    assert aggregate_row(main, repo_id)["file_count"] == 3
    assert_integrity(main)


def test_parent_child_symbols_survive_publication(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, PY_INITIAL)
    repo_id = add_repo(main, "parents")
    run_id = add_run(main, repo_id)
    with staging_database(settings, repo_id, run_id) as staged:
        stage(staged, settings, repo_id, run_id, root, files=PY_INITIAL, known_paths=list(PY_INITIAL))
        stage_directories(staged, repo_id, ["", "pkg"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, run_id), repo_id=repo_id, run_id=run_id, baseline_generation=0)

    rows = main.execute(
        """
        SELECT s.qualname, p.qualname AS parent
        FROM symbols s LEFT JOIN symbols p ON p.id = s.parent_symbol_id
        WHERE s.repo_id = ? ORDER BY s.start_line
        """,
        (repo_id,),
    ).fetchall()
    pairs = {(row["qualname"], row["parent"]) for row in rows}
    assert ("Alpha.run", "Alpha") in pairs
    assert ("Beta.run", "Beta") in pairs
    assert ("Alpha.run", "Beta") not in pairs


def test_cross_file_edge_uses_main_database_ids(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    repo_id = add_repo(main, "edges")
    run_id = add_run(main, repo_id)
    with staging_database(settings, repo_id, run_id) as staged:
        stage(staged, settings, repo_id, run_id, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, run_id), repo_id=repo_id, run_id=run_id, baseline_generation=0)

    ids = file_map(main, repo_id)
    edges = edge_rows(main, repo_id, "src/a.ts")
    assert len(edges) == 1
    assert int(edges[0]["src_file_id"]) == ids["src/a.ts"]
    assert int(edges[0]["dst_file_id"]) == ids["src/b.ts"]
    assert edges[0]["status"] == "resolved"


def test_unchanged_importer_is_reresolved_against_a_new_file(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    files = {
        "src/a.ts": 'import { target } from "./target";\nexport const a = target;\n',
        "src/b.ts": "export const b = 1;\n",
    }
    write_files(root, files)
    repo_id = add_repo(main, "reresolve")
    first = add_run(main, repo_id)
    with staging_database(settings, repo_id, first) as staged:
        stage(staged, settings, repo_id, first, root, files=files, known_paths=list(files))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, first), repo_id=repo_id, run_id=first, baseline_generation=0)
    before_ids = file_map(main, repo_id)
    assert edge_rows(main, repo_id, "src/a.ts")[0]["status"] == "unresolved"

    added = {"src/target.ts": "export const target = 1;\n"}
    write_files(root, added)
    known = ["src/a.ts", "src/b.ts", "src/target.ts"]
    second = add_run(main, repo_id)
    with staging_database(settings, repo_id, second) as staged:
        stage(staged, settings, repo_id, second, root, files=added, known_paths=known)
        stage_directories(staged, repo_id, ["", "src"])
        stage_importer(staged, root, "src/a.ts", known, repo_id)
        staged.commit()
        publish(main, staging_path(settings, repo_id, second), repo_id=repo_id, run_id=second, baseline_generation=1)

    after_ids = file_map(main, repo_id)
    assert after_ids["src/a.ts"] == before_ids["src/a.ts"]
    edges = edge_rows(main, repo_id, "src/a.ts")
    assert len(edges) == 1
    assert edges[0]["status"] == "resolved"
    assert int(edges[0]["dst_file_id"]) == after_ids["src/target.ts"]
    assert int(edges[0]["src_file_id"]) == after_ids["src/a.ts"]
    assert_integrity(main)


def test_directory_metadata_is_replaced(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    repo_id = add_repo(main, "dirs")
    first = add_run(main, repo_id)
    with staging_database(settings, repo_id, first) as staged:
        stage(staged, settings, repo_id, first, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src", "lib"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, first), repo_id=repo_id, run_id=first, baseline_generation=0)
    assert {row["rel_path"] for row in main.execute("SELECT rel_path FROM directories WHERE repo_id = ?", (repo_id,))} == {"", "src", "lib"}

    second = add_run(main, repo_id)
    with staging_database(settings, repo_id, second) as staged:
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, second), repo_id=repo_id, run_id=second, baseline_generation=1)

    directories = {
        row["rel_path"]: row for row in main.execute("SELECT * FROM directories WHERE repo_id = ?", (repo_id,))
    }
    assert set(directories) == {"", "src"}
    assert int(directories["src"]["file_count"]) == 2
    assert int(directories[""]["child_dir_count"]) == 1
    assert aggregate_row(main, repo_id)["directory_count"] == 1


def test_aggregates_match_published_rows(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, {**TS_INITIAL, **PY_INITIAL})
    repo_id = add_repo(main, "aggregates")
    run_id = add_run(main, repo_id)
    with staging_database(settings, repo_id, run_id) as staged:
        stage(staged, settings, repo_id, run_id, root, files={**TS_INITIAL, **PY_INITIAL}, known_paths=list({**TS_INITIAL, **PY_INITIAL}))
        stage_directories(staged, repo_id, ["", "src", "pkg"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, run_id), repo_id=repo_id, run_id=run_id, baseline_generation=0)

    repo = aggregate_row(main, repo_id)
    expected = computed_aggregates(main, repo_id)
    assert repo["file_count"] == expected["files"]
    assert repo["supported_file_count"] == expected["supported"]
    assert repo["total_size_bytes"] == expected["bytes"]
    assert repo["directory_count"] == expected["directories"]
    assert repo["symbol_count"] == expected["symbols"]
    assert repo["import_count"] == expected["imports"]
    assert repo["dependency_count"] == expected["dependencies"]
    assert expected["dependencies"] >= 1


def test_fts_tracks_publication(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    repo_id = add_repo(main, "fts")
    first = add_run(main, repo_id)
    with staging_database(settings, repo_id, first) as staged:
        stage(staged, settings, repo_id, first, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, first), repo_id=repo_id, run_id=first, baseline_generation=0)

    def fts_count(term: str) -> int:
        return main.execute(
            "SELECT COUNT(*) FROM code_chunks_fts WHERE code_chunks_fts MATCH ?", (term,)
        ).fetchone()[0]

    assert fts_count("helper") >= 1
    assert main.execute("SELECT COUNT(*) FROM code_chunks_fts").fetchone()[0] == main.execute(
        "SELECT COUNT(*) FROM code_chunks"
    ).fetchone()[0]

    changed = {"src/b.ts": "export function renamedHelper() { return 1; }\n"}
    write_files(root, changed)
    second = add_run(main, repo_id)
    with staging_database(settings, repo_id, second) as staged:
        stage(staged, settings, repo_id, second, root, files=changed, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, second), repo_id=repo_id, run_id=second, baseline_generation=1)

    assert fts_count("renamedHelper") >= 1
    assert_integrity(main)


def test_failure_before_publication_leaves_snapshot_untouched(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    repo_id = add_repo(main, "fail-before")
    first = add_run(main, repo_id)
    with staging_database(settings, repo_id, first) as staged:
        stage(staged, settings, repo_id, first, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, first), repo_id=repo_id, run_id=first, baseline_generation=0)
    before = aggregate_row(main, repo_id)
    before_files = file_map(main, repo_id)

    second = add_run(main, repo_id)
    with staging_database(settings, repo_id, second) as staged:
        stage(staged, settings, repo_id, second, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        path = staging_path(settings, repo_id, second)
        with pytest.raises(PublicationError, match="also marked deleted"):
            publish(
                main, staging_path(settings, repo_id, second), repo_id=repo_id,
                run_id=second, baseline_generation=1, deleted_paths=["src/a.ts"],
            )
        assert path.exists()

    assert aggregate_row(main, repo_id) == before
    assert file_map(main, repo_id) == before_files


def test_failure_during_publication_rolls_everything_back(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    repo_id = add_repo(main, "fail-during")
    first = add_run(main, repo_id)
    with staging_database(settings, repo_id, first) as staged:
        stage(staged, settings, repo_id, first, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, first), repo_id=repo_id, run_id=first, baseline_generation=0)
    before_repo = tuple(aggregate_row(main, repo_id))
    before_files = file_map(main, repo_id)
    before_symbols = main.execute("SELECT COUNT(*) FROM symbols WHERE repo_id = ?", (repo_id,)).fetchone()[0]
    before_chunks = main.execute("SELECT COUNT(*) FROM code_chunks WHERE repo_id = ?", (repo_id,)).fetchone()[0]

    changed = {"src/b.ts": "export function changed() { return 9; }\n"}
    write_files(root, changed)
    second = add_run(main, repo_id)

    def boom(*args, **kwargs):
        raise RuntimeError("injected failure inside the publication transaction")

    monkeypatch.setattr(publication_module, "_insert_edges", boom)
    with staging_database(settings, repo_id, second) as staged:
        stage(staged, settings, repo_id, second, root, files=changed, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        with pytest.raises(RuntimeError, match="injected failure"):
            publish(
                main, staging_path(settings, repo_id, second), repo_id=repo_id,
                run_id=second, baseline_generation=1,
            )

    assert tuple(aggregate_row(main, repo_id)) == before_repo
    assert file_map(main, repo_id) == before_files
    assert main.execute("SELECT COUNT(*) FROM symbols WHERE repo_id = ?", (repo_id,)).fetchone()[0] == before_symbols
    assert main.execute("SELECT COUNT(*) FROM code_chunks WHERE repo_id = ?", (repo_id,)).fetchone()[0] == before_chunks
    assert main.execute("SELECT status FROM index_runs WHERE id = ?", (second,)).fetchone()[0] == "running"
    assert_integrity(main)


def test_generation_conflict_refuses_to_publish(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    repo_id = add_repo(main, "conflict")
    run_id = add_run(main, repo_id)

    with staging_database(settings, repo_id, run_id) as staged:
        stage(staged, settings, repo_id, run_id, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        with pytest.raises(GenerationConflict):
            publish(
                main, staging_path(settings, repo_id, run_id), repo_id=repo_id,
                run_id=run_id, baseline_generation=7,
            )

    assert file_map(main, repo_id) == {}
    assert aggregate_row(main, repo_id)["index_generation"] == 0


def test_missing_repository_is_reported_without_retry(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    with staging_database(settings, 999, 1) as staged:
        stage(staged, settings, 999, 1, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
        staged.commit()
        with pytest.raises(RepositoryMissing):
            publish(
                main, staging_path(settings, 999, 1), repo_id=999,
                run_id=1, baseline_generation=0, max_attempts=1,
            )


def test_busy_lock_is_retried_once(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    repo_id = add_repo(main, "busy")
    run_id = add_run(main, repo_id)

    main.execute("PRAGMA busy_timeout = 20")
    monkeypatch.setattr(publication_module, "_BUSY_RETRY_SECONDS", 0.3)

    attempts: list[int] = []
    original_once = publication_module._publish_once

    def counted(*args, **kwargs):
        attempts.append(1)
        return original_once(*args, **kwargs)

    monkeypatch.setattr(publication_module, "_publish_once", counted)

    locker = connect(settings.database_path)
    timer = None
    try:
        with staging_database(settings, repo_id, run_id) as staged:
            stage(staged, settings, repo_id, run_id, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
            stage_directories(staged, repo_id, ["", "src"])
            staged.commit()
            locker.execute("BEGIN IMMEDIATE")
            timer = threading.Timer(0.25, locker.commit)
            timer.start()
            result = publish(
                main, staging_path(settings, repo_id, run_id), repo_id=repo_id,
                run_id=run_id, baseline_generation=0,
            )
    finally:
        if timer is not None:
            timer.cancel()
        locker.close()

    assert result.generation == 1
    assert len(attempts) == 2, "the first attempt should fail on the held write lock"
    assert aggregate_row(main, repo_id)["status"] == "ready"


def test_stale_failure_does_not_overwrite_a_newer_publication(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    repo_id = add_repo(main, "stale-failure")
    old_run = add_run(main, repo_id)

    first = add_run(main, repo_id)
    with staging_database(settings, repo_id, first) as staged:
        stage(staged, settings, repo_id, first, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, first), repo_id=repo_id, run_id=first, baseline_generation=0)

    changed_run = add_run(main, repo_id)
    changed_files = {"src/b.ts": "export function v2() { return 2; }\n"}
    write_files(root, changed_files)
    with staging_database(settings, repo_id, changed_run) as staged:
        stage(staged, settings, repo_id, changed_run, root, files=changed_files, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        publish(
            main, staging_path(settings, repo_id, changed_run), repo_id=repo_id,
            run_id=changed_run, baseline_generation=1,
        )

    updated = mark_scan_failed(
        main, repo_id=repo_id, run_id=old_run,
        message="stale failure", baseline_generation=0,
    )

    assert updated is False
    repo = aggregate_row(main, repo_id)
    assert repo["status"] == "ready"
    assert repo["index_generation"] == 2
    assert main.execute("SELECT status FROM index_runs WHERE id = ?", (old_run,)).fetchone()[0] == "failed"


def test_failure_status_follows_snapshot_state(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    bare = add_repo(main, "bare")
    bare_run = add_run(main, bare)
    assert mark_scan_failed(
        main, repo_id=bare, run_id=bare_run, message="initial failed", baseline_generation=0
    ) is True
    assert aggregate_row(main, bare)["status"] == "error"

    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    repo_id = add_repo(main, "with-snapshot")
    run_id = add_run(main, repo_id)
    with staging_database(settings, repo_id, run_id) as staged:
        stage(staged, settings, repo_id, run_id, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_id, ["", "src"])
        staged.commit()
        publish(main, staging_path(settings, repo_id, run_id), repo_id=repo_id, run_id=run_id, baseline_generation=0)

    failed_run = add_run(main, repo_id)
    assert mark_scan_failed(
        main, repo_id=repo_id, run_id=failed_run, message="refresh failed", baseline_generation=1
    ) is True
    repo = aggregate_row(main, repo_id)
    assert repo["status"] == "ready"
    assert repo["file_count"] == 3
    assert main.execute("SELECT status FROM index_runs WHERE id = ?", (failed_run,)).fetchone()[0] == "failed"


def test_repositories_are_isolated(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root_one = tmp_path / "one"
    root_two = tmp_path / "two"
    write_files(root_one, TS_INITIAL)
    write_files(root_two, {"other.ts": "export const other = 1;\n"})
    repo_one = add_repo(main, "one")
    repo_two = add_repo(main, "two")
    run_one = add_run(main, repo_one)
    run_two = add_run(main, repo_two)

    for repo_id, root, files, run_id in (
        (repo_one, root_one, TS_INITIAL, run_one),
        (repo_two, root_two, {"other.ts": "export const other = 1;\n"}, run_two),
    ):
        with staging_database(settings, repo_id, run_id) as staged:
            stage(staged, settings, repo_id, run_id, root, files=files, known_paths=list(files))
            stage_directories(staged, repo_id, [""])
            staged.commit()
            publish(main, staging_path(settings, repo_id, run_id), repo_id=repo_id, run_id=run_id, baseline_generation=0)

    second_before = file_map(main, repo_two)
    second_symbols = main.execute("SELECT COUNT(*) FROM symbols WHERE repo_id = ?", (repo_two,)).fetchone()[0]

    changed = {"src/b.ts": "export function v3() { return 3; }\n"}
    write_files(root_one, changed)
    run = add_run(main, repo_one)
    with staging_database(settings, repo_one, run) as staged:
        stage(staged, settings, repo_one, run, root_one, files=changed, known_paths=list(TS_INITIAL))
        stage_directories(staged, repo_one, ["", "src"])
        staged.commit()
        publish(main, staging_path(settings, repo_one, run), repo_id=repo_one, run_id=run, baseline_generation=1)

    assert file_map(main, repo_two) == second_before
    assert main.execute("SELECT COUNT(*) FROM symbols WHERE repo_id = ?", (repo_two,)).fetchone()[0] == second_symbols
    assert aggregate_row(main, repo_two)["index_generation"] == 1


def test_repeated_publication_does_not_duplicate(
    main: sqlite3.Connection, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "repo"
    write_files(root, TS_INITIAL)
    repo_id = add_repo(main, "repeated")
    baseline = 0
    symbol_counts: list[int] = []
    edge_counts: list[int] = []
    for _ in range(3):
        run_id = add_run(main, repo_id)
        with staging_database(settings, repo_id, run_id) as staged:
            stage(staged, settings, repo_id, run_id, root, files=TS_INITIAL, known_paths=list(TS_INITIAL))
            stage_directories(staged, repo_id, ["", "src"])
            staged.commit()
            publish(
                main, staging_path(settings, repo_id, run_id), repo_id=repo_id,
                run_id=run_id, baseline_generation=baseline,
            )
        baseline += 1
        symbol_counts.append(
            main.execute("SELECT COUNT(*) FROM symbols WHERE repo_id = ?", (repo_id,)).fetchone()[0]
        )
        edge_counts.append(
            main.execute("SELECT COUNT(*) FROM edges WHERE repo_id = ?", (repo_id,)).fetchone()[0]
        )

    assert main.execute("SELECT COUNT(*) FROM files WHERE repo_id = ?", (repo_id,)).fetchone()[0] == 3
    assert symbol_counts[0] == symbol_counts[1] == symbol_counts[2]
    assert edge_counts[0] == edge_counts[1] == edge_counts[2] == 1
    assert aggregate_row(main, repo_id)["index_generation"] == 3
    assert_integrity(main)
