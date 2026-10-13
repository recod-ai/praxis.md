"""Renaming a folder (main.py's _rename_folder and the PUT .../folders/
{path}/name routes). Run with:
    uv run --with pytest pytest
"""

from fastapi.testclient import TestClient

from app import main


def _client(username="owen"):
    client = TestClient(main.app)
    client.__enter__()
    client.post("/api/login", json={"username": username})
    return client


def test_folder_names_keep_their_spaces():
    client = _client()
    with client:
        slug = client.post("/api/projects", json={"name": "Spaced lab"}).json()["slug"]
        r = client.post(f"/api/projects/{slug}/folders", json={"path": "Lab  meetings/2026 Q1"})
        assert r.status_code == 200, r.text
        assert r.json()["path"] == "Lab meetings/2026 Q1"


def test_renaming_a_folder_moves_its_notes_subfolders_and_attachment_links():
    client = _client()
    with client:
        slug = client.post("/api/projects", json={"name": "Rename lab"}).json()["slug"]
        client.post(f"/api/projects/{slug}/folders", json={"path": "drafts/old"})
        note_id = client.post(f"/api/projects/{slug}/items", json={"type": "knowledge", "title": "Plan", "folder": "drafts"}).json()["id"]
        item = client.get(f"/api/projects/{slug}/items/{note_id}").json()
        body = item["body"] + f"\n![fig](/api/projects/{slug}/attachments/fig.png?folder=drafts%2Fold)\n"
        r = client.put(f"/api/projects/{slug}/items/{note_id}", json={"body": body})
        assert r.status_code == 200, r.text

        r = client.put(f"/api/projects/{slug}/folders/drafts/name", json={"name": "Final papers"})
        assert r.status_code == 200, r.text
        assert r.json()["path"] == "Final papers"

        paths = {f["path"] for f in client.get(f"/api/projects/{slug}/folders").json()}
        assert paths == {"Final papers", "Final papers/old"}
        note = client.get(f"/api/projects/{slug}/items/{note_id}").json()
        assert "folder=Final%20papers%2Fold" in note["body"]
        items = client.get(f"/api/projects/{slug}/items").json()
        assert next(i for i in items if i["id"] == note_id)["folder"] == "Final papers"


def test_renaming_onto_an_existing_folder_is_refused():
    client = _client()
    with client:
        slug = client.post("/api/projects", json={"name": "Clash lab"}).json()["slug"]
        client.post(f"/api/projects/{slug}/folders", json={"path": "a"})
        client.post(f"/api/projects/{slug}/folders", json={"path": "b"})
        r = client.put(f"/api/projects/{slug}/folders/a/name", json={"name": "b"})
        assert r.status_code == 409


def test_only_the_owner_or_an_admin_can_rename_a_folder():
    client = _client()
    with client:
        slug = client.post("/api/projects", json={"name": "Owned lab"}).json()["slug"]
        client.post(f"/api/projects/{slug}/members", json={"username": "ana", "role": "editor"})
        client.post(f"/api/projects/{slug}/folders", json={"path": "mine"})
    ana = _client("ana")
    with ana:
        r = ana.put(f"/api/projects/{slug}/folders/mine/name", json={"name": "hers"})
        assert r.status_code == 403
