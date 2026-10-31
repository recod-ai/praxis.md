"""Deleting a whole project or note base (main.py's _delete_project /
_delete_kb, DELETE /api/projects/{slug} and /api/knowledge-bases/{slug}).
Run with:
    uv run --with pytest pytest
"""

from fastapi.testclient import TestClient

from app import config, git_store, main, vault


def _client(user="owen"):
    client = TestClient(main.app)
    client.__enter__()
    client.post("/api/login", json={"username": user})
    return client


def _committed_paths():
    return git_store.repo(config.WORKSPACE_DIR).git.ls_files().splitlines()


def test_deleting_a_project_takes_its_files_now_and_requests_with_it():
    client = _client()
    with client:
        slug = client.post("/api/projects", json={"name": "Doomed lab"}).json()["slug"]
        client.put(f"/api/projects/{slug}/workflow", json={"research": False})
        client.post(f"/api/projects/{slug}/members", json={"username": "ana", "role": "editor"})
        task_id = client.post(f"/api/projects/{slug}/items", json={"type": "task", "title": "Leftover", "assigned_to": ["ana"]}).json()["id"]
        client.post("/api/me/now", json={"project": slug, "task_id": task_id})

        ana = _client("ana")
        with ana:
            ana.post(f"/api/projects/{slug}/items/{task_id}/status-requests", json={"to_status": "done"})
            assert ana.request("DELETE", f"/api/projects/{slug}", json={"confirm": "Doomed lab"}).status_code == 403  # editors can't

        assert client.request("DELETE", f"/api/projects/{slug}", json={"confirm": "doomed"}).status_code == 400  # name must match
        assert config.project_dir(slug).exists()

        res = client.request("DELETE", f"/api/projects/{slug}", json={"confirm": " Doomed lab "})
        assert res.status_code == 200, res.text
        assert not config.project_dir(slug).exists()
        assert not any(p.startswith(f"projects/{slug}/") for p in _committed_paths())
        assert git_store.repo(config.WORKSPACE_DIR).head.commit.message == f"Delete project {slug}"
        assert all(p["slug"] != slug for p in client.get("/api/projects").json())
        assert client.get(f"/api/projects/{slug}/items").status_code == 404
        assert all(e["project"] != slug for e in client.get("/api/me/now").json()["items"])
        assert all(r["project"] != slug for r in client.get("/api/me/requests").json()["received"])

        # the slug is free again
        assert client.post("/api/projects", json={"name": "Doomed lab"}).json()["slug"] == slug


def test_a_personal_project_cant_be_deleted():
    client = _client("pia")
    with client:
        slug = client.get("/api/me/personal-project").json()["slug"]
        res = client.request("DELETE", f"/api/projects/{slug}", json={"confirm": "Personal tasks"})
        assert res.status_code == 400
        assert config.project_dir(slug).exists()


def test_a_locked_encrypted_project_can_be_deleted_without_its_password():
    client = _client()
    with client:
        slug = client.post("/api/projects", json={"name": "Secret lab"}).json()["slug"]
        assert client.post(f"/api/projects/{slug}/encrypt").status_code == 200
        assert vault.has_vault(slug)
        res = client.request("DELETE", f"/api/projects/{slug}", json={"confirm": "Secret lab"})
        assert res.status_code == 200, res.text
        assert not config.project_dir(slug).exists()


def test_an_open_encrypted_project_is_discarded_not_resealed():
    client = _client()
    with client:
        slug = client.post("/api/projects", json={"name": "Open secret"}).json()["slug"]
        secret = client.post(f"/api/projects/{slug}/encrypt").json()["secret"]
        client.post(f"/api/projects/{slug}/unlock", json={"secret": secret})
        scratch = vault.active_dir(slug)
        assert scratch and scratch.exists()
        assert client.request("DELETE", f"/api/projects/{slug}", json={"confirm": "Open secret"}).status_code == 200
        assert not vault.is_open(slug)
        assert not scratch.exists()
        assert not config.project_dir(slug).exists()


def test_deleting_a_note_base():
    client = _client()
    with client:
        slug = client.post("/api/knowledge-bases", json={"name": "Old notes"}).json()["slug"]
        client.post(f"/api/knowledge-bases/{slug}/items", json={"type": "knowledge", "title": "A note"})
        client.post(f"/api/knowledge-bases/{slug}/members", json={"username": "ana", "role": "editor"})
        ana = _client("ana")
        with ana:
            assert ana.request("DELETE", f"/api/knowledge-bases/{slug}", json={"confirm": "Old notes"}).status_code == 403
        assert client.request("DELETE", f"/api/knowledge-bases/{slug}", json={"confirm": "Old notes"}).status_code == 200
        assert not config.kb_dir(slug).exists()
        assert all(k["slug"] != slug for k in client.get("/api/knowledge-bases").json())
