"""Phase 8.3 grounded AI code review tests."""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.ai.review as review_module
from app.ai.providers.mock import MockProvider, MockReply
from app.ai.review_report import _escape_html, report_filename
from app.ai.review_report_store import get_report
from app.core.config import Settings
from app.main import create_app
from tests.helpers import import_and_scan


def configured_settings(settings: Settings, **overrides) -> Settings:
    base = replace(
        settings,
        ai_enabled=True,
        ai_provider="mock",
        ai_model="mock-model",
    )
    return replace(base, **overrides)


def git(root: Path, *args: str, check: bool = True) -> str:
    executable = shutil.which("git")
    assert executable is not None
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
    root = tmp_path / "review-repo"
    init_repo(root)
    write(
        root,
        "auth.py",
        "def login(user):\n"
        "    return user == 'alice'\n",
    )
    write(
        root,
        "app.py",
        "from auth import login\n"
        "def run():\n"
        "    return login('alice')\n",
    )
    write(
        root,
        "tests/test_auth.py",
        "from auth import login\n"
        "def test_login():\n"
        "    assert login('alice')\n",
    )
    commit_all(root)
    return root


@pytest.fixture
def review_client(settings: Settings, tmp_path: Path):
    app_settings = configured_settings(settings)
    root = build_repo(tmp_path)
    with TestClient(create_app(app_settings)) as client:
        repo = import_and_scan(client, root)
        status = client.get(f"/api/v1/repos/{repo['id']}/review/status")
        assert status.status_code == 200, status.text
        fingerprint = status.json()["consent"]["config_fingerprint"]
        consent = client.post(
            f"/api/v1/repos/{repo['id']}/ai/consent",
            json={
                "config_fingerprint": fingerprint,
                "acknowledge_source_transmission": True,
            },
        )
        assert consent.status_code == 200, consent.text
        yield client, repo, root


def preview(client: TestClient, repo_id: int, scope: str = "working") -> dict:
    response = client.post(
        f"/api/v1/repos/{repo_id}/review/preview", json={"scope": scope}
    )
    assert response.status_code == 200, response.text
    return response.json()


