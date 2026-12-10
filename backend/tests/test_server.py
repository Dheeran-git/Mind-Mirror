"""The HTTP surface: what the server will and will not hand out or accept."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend import main
from backend.main import app
from backend.schemas import MAX_CODE_CHARS

client = TestClient(app)


@pytest.fixture()
def build_folder(tmp_path, monkeypatch) -> Path:
    """A stand-in for frontend/dist with a secret sitting just outside it."""
    dist = tmp_path / "frontend" / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<html>app</html>", encoding="utf-8")
    (dist / "favicon.svg").write_text("<svg/>", encoding="utf-8")
    (dist / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=sk-ant-secret", encoding="utf-8")
    monkeypatch.setattr(main, "_FRONT_DIST", dist.resolve())
    return dist.resolve()


def test_static_fallback_serves_files_of_the_build(build_folder):
    assert main._front_file("favicon.svg") == build_folder / "favicon.svg"
    assert main._front_file("assets/app.js") == build_folder / "assets" / "app.js"
    assert main._front_file("assets/../favicon.svg") == build_folder / "favicon.svg"


@pytest.mark.parametrize("attack", [
    "../../.env",
    "..\\..\\.env",
    "assets/../../../.env",
    "assets/../../../../../../../../etc/hostname",
    "/etc/hostname",
    "..",
    "",
    ".",
    "assets",                       # a folder, not a file
    "missing.txt",
    "bad\x00name",
    "a" * 5000,
])
def test_static_fallback_never_reads_outside_the_build(build_folder, attack):
    assert main._front_file(attack) is None


def test_static_fallback_refuses_an_absolute_path_to_the_secret(build_folder):
    secret = build_folder.parent.parent / ".env"
    assert secret.is_file()
    assert main._front_file(str(secret)) is None


@pytest.mark.parametrize("url", [
    "/..%2f..%2fbackend/config.py",
    "/%2e%2e/%2e%2e/backend/config.py",
    "/..%2f..%2f.env.example",
    "/assets/..%2f..%2f..%2fbackend/config.py",
])
def test_no_url_serves_the_projects_own_files(url):
    """Whether or not a frontend build is present, source files and settings
    must not be downloadable: the answer is the app page or a 404."""
    r = client.get(url)
    assert "Runtime configuration for MindMirror" not in r.text
    assert "ANTHROPIC_API_KEY" not in r.text
    assert r.status_code in (200, 404)
    if r.status_code == 200:
        assert "text/html" in r.headers["content-type"]


def test_an_unknown_api_path_is_a_json_404_not_the_app_page():
    r = client.get("/api/does-not-exist")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")


# ---------------------------------------------------------------- limits

def test_code_over_the_size_limit_is_rejected_with_a_clear_reason():
    r = client.post("/api/analyze", json={"code": "x" * (MAX_CODE_CHARS + 1)})
    assert r.status_code == 422
    assert "at most" in r.text


def test_code_at_the_size_limit_is_accepted():
    r = client.post("/api/analyze", json={"code": "#" * MAX_CODE_CHARS, "author": "limit_tester"})
    assert r.status_code == 200
    assert r.json()["final_action"] == "PASS"


@pytest.mark.parametrize("owner,repo", [
    ("octo/../../user", "repo"),
    ("octo", "repo/contents/../../../user"),
    ("octo", ".."),
    ("octo", "repo?ref=x"),
    ("oc to", "repo"),
    ("", "repo"),
])
def test_github_names_that_could_change_the_api_path_are_rejected(owner, repo, monkeypatch):
    monkeypatch.setattr(main.config, "GITHUB_ENABLED", True)
    for path in ("/api/github/analyze-commit", "/api/github/visualize-repo", "/api/github/deployments"):
        r = client.post(path, json={"owner": owner, "repo": repo}, headers={"Authorization": "Bearer t"})
        assert r.status_code == 422, (path, r.status_code)


@pytest.mark.parametrize("file", ["../../x.py", "/etc/passwd", "a/../b.py", "a\\b.py", ""])
def test_autofix_refuses_a_file_path_that_leaves_the_repository(file, monkeypatch):
    monkeypatch.setattr(main.config, "GITHUB_ENABLED", True)
    r = client.post(
        "/api/github/create-autofix-pr",
        json={"owner": "octo", "repo": "demo", "title": "Fix", "body": "b", "file": file,
              "old_line": "a", "new_line": "b", "line": 1},
        headers={"Authorization": "Bearer t"},
    )
    assert r.status_code == 422
