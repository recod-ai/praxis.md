"""Submodule folders show what was pushed straight to Forgejo: the listing
syncs the local checkout first (app/submodules.py sync_checkout, main.py
_list_submodule_files), and the clone URLs come in both https and ssh.
Forgejo itself is faked with a local bare repo. Run with:
    uv run --with pytest pytest
"""

import subprocess

from fastapi.testclient import TestClient

from app import config, forgejo, git_store, main, submodules


def _git(cwd, *args):
    subprocess.run(["git", "-c", "protocol.file.allow=always", "-c", "user.name=t", "-c", "user.email=t@t", *args],
                   cwd=cwd, check=True, capture_output=True)


def _push_file(bare, tmp_path, name, text):
    work = tmp_path / f"work-{name.replace('/', '_')}"
    subprocess.run(["git", "clone", "-q", str(bare), str(work)], check=True, capture_output=True)
    (work / name).parent.mkdir(parents=True, exist_ok=True)
    (work / name).write_text(text)
    _git(work, "add", "-A")
    _git(work, "commit", "-q", "-m", f"add {name}")
    _git(work, "push", "-q", "origin", "HEAD")


def _setup(tmp_path, monkeypatch):
    bare = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
    _push_file(bare, tmp_path, "README.md", "first")

    client = TestClient(main.app)
    with client:
        client.post("/api/login", json={"username": "owen"})
        slug = client.post("/api/projects", json={"name": "Sub lab"}).json()["slug"]
    scope_dir = config.project_dir(slug)
    content_dir, git_root = config.resolve_scope(scope_dir)
    root = main._notes_root(content_dir)
    root.mkdir(parents=True, exist_ok=True)
    relpath = str((root / "repo").relative_to(git_root))
    _git(git_root, "submodule", "add", str(bare), relpath)
    config.register_submodule(root, "repo", "owen", "https://archeion.example/praxis-submodules/project-x-repo.git")

    class FakeResponse:
        def raise_for_status(self): pass
        def json(self): return {"default_branch": "main"}

    monkeypatch.setattr(submodules, "ARCHEION_URL", "http://forgejo:3000")
    monkeypatch.setattr(submodules, "SUBMODULES_ORG", "praxis-submodules")
    monkeypatch.setattr(submodules, "ADMIN_USERNAME", "admin")
    monkeypatch.setattr(submodules, "ADMIN_PASSWORD", "secret")
    monkeypatch.setattr(submodules, "PUBLIC_URL", "https://archeion.example")
    monkeypatch.setattr(submodules, "_admin_api", lambda *a, **k: FakeResponse())
    monkeypatch.setattr(forgejo, "authenticated_clone_url", lambda *a, **k: str(bare))
    monkeypatch.setattr(submodules, "SYNC_INTERVAL_SECONDS", 0)
    return client, slug, bare


def test_files_pushed_to_forgejo_show_up_and_link_to_it(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    with client:
        first = client.get(f"/api/projects/{slug}/submodule-files", params={"folder": "repo"}).json()
        assert [e["name"] for e in first["entries"]] == ["README.md"]
        assert first["sync_error"] is None and first["branch"] == "main"

        _push_file(bare, tmp_path, "notes/paper.md", "pushed from archeion")
        second = client.get(f"/api/projects/{slug}/submodule-files", params={"folder": "repo"}).json()
        names = [(e["kind"], e["name"]) for e in second["entries"]]
        assert names == [("dir", "notes"), ("file", "README.md")]  # dirs first
        notes = next(e for e in second["entries"] if e["name"] == "notes")
        assert notes["web_url"] == "https://archeion.example/praxis-submodules/project-x-repo/src/branch/main/notes"

        inner = client.get(f"/api/projects/{slug}/submodule-files", params={"folder": "repo/notes"}).json()
        assert [e["name"] for e in inner["entries"]] == ["paper.md"]
        assert inner["entries"][0]["web_url"].endswith("/src/branch/main/notes/paper.md")


def test_unreachable_forgejo_still_lists_the_last_checkout(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(forgejo, "authenticated_clone_url", lambda *a, **k: str(tmp_path / "does-not-exist.git"))
    with client:
        data = client.get(f"/api/projects/{slug}/submodule-files", params={"folder": "repo"}).json()
    assert [e["name"] for e in data["entries"]] == ["README.md"]
    assert data["sync_error"] and "secret" not in data["sync_error"]


def test_only_submodule_folders_and_never_outside_the_checkout(tmp_path, monkeypatch):
    client, slug, _ = _setup(tmp_path, monkeypatch)
    with client:
        assert client.get(f"/api/projects/{slug}/submodule-files", params={"folder": "plain"}).status_code == 404
        assert client.get(f"/api/projects/{slug}/submodule-files", params={"folder": "repo/../.."}).status_code in (200, 404)
        assert client.get(f"/api/projects/{slug}/submodule-files", params={"folder": "repo/nope"}).status_code == 404
        listing = client.get(f"/api/projects/{slug}/submodule-files", params={"folder": "repo/../../.."}).json()
        assert all(e["name"] != ".git" for e in listing["entries"])


def test_ssh_clone_url_forms(monkeypatch):
    https = "https://archeion.example/praxis-submodules/r.git"
    monkeypatch.setattr(submodules, "SSH_PORT", "22")
    assert submodules.ssh_clone_url(https) == "git@archeion.example:praxis-submodules/r.git"
    monkeypatch.setattr(submodules, "SSH_PORT", "2222")
    assert submodules.ssh_clone_url(https) == "ssh://git@archeion.example:2222/praxis-submodules/r.git"
    assert submodules.ssh_clone_url("") == ""
