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
    work = tmp_path / f"work-{len(list(tmp_path.glob('work-*')))}"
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


def test_only_notes_pdfs_and_images_are_listed_and_pushes_show_up(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    with client:
        first = client.get(f"/api/projects/{slug}/submodule-files", params={"folder": "repo"}).json()
        assert [(e["kind"], e["name"]) for e in first["entries"]] == [("md", "README.md")]
        assert first["sync_error"] is None and first["branch"] == "main"

        _push_file(bare, tmp_path, "notes/paper.md", "pushed from archeion")
        _push_file(bare, tmp_path, "src/main.py", "print(1)")          # hidden: not a note/pdf/image
        _push_file(bare, tmp_path, "fig/plot.png", "png")
        _push_file(bare, tmp_path, "data.csv", "a,b")                   # hidden
        second = client.get(f"/api/projects/{slug}/submodule-files", params={"folder": "repo"}).json()
        assert [(e["kind"], e["name"]) for e in second["entries"]] == [
            ("dir", "fig"), ("dir", "notes"), ("md", "README.md"),      # src/ has nothing to show, so it isn't listed
        ]
        inner = client.get(f"/api/projects/{slug}/submodule-files", params={"folder": "repo/notes"}).json()
        assert [(e["kind"], e["name"]) for e in inner["entries"]] == [("md", "paper.md")]


def test_files_are_served_inline_and_only_the_viewable_kinds(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    _push_file(bare, tmp_path, "notes/paper.md", "# hello")
    _push_file(bare, tmp_path, "x.svg", "<svg xmlns='http://www.w3.org/2000/svg'/>")
    _push_file(bare, tmp_path, "src/main.py", "print(1)")
    with client:
        client.get(f"/api/projects/{slug}/submodule-files", params={"folder": "repo"})  # syncs
        md = client.get(f"/api/projects/{slug}/submodule-file", params={"path": "repo/notes/paper.md"})
        assert md.status_code == 200 and md.text == "# hello" and md.headers["content-type"].startswith("text/markdown")
        svg = client.get(f"/api/projects/{slug}/submodule-file", params={"path": "repo/x.svg"})
        assert "sandbox" in svg.headers["content-security-policy"] and svg.headers["x-content-type-options"] == "nosniff"
        assert client.get(f"/api/projects/{slug}/submodule-file", params={"path": "repo/src/main.py"}).status_code == 404
        assert client.get(f"/api/projects/{slug}/submodule-file", params={"path": "repo/../../../etc/passwd"}).status_code == 404
        assert client.get(f"/api/projects/{slug}/submodule-file", params={"path": "plain/notes.md"}).status_code == 404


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


def _open_md(client, slug, path):
    client.get(f"/api/projects/{slug}/submodule-files", params={"folder": "repo"})  # syncs
    res = client.get(f"/api/projects/{slug}/submodule-file", params={"path": path})
    return res.text, res.headers["x-content-version"]


def _head_of(bare):
    out = subprocess.run(["git", "log", "-1", "--format=%an|%s"], cwd=bare, check=True, capture_output=True, text=True)
    return out.stdout.strip()


def test_editing_a_note_commits_it_to_the_repository_as_the_editor(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    with client:
        text, version = _open_md(client, slug, "repo/README.md")
        assert text == "first"
        res = client.put(f"/api/projects/{slug}/submodule-file", json={"path": "repo/README.md", "content": "second", "base": version})
        assert res.status_code == 200
        assert _head_of(bare) == "owen|Edit README.md"
        again, new_version = _open_md(client, slug, "repo/README.md")
        assert again == "second" and new_version == res.json()["version"] != version
        # the next edit builds on the new version
        assert client.put(f"/api/projects/{slug}/submodule-file", json={"path": "repo/README.md", "content": "third", "base": new_version}).status_code == 200


def test_edit_is_refused_when_the_file_changed_on_the_repository_meanwhile(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    with client:
        _text, version = _open_md(client, slug, "repo/README.md")
        _push_file(bare, tmp_path, "README.md", "someone else's edit")
        res = client.put(f"/api/projects/{slug}/submodule-file", json={"path": "repo/README.md", "content": "mine", "base": version})
        assert res.status_code == 409
        assert _head_of(bare).endswith("add README.md")            # nothing of ours was pushed
        assert _open_md(client, slug, "repo/README.md")[0] == "someone else's edit"


def test_rejected_push_leaves_no_local_commit_behind(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    hook = bare / "hooks" / "pre-receive"
    hook.write_text("#!/bin/sh\necho 'protected' >&2\nexit 1\n")
    hook.chmod(0o755)
    with client:
        text, version = _open_md(client, slug, "repo/README.md")
        res = client.put(f"/api/projects/{slug}/submodule-file", json={"path": "repo/README.md", "content": "nope", "base": version})
        assert res.status_code == 409 and "secret" not in res.text
        hook.unlink()
        assert _open_md(client, slug, "repo/README.md")[0] == "first"   # checkout mirrors the repo again


def test_only_existing_markdown_notes_can_be_edited(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    _push_file(bare, tmp_path, "fig.png", "png")
    with client:
        _open_md(client, slug, "repo/README.md")
        for path in ("repo/fig.png", "repo/new.md", "repo/../../x.md", "plain/a.md"):
            res = client.put(f"/api/projects/{slug}/submodule-file", json={"path": path, "content": "x", "base": "0"})
            assert res.status_code == 404, path
