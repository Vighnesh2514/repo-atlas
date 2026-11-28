"""Phase 8.2 change impact analysis API tests."""

from __future__ import annotations

import os
import shutil
import subprocess
from contextlib import closing
from pathlib import Path

from fastapi.testclient import TestClient

import app.analysis.change_impact as change_impact_module
from app.analysis import freshness as freshness_module
from app.core.config import Settings
from app.db.connection import connect
from app.indexer.chunks import hash_source
from tests.helpers import import_and_scan, wait_for_scan


def git(root: Path, *args: str, check: bool = True) -> str:
    executable = shutil.which("git")
    assert executable is not None, "Git is required for these tests"
    completed = subprocess.run(
        [executable, "-C", str(root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if check:
        assert completed.returncode == 0, completed.stderr
    return completed.stdout


def write(root: Path, rel: str, text: str) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def init_repo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "RepoAtlas Tests")
    git(root, "config", "user.email", "tests@example.invalid")


def commit_all(root: Path, message: str = "initial") -> None:
    git(root, "add", ".")
    git(root, "commit", "-m", message)


def build_repo(tmp_path: Path) -> Path:
    root = tmp_path / "change-impact-repo"
    init_repo(root)
    write(
        root,
        "core.py",
        "def calculate(value):\n"
        "    return value + 1\n"
        "\n"
        "class Engine:\n"
        "    pass\n",
    )
    write(
        root,
        "a.py",
        "from core import calculate\n"
        "def use():\n"
        "    return calculate(1)\n",
    )
    write(
        root,
        "b.py",
        "from a import use\n"
        "def deeper():\n"
        "    return use()\n",
    )
    write(
        root,
        "c.py",
        "from b import deeper\n"
        "def indirect():\n"
        "    return deeper()\n",
    )
    write(
        root,
        "tests/test_core.py",
        "from core import calculate\n"
        "def test_calculate():\n"
        "    assert calculate(1) == 2\n",
    )
    write(
        root,
        "tests/test_b.py",
        "from b import deeper\n"
        "def test_deeper():\n"
        "    assert deeper() == 2\n",
    )
    commit_all(root)
    return root


def change_impact(client: TestClient, repo_id: int, **params) -> dict:
    response = client.get(
        f"/api/v1/repos/{repo_id}/change-impact", params=params
    )
    assert response.status_code == 200, response.text
    return response.json()


def rescan(client: TestClient, repo_id: int) -> None:
    response = client.post(f"/api/v1/repos/{repo_id}/index")
    assert response.status_code == 202, response.text
    run = wait_for_scan(client, repo_id)
    assert run["status"] == "completed", run


def paths(items: list[dict]) -> list[str]:
    return [item["path"] for item in items]


def modify_core(root: Path) -> None:
    write(
        root,
        "core.py",
        "def calculate(value):\n"
        "    return value + 2\n"
        "\n"
        "class Engine:\n"
        "    pass\n"
        "\n"
        "def extra():\n"
        "    return 3\n",
    )


def test_modified_symbols_and_direct_transitive_impact(
    client: TestClient, tmp_path: Path
) -> None:
    root = build_repo(tmp_path)
    repo = import_and_scan(client, root)
    modify_core(root)

    payload = change_impact(client, repo["id"])

    assert payload["freshness"]["state"] == "partially_current"
    assert payload["summary"]["impact_verified"] is False
    assert payload["git"]["base_revision"] == "HEAD"
    assert payload["changed_files"][0]["path"] == "core.py"
    analysis = payload["changed_files"][0]["symbol_analysis"]
    assert analysis["status"] == "complete"
    assert [item["name"] for item in analysis["modified"]] == ["calculate"]
    assert [item["name"] for item in analysis["added"]] == ["extra"]
    assert analysis["modified"][0]["ambiguous"] is False

    assert set(paths(payload["direct_dependents"])) == {
        "a.py",
        "tests/test_core.py",
    }
    assert set(paths(payload["indirect_dependents"])) == {
        "b.py",
        "c.py",
        "tests/test_b.py",
    }
    by_path = {item["path"]: item for item in payload["indirect_dependents"]}
    assert by_path["c.py"]["dependency_chain"] == [
        "core.py",
        "a.py",
        "b.py",
        "c.py",
    ]
    assert payload["summary"]["max_depth_reached"] == 3
    assert payload["summary"]["cycle_detected"] is False
    assert payload["summary"]["discovered_test_count"] == 2
    assert any(
        item["path"] == "tests/test_core.py"
        and item["evidence"] == "discovered"
        for item in payload["suggested_tests"]
    )
    assert any("not a runtime call" in item for item in payload["limitations"])
    assert any("No test was executed" in item for item in payload["limitations"])


def test_current_index_after_rescan_is_verified(
    client: TestClient, tmp_path: Path
) -> None:
    root = build_repo(tmp_path)
    repo = import_and_scan(client, root)
    modify_core(root)
    rescan(client, repo["id"])

    payload = change_impact(client, repo["id"])

    assert payload["freshness"]["state"] == "current"
    assert payload["summary"]["impact_verified"] is True
    assert payload["summary"]["partial"] is False
    assert payload["direct_dependents"]


def test_added_deleted_and_renamed_files(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "changes-repo"
    init_repo(root)
    write(root, "old.py", "def old_func():\n    return 1\n")
    write(root, "gone.py", "def gone_func():\n    return 2\n")
    write(root, "keep.py", "def keep_func():\n    return 3\n")
    write(root, "uses_old.py", "from old import old_func\n")
    write(root, "uses_gone.py", "from gone import gone_func\n")
    commit_all(root)
    repo = import_and_scan(client, root)

    git(root, "mv", "old.py", "renamed.py")
    write(
        root,
        "renamed.py",
        "def new_func():\n    return 1\n",
    )
    (root / "gone.py").unlink()
    write(root, "added.py", "def added_func():\n    return 4\n")
    git(root, "add", "added.py")
    write(root, "keep.py", "def keep_func():\n    return 30\n")

    payload = change_impact(client, repo["id"])
    by_path = {item["path"]: item for item in payload["changed_files"]}

    assert by_path["renamed.py"]["change_type"] == "renamed"
    assert by_path["renamed.py"]["old_path"] == "old.py"
    assert by_path["gone.py"]["change_type"] == "deleted"
    assert by_path["added.py"]["change_type"] == "added"
    assert by_path["keep.py"]["change_type"] == "modified"

    renamed = by_path["renamed.py"]["symbol_analysis"]
    assert renamed["status"] == "complete"
    assert [item["name"] for item in renamed["renamed"]] == ["new_func"]
    assert renamed["renamed"][0]["old_name"] == "old_func"

    deleted = by_path["gone.py"]["symbol_analysis"]
    assert [item["name"] for item in deleted["deleted"]] == ["gone_func"]
    added = by_path["added.py"]["symbol_analysis"]
    assert [item["name"] for item in added["added"]] == ["added_func"]
    modified = by_path["keep.py"]["symbol_analysis"]
    assert [item["name"] for item in modified["modified"]] == ["keep_func"]

    assert "uses_gone.py" in paths(payload["direct_dependents"])
    assert "uses_old.py" in paths(payload["direct_dependents"])


def test_empty_repository_and_untracked_file(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "empty-repo"
    init_repo(root)
    write(root, "new.py", "def new_func():\n    return 1\n")
    repo = import_and_scan(client, root)

    payload = change_impact(client, repo["id"])

    assert payload["git"]["empty_repo"] is True
    assert payload["git"]["base_revision"] is None
    assert payload["changed_files"][0]["change_type"] == "untracked"
    assert payload["changed_files"][0]["symbol_analysis"]["base_available"] is False
    assert [item["name"] for item in payload["changed_files"][0]["symbol_analysis"]["added"]] == [
        "new_func"
    ]
    assert payload["freshness"]["state"] == "current"
    assert payload["direct_dependents"] == []


def test_unavailable_and_stale_states(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    unindexed = tmp_path / "unindexed"
    init_repo(unindexed)
    write(unindexed, "app.py", "def value():\n    return 1\n")
    commit_all(unindexed)
    response = client.post("/api/v1/repos", json={"path": str(unindexed)})
    assert response.status_code == 201
    unindexed_id = response.json()["id"]
    write(unindexed, "app.py", "def value():\n    return 2\n")

    payload = change_impact(client, unindexed_id)
    assert payload["freshness"]["state"] == "unavailable"
    assert payload["summary"]["impact_verified"] is False
    assert payload["changed_files"]
    assert payload["direct_dependents"] == []

    indexed = build_repo(tmp_path / "stale")
    repo = import_and_scan(client, indexed)
    modify_core(indexed)
    with closing(connect(settings.database_path)) as connection:
        connection.execute(
            "UPDATE repos SET status = 'indexing' WHERE id = ?", (repo["id"],)
        )
        connection.commit()

    stale = change_impact(client, repo["id"])
    assert stale["freshness"]["state"] == "stale"
    assert stale["summary"]["impact_verified"] is False


def test_cycles_and_duplicate_symbol_names(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "cycle-repo"
    init_repo(root)
    write(
        root,
        "a.py",
        "from b import b_value\n"
        "def handle():\n"
        "    return b_value()\n"
        "def handle():\n"
        "    return 2\n",
    )
    write(root, "b.py", "from a import handle\n\ndef b_value():\n    return handle()\n")
    commit_all(root)
    repo = import_and_scan(client, root)
    write(
        root,
        "a.py",
        "from b import b_value\n"
        "def handle():\n"
        "    return b_value() + 1\n"
        "def handle():\n"
        "    return 3\n",
    )

    payload = change_impact(client, repo["id"])

    assert payload["cycle_groups"]
    modified = payload["changed_files"][0]["symbol_analysis"]["modified"]
    assert modified
    assert any(item["ambiguous"] for item in modified)


def test_truncated_results_are_explicit(
    client: TestClient, tmp_path: Path
) -> None:
    root = build_repo(tmp_path)
    repo = import_and_scan(client, root)
    modify_core(root)
    write(root, "a.py", "from core import calculate\n\ndef use():\n    return calculate(2)\n")

    payload = change_impact(
        client, repo["id"], max_changed_files=1, max_nodes=1
    )

    assert payload["meta"]["changed_truncated"] is True
    assert payload["summary"]["truncated"] is True
    assert payload["summary"]["partial"] is True


def test_repository_isolation_for_change_impact(
    client: TestClient, tmp_path: Path
) -> None:
    other = tmp_path / "other-git"
    init_repo(other)
    write(other, "secret_b.py", "B_SECRET_VALUE = 1\n")
    commit_all(other)

    root = tmp_path / "external-gitdir"
    root.mkdir()
    write(root, ".git", f"gitdir: {other / '.git'}\n")

    created = client.post("/api/v1/repos", json={"path": str(root)}).json()
    response = client.get(f"/api/v1/repos/{created['id']}/change-impact")
    assert response.status_code == 409
    assert "secret_b.py" not in response.text
    assert "B_SECRET_VALUE" not in response.text
    assert str(other) not in response.text


def test_malicious_and_unusual_filenames_are_repository_relative(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "unusual-names"
    init_repo(root)
    write(root, "src/na me ü.py", "def value():\n    return 1\n")
    commit_all(root)
    repo = import_and_scan(client, root)
    write(root, "src/na me ü.py", "def value():\n    return 2\n")

    response = client.get(f"/api/v1/repos/{repo['id']}/change-impact")
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["changed_files"][0]["path"] == "src/na me ü.py"
    assert str(root) not in response.text
    assert "..\\" not in response.text
    assert "../" not in response.text


def test_revision_source_rejects_path_traversal(settings: Settings, tmp_path: Path) -> None:
    from app.git.errors import GitInspectionError
    from app.git.models import GitContext
    from app.git.runner import GitRunner
    from app.git.source import read_revision_source

    root = tmp_path / "source-repo"
    init_repo(root)
    write(root, "app.py", "def value():\n    return 1\n")
    commit_all(root)
    context = GitContext(
        repo_id=1,
        root=root,
        git_root=root,
        root_mode="exact",
        index_generation=1,
    )
    runner = GitRunner(settings)

    try:
        read_revision_source(
            runner, context, path="../outside.py", max_bytes=1024
        )
    except GitInspectionError as error:
        assert error.code in {"path_traversal", "invalid_path"}
    else:  # pragma: no cover - defensive
        raise AssertionError("path traversal was accepted")


def test_renamed_secret_file_is_not_parsed(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "secret-rename"
    init_repo(root)
    write(root, ".env", "API_KEY='abcdefghijklmnopqrstuvwxyz123456'\n")
    write(root, "app.py", "def value():\n    return 1\n")
    commit_all(root)
    repo = import_and_scan(client, root)
    git(root, "mv", ".env", "backup.txt")

    response = client.get(f"/api/v1/repos/{repo['id']}/change-impact")
    assert response.status_code == 200, response.text
    payload = response.json()
    changed = next(item for item in payload["changed_files"] if item["path"] == "backup.txt")
    assert changed["symbol_analysis"]["status"] == "unavailable"
    assert "Sensitive" in (changed["symbol_analysis"]["reason"] or "")
    assert "abcdefghijklmnopqrstuvwxyz123456" not in response.text


def test_credential_shaped_source_is_not_parsed(
    client: TestClient, tmp_path: Path
) -> None:
    secret = "API_KEY='abcdefghijklmnopqrstuvwxyz123456'"
    root = tmp_path / "secret-source"
    init_repo(root)
    write(root, "app.py", f"{secret}\n\ndef value():\n    return 1\n")
    commit_all(root)
    repo = import_and_scan(client, root)
    write(root, "app.py", f"{secret}\n\ndef value():\n    return 2\n\ndef extra():\n    return 3\n")

    response = client.get(f"/api/v1/repos/{repo['id']}/change-impact")
    assert response.status_code == 200, response.text
    changed = response.json()["changed_files"][0]
    assert changed["symbol_analysis"]["status"] == "unavailable"
    assert "credential-shaped" in (changed["symbol_analysis"]["reason"] or "")
    assert "abcdefghijklmnopqrstuvwxyz123456" not in response.text


def _same_size_change(root: Path, rel_path: str, old: str, new: str) -> None:
    assert len(old.encode("utf-8")) == len(new.encode("utf-8"))
    target = root / rel_path
    original = target.stat()
    write(root, rel_path, new)
    os.utime(
        target,
        ns=(original.st_atime_ns, original.st_mtime_ns),
    )
    after = target.stat()
    assert after.st_size == original.st_size
    assert after.st_mtime_ns == original.st_mtime_ns


def test_same_size_restored_mtime_content_change_is_detected(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "same-size-change"
    init_repo(root)
    write(root, "auth.py", 'def login(user):\n    return user == "alice"\n')
    write(root, "user.py", "from auth import login\n")
    commit_all(root)
    repo = import_and_scan(client, root)

    with closing(connect(settings.database_path)) as connection:
        row = connection.execute(
            "SELECT content_hash FROM files WHERE repo_id = ? AND rel_path = 'auth.py'",
            (repo["id"],),
        ).fetchone()
        assert row is not None and row["content_hash"]

    _same_size_change(
        root,
        "auth.py",
        'def login(user):\n    return user == "alice"\n',
        'def login(user):\n    return user == "bobby"\n',
    )

    payload = change_impact(client, repo["id"])

    assert payload["freshness"]["state"] in {"partially_current", "stale"}
    assert payload["freshness"]["content_verified"] is False
    assert payload["summary"]["impact_verified"] is False
    stale = {item["path"]: item for item in payload["freshness"]["stale_files"]}
    assert "auth.py" in stale
    assert "differs" in stale["auth.py"]["reason"]


def test_missing_stored_hash_is_not_claimed_current(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "missing-hash"
    init_repo(root)
    write(root, "auth.py", 'def login(user):\n    return user == "alice"\n')
    commit_all(root)
    repo = import_and_scan(client, root)

    with closing(connect(settings.database_path)) as connection:
        connection.execute(
            "UPDATE files SET content_hash = NULL WHERE repo_id = ? AND rel_path = 'auth.py'",
            (repo["id"],),
        )
        connection.commit()

    _same_size_change(
        root,
        "auth.py",
        'def login(user):\n    return user == "alice"\n',
        'def login(user):\n    return user == "bobby"\n',
    )

    payload = change_impact(client, repo["id"])
    stale = {item["path"]: item for item in payload["freshness"]["stale_files"]}

    assert payload["freshness"]["state"] in {"partially_current", "stale"}
    assert payload["summary"]["impact_verified"] is False
    assert "auth.py" in stale
    assert "No stored content fingerprint" in stale["auth.py"]["reason"]


def test_hash_mismatch_is_detected_even_without_git_status(
    client: TestClient, settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "hash-mismatch"
    init_repo(root)
    write(root, "auth.py", 'def login(user):\n    return user == "alice"\n')
    commit_all(root)
    repo = import_and_scan(client, root)

    # Change and commit the file after indexing, then restore the indexed mtime
    # so neither Git status nor size/mtime reveals the stale snapshot.
    target = root / "auth.py"
    original = target.stat()
    write(
        root,
        "auth.py",
        'def login(user):\n    return user == "bobby"\n',
    )
    git(root, "add", "auth.py")
    git(root, "commit", "-m", "same-size change")
    os.utime(target, ns=(original.st_atime_ns, original.st_mtime_ns))
    assert target.stat().st_size == original.st_size
    assert target.stat().st_mtime_ns == original.st_mtime_ns

    payload = change_impact(client, repo["id"])

    assert payload["freshness"]["state"] in {"partially_current", "stale"}
    assert payload["freshness"]["content_verified"] is False
    assert payload["summary"]["impact_verified"] is False
    assert "auth.py" in {
        item["path"] for item in payload["freshness"]["stale_files"]
    }


def test_bounded_hashing_never_claims_current_without_full_verification(
    client: TestClient, monkeypatch, tmp_path: Path
) -> None:
    root = tmp_path / "bounded-hash"
    init_repo(root)
    write(root, "auth.py", 'def login(user):\n    return user == "alice"\n')
    commit_all(root)
    repo = import_and_scan(client, root)
    monkeypatch.setattr(freshness_module, "_MAX_HASH_BYTES", 1)

    payload = change_impact(client, repo["id"])

    assert payload["freshness"]["state"] == "partially_current"
    assert payload["freshness"]["content_verified"] is False
    assert payload["summary"]["impact_verified"] is False
    assert "not claimed as current" in payload["freshness"]["message"]


def test_filesystem_change_during_analysis_is_detected(
    client: TestClient, monkeypatch, tmp_path: Path
) -> None:
    root = tmp_path / "during-analysis"
    init_repo(root)
    write(root, "auth.py", 'def login(user):\n    return user == "alice"\n')
    write(root, "other.py", "from auth import login\n\ndef run():\n    return login('alice')\n")
    commit_all(root)

    # Make other.py a changed file and index the changed working tree so the
    # analysis starts from a genuinely current snapshot.
    write(root, "other.py", "from auth import login\n\ndef run():\n    return login('bobby')\n")
    repo = import_and_scan(client, root)

    real_analyze = change_impact_module.analyze_impact
    state = {"mutated": False}

    def mutating_analyze(*args, **kwargs):
        if not state["mutated"]:
            state["mutated"] = True
            write(root, "auth.py", 'def login(user):\n    return user == "bobby"\n')
        return real_analyze(*args, **kwargs)

    monkeypatch.setattr(change_impact_module, "analyze_impact", mutating_analyze)

    payload = change_impact(client, repo["id"])

    assert payload["freshness"]["state"] in {"partially_current", "stale"}
    assert payload["summary"]["impact_verified"] is False
    assert any(
        "during analysis" in warning for warning in payload["meta"]["warnings"]
    )




