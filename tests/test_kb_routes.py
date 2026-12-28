"""Note bases go through the same route code as projects (app/api/scope_*.py,
mounted under both prefixes). These pin the note-base side: its own access
rules and its one difference, that it holds notes only.
Run with:
    uv run pytest
"""

from fastapi.testclient import TestClient

from app import main

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _login(user):
    client = TestClient(main.app)
    client.__enter__()
    client.post("/api/login", json={"username": user})
    return client


def _kb(client, name):
    res = client.post("/api/knowledge-bases", json={"name": name})
    assert res.status_code == 200, res.text
    return res.json()["slug"]


def test_note_base_content_routes():
    client = _login("kb-owen")
    with client:
        slug = _kb(client, "KB routes")
        base = f"/api/knowledge-bases/{slug}"
        note = client.post(f"{base}/items", json={"type": "knowledge", "title": "A note", "tags": ["t1"]})
        assert note.status_code == 200, note.text
        note_id = note.json()["id"]
        assert [i["id"] for i in client.get(f"{base}/items").json()] == [note_id]

        item = client.get(f"{base}/items/{note_id}").json()
        assert item["permissions"]["can_edit_body"] is True
        saved = client.put(f"{base}/items/{note_id}", json={"body": item["body"] + "\nmore\n", "base_version": item["version"]})
        assert saved.status_code == 200, saved.text
        assert len(client.get(f"{base}/items/{note_id}/history").json()) >= 2
        assert client.get(f"{base}/tags").json() == ["t1"]

        assert client.post(f"{base}/folders", json={"path": "papers"}).status_code == 200
        assert "papers" in [f["path"] for f in client.get(f"{base}/folders").json()]
        moved = client.put(f"{base}/items/{note_id}/folder", json={"folder": "papers"})
        assert moved.status_code == 200, moved.text

        up = client.post(f"{base}/attachments", data={"folder": "papers"}, files={"file": ("dot.png", PNG)})
        assert up.status_code == 200, up.text
        got = client.get(f"{base}/attachments/{up.json()['filename']}?folder=papers")
        assert got.status_code == 200 and got.headers["content-type"] == "image/png"

        assert client.delete(f"{base}/items/{note_id}").status_code == 200


def test_note_base_refuses_tasks():
    client = _login("kb-owen")
    with client:
        slug = _kb(client, "KB no tasks")
        res = client.post(f"/api/knowledge-bases/{slug}/items", json={"type": "task", "title": "Nope"})
        assert res.status_code == 400


def test_note_base_access_rules():
    owner = _login("kb-owen")
    with owner:
        slug = _kb(owner, "KB closed")
        owner.post(f"/api/knowledge-bases/{slug}/members", json={"username": "kb-gus", "role": "guest"})
    guest = _login("kb-gus")
    with guest:
        assert guest.get(f"/api/knowledge-bases/{slug}/items").status_code == 200
        res = guest.post(f"/api/knowledge-bases/{slug}/items", json={"type": "knowledge", "title": "x"})
        assert res.status_code == 403
    outsider = _login("kb-mallory")
    with outsider:
        assert outsider.get(f"/api/knowledge-bases/{slug}/items").status_code == 403
    assert TestClient(main.app).get("/api/knowledge-bases/nope/items").status_code == 401
