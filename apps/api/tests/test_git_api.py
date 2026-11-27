"""Read-only Git intelligence API tests using temporary Git repositories."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.git.changes import _parse_numstat
from app.git.errors import GitInspectionError
from app.git.models import GitContext, GitExecution
from app.git.repository import _validate_alternates, _validate_git_metadata
from app.main import create_app
from tests.helpers import make_directory_link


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


def write(root: Path, rel: str, data: str | bytes) -> None:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, bytes):
        path.write_bytes(data)
    else:
        path.write_text(data, encoding="utf-8", newline="\n")


def init_repo(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-b", "main")
    git(root, "config", "user.name", "RepoAtlas Tests")
    git(root, "config", "user.email", "tests@example.invalid")


def commit_all(root: Path, message: str = "initial") -> None:
    git(root, "add", ".")
    git(root, "commit", "-m", message)


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    root = tmp_path / "git-repo"
    init_repo(root)
    write(root, "app.py", "def greet(name):\n    return f'hello {name}'\n")
    write(root, "README.md", "# Git fixture\n")
    commit_all(root)
    return root


@pytest.fixture
def git_client(settings: Settings, git_repo: Path):
    with TestClient(create_app(settings)) as client:
        response = client.post("/api/v1/repos", json={"path": str(git_repo)})
        assert response.status_code == 201, response.text
        yield client, response.json(), git_repo


def status(client: TestClient, repo_id: int) -> dict:
    response = client.get(f"/api/v1/repos/{repo_id}/git/status")
    assert response.status_code == 200, response.text
    return response.json()


def changes(client: TestClient, repo_id: int, **params) -> dict:
    response = client.get(f"/api/v1/repos/{repo_id}/git/changes", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def diff(client: TestClient, repo_id: int, path: str, scope: str = "working") -> dict:
    response = client.get(
        f"/api/v1/repos/{repo_id}/git/diff",
        params={"path": path, "scope": scope},
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_status_reports_branch_head_and_clean_tree(git_client) -> None:
    client, repo, root = git_client
    payload = status(client, repo["id"])

    assert payload["available"] is True
    assert payload["is_git"] is True
    assert payload["root_mode"] == "exact"
    assert payload["branch"] == "main"
    assert payload["head"] == git(root, "rev-parse", "HEAD").strip()
    assert payload["head_short"] == payload["head"][:7]
    assert payload["detached"] is False
    assert payload["empty_repo"] is False
    assert payload["dirty"] is False
    assert payload["staged_count"] == 0
    assert payload["unstaged_count"] == 0
    assert payload["untracked_count"] == 0
    assert str(root) not in str(payload)


def test_non_git_and_fake_git_directories_are_reported_unavailable(
    client: TestClient, tmp_path: Path
) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    write(plain, "a.py", "VALUE = 1\n")
    created = client.post("/api/v1/repos", json={"path": str(plain)}).json()
    payload = status(client, created["id"])
    assert payload["available"] is False
    assert payload["is_git"] is False
    assert payload["error_code"] == "git_not_repository"

    fake = tmp_path / "fake-git"
    (fake / ".git").mkdir(parents=True)
    write(fake, "a.py", "VALUE = 1\n")
    created = client.post("/api/v1/repos", json={"path": str(fake)}).json()
    payload = status(client, created["id"])
    assert payload["available"] is False
    assert payload["error_code"] == "git_not_repository"


def test_external_gitdir_file_is_rejected(
    client: TestClient, tmp_path: Path
) -> None:
    other = tmp_path / "other-git"
    init_repo(other)
    write(other, "other_secret.py", "SECRET_VALUE = 123\n")
    commit_all(other)

    root = tmp_path / "external-gitdir"
    root.mkdir()
    write(root, ".git", f"gitdir: {other / '.git'}\n")

    created = client.post("/api/v1/repos", json={"path": str(root)}).json()
    payload = status(client, created["id"])
    assert payload["available"] is False
    assert payload["error_code"] == "git_metadata_outside"
    assert "other_secret.py" not in str(payload)
    for path in ("git/changes", "git/commits"):
        response = client.get(f"/api/v1/repos/{created['id']}/{path}")
        assert response.status_code == 409
        assert "other_secret.py" not in response.text
    diff_response = client.get(
        f"/api/v1/repos/{created['id']}/git/diff",
        params={"path": "other_secret.py", "scope": "working"},
    )
    assert diff_response.status_code == 409
    assert "SECRET_VALUE" not in diff_response.text


def test_git_directory_junction_escape_is_rejected(
    client: TestClient, tmp_path: Path
) -> None:
    other = tmp_path / "other-git"
    init_repo(other)
    write(other, "other.py", "VALUE = 1\n")
    commit_all(other)

    root = tmp_path / "junction-git"
    root.mkdir()
    make_directory_link(root / ".git", other / ".git")

    created = client.post("/api/v1/repos", json={"path": str(root)}).json()
    payload = status(client, created["id"])
    assert payload["available"] is False
    assert payload["error_code"] == "git_metadata_outside"
    assert str(other) not in str(payload)


def test_git_objects_junction_escape_is_rejected(
    client: TestClient, tmp_path: Path
) -> None:
    other = tmp_path / "other-git"
    init_repo(other)
    write(other, "other.py", "VALUE = 1\n")
    commit_all(other)

    root = tmp_path / "objects-junction"
    init_repo(root)
    shutil.rmtree(root / ".git" / "objects")
    make_directory_link(root / ".git" / "objects", other / ".git" / "objects")

    created = client.post("/api/v1/repos", json={"path": str(root)}).json()
    payload = status(client, created["id"])
    assert payload["available"] is False
    assert payload["error_code"] == "git_metadata_outside"


def test_external_git_common_dir_is_rejected(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "common-dir"
    init_repo(root)
    write(root, "app.py", "VALUE = 1\n")
    commit_all(root)
    external = tmp_path / "external-common"
    external.mkdir()
    write(root, ".git/commondir", f"{external}\n")

    created = client.post("/api/v1/repos", json={"path": str(root)}).json()
    payload = status(client, created["id"])
    assert payload["available"] is False
    assert payload["error_code"] == "git_external_gitdir_unsupported"
    assert str(external) not in str(payload)

    for endpoint in ("git/changes", "git/commits"):
        response = client.get(f"/api/v1/repos/{created['id']}/{endpoint}")
        assert response.status_code == 409
        assert str(external) not in response.text

    diff_response = client.get(
        f"/api/v1/repos/{created['id']}/git/diff",
        params={"path": "app.py", "scope": "working"},
    )
    assert diff_response.status_code == 409
    assert "VALUE = 1" not in diff_response.text


def test_commondir_presence_is_rejected(
    client: TestClient, tmp_path: Path
) -> None:
    root = tmp_path / "commondir-present"
    init_repo(root)
    write(root, "app.py", "VALUE = 1\n")
    commit_all(root)
    write(root, ".git/commondir", "../elsewhere\n")

    created = client.post("/api/v1/repos", json={"path": str(root)}).json()
    payload = status(client, created["id"])
    assert payload["available"] is False
    assert payload["error_code"] == "git_external_gitdir_unsupported"


def test_git_dir_common_dir_mismatch_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "mismatch"
    (root / ".git").mkdir(parents=True)

    class MismatchRunner:
        def run(self, cwd, args, **kwargs):
            if "--absolute-git-dir" in args:
                return GitExecution(
                    stdout=str(root / ".git").encode(),
                    stderr=b"",
                    returncode=0,
                )
            if "--git-common-dir" in args:
                return GitExecution(
                    stdout=str(root / "common").encode(),
                    stderr=b"",
                    returncode=0,
                )
            raise AssertionError(args)

    with pytest.raises(GitInspectionError) as error:
        _validate_git_metadata(root, MismatchRunner())
    assert error.value.code == "git_external_gitdir_unsupported"


def test_common_dir_with_external_alternates_is_rejected(
    client: TestClient, tmp_path: Path
) -> None:
    other = tmp_path / "other-git"
    init_repo(other)
    write(other, "secret_b.py", "B_SECRET_VALUE = 1\n")
    commit_all(other)
    other_head = git(other, "rev-parse", "HEAD").strip()

    root = tmp_path / "common-dir-alternates"
    init_repo(root)
    write(root, "a.py", "A_VALUE = 1\n")
    commit_all(root)

    common = root / "common"
    shutil.move(str(root / ".git"), str(common))
    (root / ".git").mkdir()
    write(root, ".git/commondir", "../common\n")
    shutil.copy2(common / "HEAD", root / ".git" / "HEAD")
    shutil.copy2(common / "index", root / ".git" / "index")
    write(
        common,
        "objects/info/alternates",
        f"{str(other / '.git' / 'objects').replace(chr(92), '/')}\n",
    )
    write(root, ".git/HEAD", f"{other_head}\n")

    created = client.post("/api/v1/repos", json={"path": str(root)})
    assert created.status_code == 201, created.text
    repo_id = created.json()["id"]

    payload = status(client, repo_id)
    assert payload["available"] is False
    assert payload["error_code"] == "git_external_gitdir_unsupported"
    assert other_head not in str(payload)
    assert "secret_b.py" not in str(payload)

    for endpoint in ("git/changes", "git/commits"):
        response = client.get(f"/api/v1/repos/{repo_id}/{endpoint}")
        assert response.status_code == 409, response.text
        assert other_head not in response.text
        assert "secret_b.py" not in response.text

    diff_response = client.get(
        f"/api/v1/repos/{repo_id}/git/diff",
        params={"path": "secret_b.py", "scope": "working"},
    )
    assert diff_response.status_code == 409
    assert other_head not in diff_response.text
    assert "secret_b.py" not in diff_response.text
    assert "B_SECRET_VALUE" not in diff_response.text


@pytest.mark.parametrize("relative", [True, False])
def test_common_dir_alternates_are_rejected(
    tmp_path: Path, relative: bool
) -> None:
    root = tmp_path / "root"
    root.mkdir()
    other = tmp_path / "other-objects"
    (other / "objects").mkdir(parents=True)
    common = root / "common"
    (common / "objects" / "info").mkdir(parents=True)
    line = (
        "../../../other-objects/objects"
        if relative
        else str(other / "objects").replace(chr(92), "/")
    )
    (common / "objects" / "info" / "alternates").write_text(
        f"{line}\n", encoding="utf-8"
    )

    with pytest.raises(GitInspectionError) as error:
        _validate_alternates(root, common)
    assert error.value.code == "git_alternates_outside"


def test_external_objects_alternates_are_rejected(
    client: TestClient, tmp_path: Path
) -> None:
    other = tmp_path / "other-git"
    init_repo(other)
    write(other, "other.py", "VALUE = 1\n")
    commit_all(other)

    root = tmp_path / "alternates"
    init_repo(root)
    write(root, "app.py", "VALUE = 1\n")
    commit_all(root)
    (root / ".git" / "objects" / "info").mkdir(parents=True, exist_ok=True)
    write(
        root,
        ".git/objects/info/alternates",
        f"{other / '.git' / 'objects'}\n",
    )

    created = client.post("/api/v1/repos", json={"path": str(root)}).json()
    payload = status(client, created["id"])
    assert payload["available"] is False
    assert payload["error_code"] == "git_alternates_outside"


def test_empty_detached_and_missing_head_repositories(
    client: TestClient, tmp_path: Path
) -> None:
    empty = tmp_path / "empty-git"
    init_repo(empty)
    created = client.post("/api/v1/repos", json={"path": str(empty)}).json()
    payload = status(client, created["id"])
    assert payload["available"] is True
    assert payload["empty_repo"] is True
    assert payload["head"] is None
    assert payload["branch"] == "main"

    detached = tmp_path / "detached-git"
    init_repo(detached)
    write(detached, "a.py", "VALUE = 1\n")
    commit_all(detached)
    git(detached, "checkout", "--detach", "HEAD")
    created = client.post("/api/v1/repos", json={"path": str(detached)}).json()
    payload = status(client, created["id"])
    assert payload["available"] is True
    assert payload["detached"] is True
    assert payload["branch"] is None
    assert payload["head"]


def test_staged_unstaged_untracked_counts_and_scopes(git_client) -> None:
    client, repo, root = git_client
    write(root, "app.py", "def greet(name):\n    return f'hi {name}'\n")
    git(root, "add", "app.py")
    write(root, "app.py", "def greet(name):\n    return f'bonjour {name}'\n")
    write(root, "notes.txt", "draft\n")

    payload = status(client, repo["id"])
    assert payload["dirty"] is True
    assert payload["staged_count"] == 1
    assert payload["unstaged_count"] == 1
    assert payload["untracked_count"] == 1

    all_changes = changes(client, repo["id"], scope="all")
    assert {item["path"] for item in all_changes["changes"]} == {"app.py", "notes.txt"}
    app = next(item for item in all_changes["changes"] if item["path"] == "app.py")
    assert app["staged"] is True
    assert app["unstaged"] is True
    assert app["change_type"] == "modified"
    assert app["additions"] is not None

    staged = changes(client, repo["id"], scope="staged")
    assert [item["path"] for item in staged["changes"]] == ["app.py"]
    unstaged = changes(client, repo["id"], scope="unstaged")
    assert [item["path"] for item in unstaged["changes"]] == ["app.py"]
    untracked = changes(client, repo["id"], scope="untracked")
    assert [item["path"] for item in untracked["changes"]] == ["notes.txt"]
    assert untracked["changes"][0]["index_state"] == "unindexed"
    assert untracked["changes"][0]["staged_status"] is None
    assert untracked["changes"][0]["unstaged_status"] is None


def test_diff_staged_unstaged_working_and_untracked(git_client) -> None:
    client, repo, root = git_client
    write(root, "app.py", "def greet(name):\n    return f'hi {name}'\n")
    git(root, "add", "app.py")
    write(root, "app.py", "def greet(name):\n    return f'bonjour {name}'\n")
    write(root, "notes.txt", "draft\n")

    staged = diff(client, repo["id"], "app.py", "staged")
    assert staged["binary"] is False
    assert staged["hunks"]
    assert any(line["kind"] == "added" for line in staged["hunks"][0]["lines"])

    unstaged = diff(client, repo["id"], "app.py", "unstaged")
    assert unstaged["hunks"]
    assert any(line["kind"] == "removed" for line in unstaged["hunks"][0]["lines"])

    working = diff(client, repo["id"], "app.py", "working")
    assert working["hunks"]

    untracked = diff(client, repo["id"], "notes.txt", "untracked")
    assert untracked["change_type"] == "untracked"
    assert untracked["additions"] == 1
    assert untracked["hunks"][0]["lines"][0]["content"] == "draft"


def test_deleted_renamed_binary_and_spaced_paths(git_client) -> None:
    client, repo, root = git_client
    write(root, "old name.py", "def old():\n    return 1\n")
    write(root, "delete_me.py", "def gone():\n    return 1\n")
    write(root, "image.bin", b"\x00\x01\x02")
    commit_all(root, "fixtures")

    git(root, "mv", "old name.py", "new name.py")
    write(root, "delete_me.py", "")
    git(root, "rm", "-f", "delete_me.py")
    write(root, "image.bin", b"\x00\x03\x04")
    write(root, "unicodé.txt", "hello\n")

    all_changes = changes(client, repo["id"], scope="all")
    by_path = {item["path"]: item for item in all_changes["changes"]}
    assert by_path["new name.py"]["change_type"] == "renamed"
    assert by_path["new name.py"]["old_path"] == "old name.py"
    assert by_path["delete_me.py"]["change_type"] == "deleted"
    assert by_path["image.bin"]["binary"] is True
    assert by_path["unicodé.txt"]["untracked"] is True

    renamed = diff(client, repo["id"], "new name.py", "staged")
    assert renamed["old_path"] == "old name.py"
    deleted = diff(client, repo["id"], "delete_me.py", "staged")
    assert deleted["change_type"] == "deleted"
    binary = diff(client, repo["id"], "image.bin", "unstaged")
    assert binary["binary"] is True
    assert binary["hunks"] == []


def test_history_is_bounded_and_contains_changed_files(git_client) -> None:
    client, repo, root = git_client
    write(root, "two.py", "VALUE = 2\n")
    commit_all(root, "second")

    response = client.get(f"/api/v1/repos/{repo['id']}/git/commits", params={"limit": 1})
    assert response.status_code == 200
    payload = response.json()
    assert payload["returned"] == 1
    assert payload["has_more"] is True
    commit = payload["commits"][0]
    assert commit["subject"] == "second"
    assert commit["hash"]
    assert commit["author"] == "RepoAtlas Tests"
    assert "two.py" in commit["changed_files"]


def test_missing_git_executable_is_unavailable_not_a_crash(
    settings: Settings, git_repo: Path
) -> None:
    configured = replace(settings, git_executable=str(git_repo / "missing-git"))
    with TestClient(create_app(configured)) as client:
        repo = client.post("/api/v1/repos", json={"path": str(git_repo)}).json()
        payload = status(client, repo["id"])
        assert payload["available"] is False
        assert payload["error_code"] == "git_not_available"
        response = client.get(f"/api/v1/repos/{repo['id']}/git/changes")
        assert response.status_code == 503
        assert "missing-git" not in response.text


def test_timeout_is_normalized(monkeypatch, settings: Settings, git_repo: Path) -> None:
    from app.git.runner import GitRunner

    monkeypatch.setattr(
        GitRunner,
        "run",
        lambda self, cwd, args, **kwargs: GitExecution(
            stdout=b"", stderr=b"", returncode=-1, timed_out=True
        ),
    )
    with TestClient(create_app(settings)) as client:
        repo = client.post("/api/v1/repos", json={"path": str(git_repo)}).json()
        payload = status(client, repo["id"])
        assert payload["available"] is False
        assert payload["error_code"] == "git_timeout"


def test_repository_isolation_and_path_validation(
    git_client, tmp_path: Path
) -> None:
    client, repo, root = git_client
    other = tmp_path / "other-git"
    init_repo(other)
    write(other, "other.py", "VALUE = 1\n")
    commit_all(other)
    other_repo = client.post("/api/v1/repos", json={"path": str(other)}).json()
    assert status(client, other_repo["id"])["head"] != status(client, repo["id"])["head"]

    for bad in ("../outside.py", "C:\\Windows\\System32\\config", "/etc/passwd"):
        response = client.get(
            f"/api/v1/repos/{repo['id']}/git/diff",
            params={"path": bad, "scope": "working"},
        )
        assert response.status_code == 400
        assert response.json()["error"]["code"] in {"path_traversal", "invalid_path"}


def test_output_limit_marks_status_truncated(
    settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "bounded-git"
    init_repo(root)
    for index in range(120):
        write(root, f"untracked_{index:03d}_with_a_long_name.txt", "x\n")

    configured = replace(settings, git_max_output_bytes=4096)
    with TestClient(create_app(configured)) as client:
        repo = client.post("/api/v1/repos", json={"path": str(root)}).json()
        payload = status(client, repo["id"])
        assert payload["available"] is True
        assert any("truncated" in item.lower() for item in payload["limitations"])


def test_commit_pagination_uses_before_cursor(git_client) -> None:
    client, repo, root = git_client
    write(root, "second.py", "VALUE = 2\n")
    commit_all(root, "second")
    write(root, "third.py", "VALUE = 3\n")
    commit_all(root, "third")

    first = client.get(
        f"/api/v1/repos/{repo['id']}/git/commits", params={"limit": 1}
    ).json()
    assert first["commits"][0]["subject"] == "third"
    cursor = first["commits"][0]["hash"]

    second = client.get(
        f"/api/v1/repos/{repo['id']}/git/commits",
        params={"limit": 1, "before": cursor},
    ).json()
    assert second["commits"][0]["subject"] == "second"


def test_malicious_textconv_config_is_not_executed(git_client) -> None:
    client, repo, root = git_client
    write(root, ".gitattributes", "*.py diff=evil\n")
    git(root, "config", "diff.evil.textconv", "cmd /c echo hacked > sentinel.txt")
    commit_all(root, "evil attributes")
    write(root, "app.py", "def changed():\n    return 99\n")

    result = diff(client, repo["id"], "app.py", "unstaged")
    assert result["change_type"] == "modified"
    assert not (root / "sentinel.txt").exists()


def test_external_diff_config_is_not_executed(git_client) -> None:
    client, repo, root = git_client
    git(root, "config", "diff.external", "cmd /c echo hacked > external-sentinel.txt")
    write(root, "app.py", "def changed():\n    return 42\n")

    result = diff(client, repo["id"], "app.py", "unstaged")
    assert result["change_type"] == "modified"
    assert not (root / "external-sentinel.txt").exists()


def test_truncated_diff_does_not_leak_omitted_secret(
    settings: Settings, git_repo: Path
) -> None:
    secret = "API_KEY='abcdefghijklmnopqrstuvwxyz123456'"
    write(git_repo, "large.py", "".join(f"# harmless {index}\n" for index in range(2500)) + secret + "\n")
    git(git_repo, "add", "large.py")
    configured = replace(settings, git_max_diff_bytes=4096)
    with TestClient(create_app(configured)) as client:
        repo = client.post("/api/v1/repos", json={"path": str(git_repo)}).json()
        response = client.get(
            f"/api/v1/repos/{repo['id']}/git/diff",
            params={"path": "large.py", "scope": "staged"},
        )
        assert response.status_code == 200
        payload = response.json()
        assert payload["truncated"] is True
        assert "abcdefghijklmnopqrstuvwxyz123456" not in response.text


def test_truncated_numstat_is_not_reported_as_complete(tmp_path: Path) -> None:
    context = GitContext(
        repo_id=1,
        root=tmp_path,
        git_root=tmp_path,
        root_mode="exact",
        index_generation=0,
    )

    class TruncatedRunner:
        def run(self, cwd, args, **kwargs):
            return GitExecution(
                stdout=b"1\t2\tapp.py\0",
                stderr=b"",
                returncode=0,
                truncated=True,
            )

    stats, warnings = _parse_numstat(TruncatedRunner(), context, staged=False)
    assert stats == {}
    assert any("numstat output was truncated" in warning for warning in warnings)


def test_tracked_secret_diff_is_blocked(git_client) -> None:
    client, repo, root = git_client
    write(root, ".env", "API_KEY=abcdefghijklmnopqrstuvwxyz123456\n")
    commit_all(root, "tracked env")
    write(root, ".env", "API_KEY=zyxwvutsrqponmlkjihgfedcba654321\n")

    response = client.get(
        f"/api/v1/repos/{repo['id']}/git/diff",
        params={"path": ".env", "scope": "unstaged"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "sensitive_file"
    assert "abcdefghijklmnopqrstuvwxyz" not in response.text


def test_secret_after_16k_is_blocked_for_tracked_and_untracked_files(
    git_client,
) -> None:
    client, repo, root = git_client
    secret = "API_KEY='abcdefghijklmnopqrstuvwxyz123456'"
    body = "".join(f"# harmless {index}\n" for index in range(2500))
    write(root, "tracked_late.py", body + secret + "\n")
    write(root, "untracked_late.py", body + secret + "\n")
    git(root, "add", "tracked_late.py")

    tracked = client.get(
        f"/api/v1/repos/{repo['id']}/git/diff",
        params={"path": "tracked_late.py", "scope": "staged"},
    )
    assert tracked.status_code == 403
    assert "abcdefghijklmnopqrstuvwxyz" not in tracked.text

    untracked = client.get(
        f"/api/v1/repos/{repo['id']}/git/diff",
        params={"path": "untracked_late.py", "scope": "untracked"},
    )
    assert untracked.status_code == 403
    assert "abcdefghijklmnopqrstuvwxyz" not in untracked.text


def test_renamed_secret_filename_is_blocked_in_both_directions(
    git_client,
) -> None:
    client, repo, root = git_client
    write(root, ".env", "VALUE = 1\n")
    commit_all(root, "env")
    git(root, "mv", ".env", "config_backup.txt")
    response = client.get(
        f"/api/v1/repos/{repo['id']}/git/diff",
        params={"path": "config_backup.txt", "scope": "staged"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "sensitive_file"

    git(root, "commit", "-m", "rename out")
    git(root, "mv", "config_backup.txt", ".env")
    response = client.get(
        f"/api/v1/repos/{repo['id']}/git/diff",
        params={"path": ".env", "scope": "staged"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "sensitive_file"


def test_normal_file_rename_still_returns_a_diff(git_client) -> None:
    client, repo, root = git_client
    write(root, "old_source.py", "def value():\n    return 1\n")
    commit_all(root, "source")
    git(root, "mv", "old_source.py", "new_source.py")
    response = client.get(
        f"/api/v1/repos/{repo['id']}/git/diff",
        params={"path": "new_source.py", "scope": "staged"},
    )
    assert response.status_code == 200
    assert response.json()["old_path"] == "old_source.py"


def test_untracked_scope_is_required_for_untracked_files(git_client) -> None:
    client, repo, root = git_client
    write(root, "untracked.py", "VALUE = 1\n")
    response = client.get(
        f"/api/v1/repos/{repo['id']}/git/diff",
        params={"path": "untracked.py", "scope": "staged"},
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "git_scope_mismatch"
    assert client.get(
        f"/api/v1/repos/{repo['id']}/git/diff",
        params={"path": "untracked.py", "scope": "untracked"},
    ).status_code == 200