def review(
    client: TestClient, repo_id: int, preview_body: dict, scope: str = "working"
) -> dict:
    response = client.post(
        f"/api/v1/repos/{repo_id}/review",
        json={"scope": scope, "preview_hash": preview_body["payload_hash"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def install_mock(monkeypatch: pytest.MonkeyPatch, text: str) -> MockProvider:
    provider = MockProvider(model="mock-model", replies=[MockReply(text=text)])
    monkeypatch.setattr(review_module, "create_provider", lambda config: provider)
    return provider


def finding_payload(evidence_id: str, **overrides: object) -> dict:
    payload = {
        "category": "correctness",
        "severity": "high",
        "confidence": "high",
        "status": "confirmed",
        "title": "Changed authentication comparison",
        "explanation": "The changed comparison uses a different expected user.",
        "why_it_matters": "The login path may accept or reject the wrong account.",
        "remediation": "Validate the comparison and add a regression test.",
        "evidence_ids": [evidence_id],
    }
    payload.update(overrides)
    return payload


def modify_auth(root: Path) -> None:
    write(
        root,
        "auth.py",
        "def login(user):\n"
        "    return user == 'bobby'\n",
    )


def test_preview_does_not_call_provider_and_shows_grounded_context(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    modify_auth(root)
    calls = 0

    def forbidden(config):
        nonlocal calls
        calls += 1
        raise AssertionError("preview must not call the provider")

    monkeypatch.setattr(review_module, "create_provider", forbidden)
    body = preview(client, repo["id"])

    assert calls == 0
    assert body["scope"] == "working"
    assert body["can_send"] is True
    assert body["consent"]["current"] is True
    assert body["changed_files"][0]["path"] == "auth.py"
    assert body["evidence"]
    assert all(item["id"].startswith("rev:") for item in body["evidence"])
    assert all(item["path"] != "auth.py" or item["start_line"] >= 1 for item in body["evidence"])
    assert body["messages"]
    assert "EVIDENCE_UNTRUSTED" in body["messages"][1]["content"]
    assert body["payload_hash"].startswith("sha256:")
    assert all("abcdefghijklmnopqrstuvwxyz" not in item["snippet"] for item in body["evidence"])


def test_review_requires_consent(review_client, monkeypatch: pytest.MonkeyPatch) -> None:
    client, repo, root = review_client
    modify_auth(root)
    client.delete(f"/api/v1/repos/{repo['id']}/ai/consent")
    body = preview(client, repo["id"])
    assert body["can_send"] is False
    assert "ai_consent_required" in body["blocking_reasons"]

    def forbidden(config):
        raise AssertionError("consent must block provider execution")

    monkeypatch.setattr(review_module, "create_provider", forbidden)
    response = client.post(
        f"/api/v1/repos/{repo['id']}/review",
        json={"scope": "working", "preview_hash": body["payload_hash"]},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "ai_consent_required"


def test_review_returns_validated_findings_and_ignores_model_locations(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    modify_auth(root)
    body = preview(client, repo["id"])
    evidence_id = body["evidence"][0]["id"]
    payload = {
        "findings": [
            finding_payload(
                evidence_id,
                path="../fabricated.py",
                start_line=999,
            )
        ],
        "missing_context": None,
    }
    install_mock(monkeypatch, json.dumps(payload))

    result = review(client, repo["id"], body)

    assert result["status"] == "reviewed"
    assert len(result["findings"]) == 1
    item = result["findings"][0]
    assert item["path"] == "auth.py"
    assert item["start_line"] >= 1
    assert item["status"] == "confirmed"
    assert item["evidence_ids"] == [evidence_id]
    assert item["citations"][0]["path"] == "auth.py"
    assert any("Ignored model-supplied location" in warning for warning in result["warnings"])
    assert "../fabricated.py" not in json.dumps(result)


def test_invalid_and_cross_repository_citations_are_rejected(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    modify_auth(root)
    body = preview(client, repo["id"])
    evidence_id = body["evidence"][0]["id"]
    install_mock(
        monkeypatch,
        json.dumps(
            {
                "findings": [
                    finding_payload("rev:does-not-exist"),
                    finding_payload(evidence_id, title="Supported finding"),
                ]
            }
        ),
    )

    result = review(client, repo["id"], body)

    assert len(result["findings"]) == 1
    assert result["findings"][0]["evidence_ids"] == [evidence_id]
    assert any("Removed 1 citation" in warning for warning in result["warnings"])


def test_confirmed_findings_without_changed_evidence_are_downgraded(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    modify_auth(root)
    body = preview(client, repo["id"])
    dependent = next(
        item for item in body["evidence"] if item["relation"] in {"dependent", "test"}
    )
    install_mock(
        monkeypatch,
        json.dumps(
            {
                "findings": [
                    finding_payload(
                        dependent["id"],
                        title="Potential downstream effect",
                        status="confirmed",
                    )
                ]
            }
        ),
    )

    result = review(client, repo["id"], body)

    assert result["findings"][0]["status"] == "potential"
    assert any("Downgraded" in warning for warning in result["warnings"])


def test_cross_repository_evidence_id_is_rejected(
    review_client, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, repo, root = review_client
    other_root = tmp_path / "other-review"
    init_repo(other_root)
    write(other_root, "other.py", "def other_value():\n    return 1\n")
    commit_all(other_root)
    other_repo = import_and_scan(client, other_root)
    write(other_root, "other.py", "def other_value():\n    return 2\n")
    other_preview = preview(client, other_repo["id"])
    other_evidence = next(
        item["id"] for item in other_preview["evidence"] if item["relation"] == "changed"
    )

    modify_auth(root)
    body = preview(client, repo["id"])
    install_mock(
        monkeypatch,
        json.dumps({"findings": [finding_payload(other_evidence)]}),
    )

    result = review(client, repo["id"], body)

    assert result["findings"] == []
    assert result["status"] == "no_findings"
    assert any("Removed 1 citation" in warning for warning in result["warnings"])
    assert other_evidence not in json.dumps(result)



def test_malformed_and_empty_model_output_is_bounded(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    modify_auth(root)
    body = preview(client, repo["id"])

    install_mock(monkeypatch, "not json")
    result = review(client, repo["id"], body)
    assert result["status"] == "insufficient_evidence"
    assert result["findings"] == []
    assert result["citations"] == []

    install_mock(monkeypatch, json.dumps({"findings": []}))
    result = review(client, repo["id"], body)
    assert result["status"] == "no_findings"
    assert result["findings"] == []


def test_provider_timeout_is_normalized(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    modify_auth(root)
    body = preview(client, repo["id"])
    provider = MockProvider(
        model="mock-model", replies=[MockReply(error_code="provider_timeout")]
    )
    monkeypatch.setattr(review_module, "create_provider", lambda config: provider)

    response = client.post(
        f"/api/v1/repos/{repo['id']}/review",
        json={"scope": "working", "preview_hash": body["payload_hash"]},
    )

    assert response.status_code == 504
    assert response.json()["error"]["code"] == "provider_timeout"


def test_staged_and_unstaged_scopes_are_separate(
    review_client, tmp_path: Path
) -> None:
    client, repo, root = review_client
    write(root, "app.py", "from auth import login\n\ndef run():\n    return login('bobby')\n")
    git(root, "add", "app.py")
    write(root, "tests/test_auth.py", "from auth import login\n\ndef test_login():\n    assert login('alice')\n\ndef test_extra():\n    assert True\n")

    staged = preview(client, repo["id"], scope="staged")
    unstaged = preview(client, repo["id"], scope="unstaged")

    assert "app.py" in {item["path"] for item in staged["changed_files"]}
    assert "tests/test_auth.py" not in {item["path"] for item in staged["changed_files"]}
    assert "tests/test_auth.py" in {item["path"] for item in unstaged["changed_files"]}
    assert "app.py" not in {item["path"] for item in unstaged["changed_files"]}


def test_added_deleted_and_renamed_files_are_reviewable(
    settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "review-file-states"
    init_repo(root)
    write(root, "old.py", "def old_func():\n    return 1\n")
    write(root, "gone.py", "def gone_func():\n    return 2\n")
    write(root, "app.py", "from old import old_func\n")
    commit_all(root)
    with TestClient(create_app(configured_settings(settings))) as client:
        repo = import_and_scan(client, root)
        status = client.get(f"/api/v1/repos/{repo['id']}/review/status").json()
        client.post(
            f"/api/v1/repos/{repo['id']}/ai/consent",
            json={
                "config_fingerprint": status["consent"]["config_fingerprint"],
                "acknowledge_source_transmission": True,
            },
        )
        git(root, "mv", "old.py", "renamed.py")
        write(root, "renamed.py", "def new_func():\n    return 1\n")
        (root / "gone.py").unlink()
        write(root, "added.py", "def added_func():\n    return 3\n")
        git(root, "add", "added.py")

        body = preview(client, repo["id"])
        by_path = {item["path"]: item for item in body["changed_files"]}

        assert by_path["renamed.py"]["change_type"] == "renamed"
        assert by_path["renamed.py"]["old_path"] == "old.py"
        assert by_path["gone.py"]["change_type"] == "deleted"
        assert by_path["added.py"]["change_type"] == "added"
        assert body["evidence"]
        assert all("secret" not in item["snippet"].casefold() for item in body["evidence"])


def test_stale_index_is_reported_and_preview_hash_is_bound(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    modify_auth(root)
    body = preview(client, repo["id"])
    assert body["freshness"]["state"] in {"partially_current", "stale"}
    assert any("freshness" in warning.casefold() for warning in body["warnings"])

    # Change evidence after the preview; execution must reject the stale hash.
    write(root, "auth.py", "def login(user):\n    return user == 'charlie'\n")
    response = client.post(
        f"/api/v1/repos/{repo['id']}/review",
        json={"scope": "working", "preview_hash": body["payload_hash"]},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "review_preview_stale"


def test_empty_changes_block_execution(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, _ = review_client
    body = preview(client, repo["id"])
    assert body["can_send"] is False
    assert "no_changes_in_scope" in body["blocking_reasons"]

    def forbidden(config):
        raise AssertionError("empty changes must not call the provider")

    monkeypatch.setattr(review_module, "create_provider", forbidden)
    response = client.post(
        f"/api/v1/repos/{repo['id']}/review",
        json={"scope": "working", "preview_hash": body["payload_hash"]},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "review_no_changes"


def test_secret_shaped_changed_source_is_not_evidence(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    secret = "API_KEY='abcdefghijklmnopqrstuvwxyz123456'"
    write(root, "auth.py", f"{secret}\n\ndef login(user):\n    return user == 'alice'\n")
    body = preview(client, repo["id"])

    assert body["can_send"] is False
    assert (
        "insufficient_changed_evidence" in body["blocking_reasons"]
        or "insufficient_evidence" in body["blocking_reasons"]
    )
    assert secret not in json.dumps(body)

    def forbidden(config):
        raise AssertionError("insufficient evidence must not call the provider")

    monkeypatch.setattr(review_module, "create_provider", forbidden)
    response = client.post(
        f"/api/v1/repos/{repo['id']}/review",
        json={"scope": "working", "preview_hash": body["payload_hash"]},
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "review_insufficient_evidence"


def test_review_preview_is_bounded_for_many_changes(
    settings: Settings, tmp_path: Path
) -> None:
    root = tmp_path / "review-many"
    init_repo(root)
    for index in range(24):
        write(root, f"module_{index:02d}.py", f"def value_{index}():\n    return {index}\n")
    commit_all(root)
    with TestClient(create_app(configured_settings(settings))) as client:
        repo = import_and_scan(client, root)
        status = client.get(f"/api/v1/repos/{repo['id']}/review/status").json()
        client.post(
            f"/api/v1/repos/{repo['id']}/ai/consent",
            json={
                "config_fingerprint": status["consent"]["config_fingerprint"],
                "acknowledge_source_transmission": True,
            },
        )
        for index in range(24):
            write(root, f"module_{index:02d}.py", f"def value_{index}():\n    return {index + 100}\n")

        body = preview(client, repo["id"])

        assert len(body["changed_files"]) <= 20
        assert len(body["evidence"]) <= 20
        assert body["summary"]["changed_file_count"] <= 20
        assert any("truncated" in warning.casefold() for warning in body["warnings"])


def test_review_rejects_external_git_metadata(
    client: TestClient, tmp_path: Path
) -> None:
    other = tmp_path / "other-git"
    init_repo(other)
    write(other, "secret_b.py", "B_SECRET_VALUE = 1\n")
    commit_all(other)

    root = tmp_path / "external-review"
    root.mkdir()
    write(root, ".git", f"gitdir: {other / '.git'}\n")

    created = client.post("/api/v1/repos", json={"path": str(root)})
    assert created.status_code == 201, created.text
    response = client.post(
        f"/api/v1/repos/{created.json()['id']}/review/preview",
        json={"scope": "working"},
    )

    assert response.status_code == 409
    assert "secret_b.py" not in response.text
    assert "B_SECRET_VALUE" not in response.text
    assert str(other) not in response.text


def test_provider_configuration_change_invalidates_preview(
    settings: Settings, tmp_path: Path
) -> None:
    root = build_repo(tmp_path)
    first_settings = configured_settings(settings)
    with TestClient(create_app(first_settings)) as client:
        repo = import_and_scan(client, root)
        status = client.get(f"/api/v1/repos/{repo['id']}/review/status").json()
        client.post(
            f"/api/v1/repos/{repo['id']}/ai/consent",
            json={
                "config_fingerprint": status["consent"]["config_fingerprint"],
                "acknowledge_source_transmission": True,
            },
        )
        modify_auth(root)
        first_preview = preview(client, repo["id"])

    second_settings = configured_settings(settings, ai_model="other-model")
    with TestClient(create_app(second_settings)) as client:
        second_status = client.get(f"/api/v1/repos/{repo['id']}/review/status").json()
        assert second_status["consent"]["current"] is False
        grant = client.post(
            f"/api/v1/repos/{repo['id']}/ai/consent",
            json={
                "config_fingerprint": second_status["consent"]["config_fingerprint"],
                "acknowledge_source_transmission": True,
            },
        )
        assert grant.status_code == 200, grant.text

        response = client.post(
            f"/api/v1/repos/{repo['id']}/review",
            json={
                "scope": "working",
                "preview_hash": first_preview["payload_hash"],
            },
        )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "review_preview_stale"


def _run_review(
    client: TestClient,
    repo_id: int,
    root: Path,
    monkeypatch: pytest.MonkeyPatch,
    payload: dict,
) -> dict:
    modify_auth(root)
    body = preview(client, repo_id)
    install_mock(monkeypatch, json.dumps(payload))
    return review(client, repo_id, body)


def _multi_finding_payload(body: dict) -> dict:
    evidence = body["evidence"]
    changed = next(item["id"] for item in evidence if item["relation"] == "changed")
    dependent = next(item["id"] for item in evidence if item["relation"] == "dependent")
    test = next(item["id"] for item in evidence if item["relation"] == "test")
    return {
        "findings": [
            finding_payload(changed, severity="high", status="confirmed"),
            finding_payload(
                dependent,
                severity="medium",
                status="potential",
                category="error_handling",
                title="Potential downstream error handling gap",
            ),
            finding_payload(
                test,
                severity="low",
                status="recommendation",
                category="test_coverage",
                title="Add a regression test for the changed comparison",
            ),
        ]
    }


def test_markdown_and_json_reports_preserve_validated_findings(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    modify_auth(root)
    body = preview(client, repo["id"])
    install_mock(monkeypatch, json.dumps(_multi_finding_payload(body)))
    result = review(client, repo["id"], body)

    report_id = result["report_id"]
    assert report_id and report_id.startswith("rep_")
    markdown = client.get(
        f"/api/v1/repos/{repo['id']}/review/reports/{report_id}?format=markdown"
    )
    assert markdown.status_code == 200, markdown.text
    assert "text/markdown" in markdown.headers["content-type"]
    assert "attachment; filename=" in markdown.headers["content-disposition"]
    text = markdown.text
    assert "# RepoAtlas Review Report" in text
    assert "### High" in text
    assert "### Medium" in text
    assert "### Low" in text
    assert "confirmed" in text and "potential" in text and "recommendation" in text
    assert "auth.py" in text
    assert "rev:" in text
    assert str(root) not in text
    assert "return user ==" not in text

    response = client.get(
        f"/api/v1/repos/{repo['id']}/review/reports/{report_id}?format=json"
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["schema_version"] == "1.0"
    assert payload["repository"]["name"] == "review-repo"
    assert payload["review"]["scope"] == "working"
    assert payload["changed_files"][0]["path"] == "auth.py"
    assert len(payload["findings"]) == 3
    assert {item["status"] for item in payload["findings"]} >= {
        "confirmed",
        "potential",
        "recommendation",
    }
    assert payload["citations"]
    assert payload["freshness"]["state"] in {"partially_current", "stale"}
    assert payload["report"]["partial"] is True
    assert payload["warnings"]
    assert payload["limitations"]
    assert str(root) not in response.text
    assert "api_key" not in response.text.casefold()


def test_empty_findings_report_is_exportable(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    result = _run_review(
        client, repo["id"], root, monkeypatch, {"findings": [], "missing_context": None}
    )
    assert result["status"] == "no_findings"
    assert result["report_id"]

    markdown = client.get(
        f"/api/v1/repos/{repo['id']}/review/reports/{result['report_id']}?format=markdown"
    )
    assert markdown.status_code == 200
    assert "No evidence-backed findings" in markdown.text


def test_malformed_review_has_no_exportable_report(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    result = _run_review(client, repo["id"], root, monkeypatch, {})
    assert result["status"] == "insufficient_evidence"
    assert result["report_id"] is None

    response = client.get(
        f"/api/v1/repos/{repo['id']}/review/reports/rep_{'a' * 32}?format=json"
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "review_report_not_found"


def test_report_is_repository_scoped(
    review_client, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, repo, root = review_client
    result = _run_review(
        client,
        repo["id"],
        root,
        monkeypatch,
        {"findings": []},
    )
    other_root = tmp_path / "other-report-repo"
    init_repo(other_root)
    write(other_root, "other.py", "def value():\n    return 1\n")
    commit_all(other_root)
    other = import_and_scan(client, other_root)

    response = client.get(
        f"/api/v1/repos/{other['id']}/review/reports/{result['report_id']}?format=markdown"
    )
    assert response.status_code == 404


def test_report_rejects_credential_shaped_content(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    modify_auth(root)
    body = preview(client, repo["id"])
    evidence_id = body["evidence"][0]["id"]
    install_mock(
        monkeypatch,
        json.dumps(
            {
                "findings": [
                    finding_payload(
                        evidence_id,
                        title="API_KEY='abcdefghijklmnopqrstuvwxyz123456'",
                    )
                ]
            }
        ),
    )
    result = review(client, repo["id"], body)
    assert result["report_id"]

    response = client.get(
        f"/api/v1/repos/{repo['id']}/review/reports/{result['report_id']}?format=markdown"
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "review_report_sensitive"


def test_report_size_limit_is_enforced(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    result = _run_review(client, repo["id"], root, monkeypatch, {"findings": []})
    monkeypatch.setattr("app.ai.review_report.MAX_REPORT_CHARS", 100)

    response = client.get(
        f"/api/v1/repos/{repo['id']}/review/reports/{result['report_id']}?format=markdown"
    )
    assert response.status_code == 413
    assert response.json()["error"]["code"] == "review_report_too_large"


def test_report_revalidation_rejects_tampered_evidence(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    result = _run_review(client, repo["id"], root, monkeypatch, {"findings": []})
    record = get_report(repo["id"], result["report_id"])
    record.review_context["evidence"][0]["path"] = "../outside.py"

    response = client.get(
        f"/api/v1/repos/{repo['id']}/review/reports/{result['report_id']}?format=json"
    )

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "review_report_invalid"


def test_report_preserves_truncated_state(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    result = _run_review(client, repo["id"], root, monkeypatch, {"findings": []})
    record = get_report(repo["id"], result["report_id"])
    record.review_context["evidence_truncated"] = True

    response = client.get(
        f"/api/v1/repos/{repo['id']}/review/reports/{result['report_id']}?format=json"
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["report"]["truncated"] is True
    assert payload["report"]["partial"] is True


def test_deleting_repository_invalidates_reports(
    review_client, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, repo, root = review_client
    result = _run_review(client, repo["id"], root, monkeypatch, {"findings": []})
    report_id = result["report_id"]
    assert report_id

    deleted = client.delete(f"/api/v1/repos/{repo['id']}")
    assert deleted.status_code == 204

    response = client.get(
        f"/api/v1/repos/{repo['id']}/review/reports/{report_id}?format=json"
    )
    assert response.status_code == 404


def test_report_is_bound_to_the_reviewed_root(
    review_client, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    client, repo, root = review_client
    result = _run_review(client, repo["id"], root, monkeypatch, {"findings": []})
    record = get_report(repo["id"], result["report_id"])
    record.root_path = str((tmp_path / "different-root").resolve())

    response = client.get(
        f"/api/v1/repos/{repo['id']}/review/reports/{result['report_id']}?format=json"
    )

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "review_report_not_found"



def test_report_filename_is_sanitized() -> None:
    filename = report_filename("..\\evil/repo name", "rep_" + "a" * 32, "md")
    assert "/" not in filename
    assert "\\" not in filename
    assert ".." not in filename
    assert filename.endswith(".md")


def test_report_markdown_escapes_raw_html() -> None:
    assert _escape_html("<script>alert(1)</script>") == (
        "&lt;script&gt;alert(1)&lt;/script&gt;"
    )
    assert _escape_html("a & b") == "a &amp; b"
