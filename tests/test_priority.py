"""Task priority (app/main.py's _check_priority, create/header save, status-request
accept; config.PRIORITIES). Run with:
    uv run --with pytest pytest
"""

from fastapi.testclient import TestClient

from app import main


def _project():
    client = TestClient(main.app)
    with client:
        client.post("/api/login", json={"username": "owen"})
        slug = client.post("/api/projects", json={"name": "Priority lab"}).json()["slug"]
        client.put(f"/api/projects/{slug}/workflow", json={"research": False})  # a plain project — tasks need no investigation
    return client, slug


def _header(client, slug, task_id, **over):
    item = client.get(f"/api/projects/{slug}/items/{task_id}").json()["metadata"]
    body = {"tags": item.get("tags") or [], "parent": None, "status": item["status"],
            "due_date": None, "priority": item.get("priority"), "assigned_to": item.get("assigned_to") or []}
    body.update(over)
    return client.put(f"/api/projects/{slug}/items/{task_id}/header", json=body)


def test_priority_can_be_set_at_creation_and_read_back():
    client, slug = _project()
    with client:
        tid = client.post(f"/api/projects/{slug}/items", json={"type": "task", "title": "t", "priority": "high"}).json()["id"]
        items = client.get(f"/api/projects/{slug}/items").json()
        assert next(i for i in items if i["id"] == tid)["priority"] == "high"


def test_header_save_sets_changes_and_clears_priority():
    client, slug = _project()
    with client:
        tid = client.post(f"/api/projects/{slug}/items", json={"type": "task", "title": "t"}).json()["id"]
        assert _header(client, slug, tid, priority="urgent").status_code == 200
        assert client.get(f"/api/projects/{slug}/items/{tid}").json()["metadata"]["priority"] == "urgent"
        assert _header(client, slug, tid, priority="low").status_code == 200
        assert client.get(f"/api/projects/{slug}/items/{tid}").json()["metadata"]["priority"] == "low"
        assert _header(client, slug, tid, priority=None).status_code == 200
        assert "priority" not in client.get(f"/api/projects/{slug}/items/{tid}").json()["metadata"]


def test_an_unknown_priority_is_rejected_on_create_and_on_header_save():
    client, slug = _project()
    with client:
        assert client.post(f"/api/projects/{slug}/items", json={"type": "task", "title": "t", "priority": "whenever"}).status_code == 400
        tid = client.post(f"/api/projects/{slug}/items", json={"type": "task", "title": "t"}).json()["id"]
        assert _header(client, slug, tid, priority="whenever").status_code == 400


def test_accepting_a_status_request_keeps_the_priority():
    client, slug = _project()
    with client:
        client.post(f"/api/projects/{slug}/members", json={"username": "ana", "role": "editor"})
        tid = client.post(f"/api/projects/{slug}/items", json={"type": "task", "title": "t", "priority": "urgent", "assigned_to": ["ana"]}).json()["id"]
        ana = TestClient(main.app)
        with ana:
            ana.post("/api/login", json={"username": "ana"})
            r = ana.post(f"/api/projects/{slug}/items/{tid}/status-requests", json={"to_status": "review"})
            assert r.status_code == 200, r.text
        received = [r for r in client.get("/api/me/requests").json()["received"] if r["task"]["id"] == tid]
        assert received, "the request should be waiting for the owner"
        request_id = received[0]["id"]
        assert client.post(f"/api/me/requests/{request_id}/accept").status_code == 200
        meta = client.get(f"/api/projects/{slug}/items/{tid}").json()["metadata"]
        assert meta["status"] == "review" and meta["priority"] == "urgent"
