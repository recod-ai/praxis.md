"""Submodule folders show what was pushed straight to Forgejo: the listing
syncs the local checkout first (app/submodules.py sync_checkout, main.py
_list_submodule_files), and the clone URLs come in both https and ssh.
Forgejo itself is faked with a local bare repo. Run with:
    uv run --with pytest pytest
"""

import subprocess

from fastapi.testclient import TestClient

from app import config, forgejo, git_store, main, submodules
from app.domain import common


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
    root = common._notes_root(content_dir)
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


def test_concurrent_edits_to_different_lines_are_merged(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    _push_file(bare, tmp_path, "notes.md", "one\ntwo\nthree\n")
    with client:
        _text, version = _open_md(client, slug, "repo/notes.md")
        _push_file(bare, tmp_path, "notes.md", "ONE\ntwo\nthree\n")            # someone else, top line
        res = client.put(f"/api/projects/{slug}/submodule-file", json={"path": "repo/notes.md", "content": "one\ntwo\nTHREE\n", "base": version})
        assert res.status_code == 200 and res.json()["merged"] is True
        assert res.json()["body"] == "ONE\ntwo\nTHREE\n"
        assert _head_of(bare) == "owen|Merge concurrent edits to notes.md"
        assert _open_md(client, slug, "repo/notes.md")[0] == "ONE\ntwo\nTHREE\n"


def test_overlapping_edits_come_back_as_a_conflict_with_markers_and_push_nothing(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    with client:
        _text, version = _open_md(client, slug, "repo/README.md")
        _push_file(bare, tmp_path, "README.md", "someone else's edit")
        res = client.put(f"/api/projects/{slug}/submodule-file", json={"path": "repo/README.md", "content": "mine", "base": version})
        assert res.status_code == 409
        detail = res.json()["detail"]
        assert detail["conflict"] is True and "<<<<<<<" in detail["merged_body"] and "someone else's edit" in detail["merged_body"] and "mine" in detail["merged_body"]
        assert detail["version"] == _open_md(client, slug, "repo/README.md")[1]     # the version to save against next
        assert _head_of(bare).endswith("add README.md")                             # nothing of ours was pushed


def test_a_base_version_that_is_gone_asks_for_a_reload(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    with client:
        _open_md(client, slug, "repo/README.md")
        res = client.put(f"/api/projects/{slug}/submodule-file", json={"path": "repo/README.md", "content": "x", "base": "0" * 40})
        assert res.status_code == 409 and "reload" in res.json()["detail"]["reason"]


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


def _entries(client, slug, folder="repo"):
    return client.get(f"/api/projects/{slug}/submodule-files", params={"folder": folder}).json()["entries"]


def test_create_note_and_folder_upload_move_and_delete_are_commits_on_the_repository(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    base = f"/api/projects/{slug}/submodule-entries"
    with client:
        assert client.post(base, json={"path": "repo/ideas.md", "kind": "note", "content": "# Ideas\n"}).status_code == 200
        assert _head_of(bare) == "owen|Add ideas.md"
        assert client.post(base, json={"path": "repo/ideas.md", "kind": "note"}).status_code == 400                 # already exists
        assert client.post(base, json={"path": "repo/notes.txt", "kind": "note"}).status_code == 400               # not .md

        assert client.post(base, json={"path": "repo/papers", "kind": "folder"}).status_code == 200
        assert ("dir", "papers") in [(e["kind"], e["name"]) for e in _entries(client, slug)]   # shown though empty (.gitkeep)

        up = client.post(f"/api/projects/{slug}/submodule-upload", data={"folder": "repo/papers"}, files={"file": ("a b.pdf", b"%PDF-1.4", "application/pdf")})
        assert up.status_code == 200 and up.json()["name"] == "a b.pdf"
        again = client.post(f"/api/projects/{slug}/submodule-upload", data={"folder": "repo/papers"}, files={"file": ("a b.pdf", b"%PDF-1.4", "application/pdf")})
        assert again.json()["name"] == "a b-1.pdf"
        assert client.post(f"/api/projects/{slug}/submodule-upload", data={"folder": "repo"}, files={"file": ("run.sh", b"x", "text/plain")}).status_code == 400

        # rename, and move into a folder
        assert client.post(f"{base}/move", json={"path": "repo/ideas.md", "to": "repo/thoughts.md"}).status_code == 200
        assert client.post(f"{base}/move", json={"path": "repo/thoughts.md", "to": "repo/papers/thoughts.md"}).status_code == 200
        assert [e["name"] for e in _entries(client, slug, "repo/papers")] == ["a b-1.pdf", "a b.pdf", "thoughts.md"]
        assert client.post(f"{base}/move", json={"path": "repo/papers/thoughts.md", "to": "repo/papers/thoughts.txt"}).status_code == 400   # extension kept
        assert client.post(f"{base}/move", json={"path": "repo/papers", "to": "repo/papers/inner"}).status_code == 400                   # not into itself

        # delete a file, then the folder
        assert client.delete(base, params={"path": "repo/papers/a b.pdf"}).status_code == 200
        assert client.delete(base, params={"path": "repo/papers"}).status_code == 200
        assert "papers" not in [e["name"] for e in _entries(client, slug)]


def test_deleting_a_folder_that_holds_files_praxis_hides_is_refused(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    _push_file(bare, tmp_path, "proj/notes.md", "n")
    _push_file(bare, tmp_path, "proj/main.py", "print(1)")
    with client:
        _open_md(client, slug, "repo/README.md")
        res = client.delete(f"/api/projects/{slug}/submodule-entries", params={"path": "repo/proj"})
        assert res.status_code == 400 and "main.py" in res.json()["detail"]
        assert "proj" in [e["name"] for e in _entries(client, slug)]


def test_listing_says_who_last_changed_each_entry(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    with client:
        client.post(f"/api/projects/{slug}/submodule-entries", json={"path": "repo/mine.md", "kind": "note", "content": "x"})
        by_name = {e["name"]: e for e in _entries(client, slug)}
        assert by_name["mine.md"]["author"] == "owen" and by_name["mine.md"]["modified"]
        assert by_name["README.md"]["author"] == "t"      # pushed straight to the repo by someone else


def test_workspace_routes_refuse_to_write_inside_a_submodule_folder(tmp_path, monkeypatch):
    client, slug, _ = _setup(tmp_path, monkeypatch)
    with client:
        item = client.post(f"/api/projects/{slug}/items", json={"type": "knowledge", "title": "Loose"}).json()["id"]
        assert client.post(f"/api/projects/{slug}/items", json={"type": "knowledge", "title": "In", "folder": "repo"}).status_code == 400
        assert client.post(f"/api/projects/{slug}/folders", json={"path": "repo/sub"}).status_code == 400
        assert client.put(f"/api/projects/{slug}/items/{item}/folder", json={"folder": "repo"}).status_code == 400
        res = client.post(f"/api/projects/{slug}/attachments", data={"folder": "repo"}, files={"file": ("a.pdf", b"%PDF", "application/pdf")})
        assert res.status_code == 400


def test_a_repo_note_has_a_history_and_restoring_is_a_new_commit(tmp_path, monkeypatch):
    client, slug, bare = _setup(tmp_path, monkeypatch)
    with client:
        _text, version = _open_md(client, slug, "repo/README.md")
        client.put(f"/api/projects/{slug}/submodule-file", json={"path": "repo/README.md", "content": "second", "base": version})
        history = client.get(f"/api/projects/{slug}/submodule-history", params={"path": "repo/README.md"}).json()
        assert [c["message"] for c in history] == ["Edit README.md", "add README.md"]
        assert history[0]["author"] == "owen" and history[0]["date"]

        res = client.post(f"/api/projects/{slug}/submodule-history/restore", json={"path": "repo/README.md", "sha": history[1]["sha"]})
        assert res.status_code == 200
        assert _open_md(client, slug, "repo/README.md")[0] == "first"
        assert _head_of(bare) == "owen|Edit README.md"
        assert len(client.get(f"/api/projects/{slug}/submodule-history", params={"path": "repo/README.md"}).json()) == 3

        assert client.post(f"/api/projects/{slug}/submodule-history/restore", json={"path": "repo/README.md", "sha": "nope; rm"}).status_code == 400
        assert client.get(f"/api/projects/{slug}/submodule-history", params={"path": "repo/../../x.md"}).status_code == 404
