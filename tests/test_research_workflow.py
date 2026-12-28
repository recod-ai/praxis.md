"""The research workflow (`workflow: research` in project.yml): investigation /
task / artifact kinds, each with its own statuses, and the one hard rule — a
task must belong to an investigation. Run with:
    uv run --with pytest pytest
"""

from fastapi.testclient import TestClient

from app import config, main
from app.domain import scope_admin


def _research_project(name="Research lab"):
    client = TestClient(main.app)
    with client:
        client.post("/api/login", json={"username": "rita"})
        slug = client.post("/api/projects", json={"name": name}).json()["slug"]
        assert client.put(f"/api/projects/{slug}/workflow", json={"research": True}).status_code == 200
        return client, slug


def _create(client, slug, **body):
    return client.post(f"/api/projects/{slug}/items", json={"type": "task", "title": "x", **body})


def _header(client, slug, item_id, **changes):
    item = next(i for i in client.get(f"/api/projects/{slug}/items").json() if i["id"] == item_id)
    body = {
        "tags": item.get("tags") or [], "parent": item.get("parent"), "status": item.get("status"),
        "due_date": item.get("due_date"), "priority": item.get("priority"), "assigned_to": item.get("assigned_to") or [],
        **changes,
    }
    return client.put(f"/api/projects/{slug}/items/{item_id}/header", json=body)


def test_a_task_needs_an_investigation_as_parent():
    client, slug = _research_project()
    with client:
        assert _create(client, slug, kind="task").status_code == 400
        other = _create(client, slug, kind="artifact").json()["id"]
        assert _create(client, slug, kind="task", parent=other).status_code == 400
        inv = _create(client, slug, kind="investigation", hypothesis="Noise stops co-adaptation").json()["id"]
        assert _create(client, slug, kind="task", parent=inv).status_code == 200


def test_each_kind_starts_in_its_own_first_status_and_keeps_its_fields():
    client, slug = _research_project()
    with client:
        inv = _create(client, slug, kind="investigation", hypothesis="H", proof_criterion="P").json()["id"]
        task = _create(client, slug, kind="task", parent=inv).json()["id"]
        art = _create(client, slug, kind="artifact", artifact_type="paper", evidence=[inv]).json()["id"]
        items = {i["id"]: i for i in client.get(f"/api/projects/{slug}/items").json()}
        assert (items[inv]["status"], items[inv]["hypothesis"], items[inv]["proof_criterion"]) == ("proposal", "H", "P")
        assert (items[task]["status"], items[task]["kind"]) == ("backlog", "task")
        assert (items[art]["status"], items[art]["artifact_type"], items[art]["evidence"]) == ("drafting", "paper", [inv])


def test_evidence_must_be_investigations():
    client, slug = _research_project()
    with client:
        inv = _create(client, slug, kind="investigation").json()["id"]
        task = _create(client, slug, kind="task", parent=inv).json()["id"]
        assert _create(client, slug, kind="artifact", evidence=[task]).status_code == 400


def test_header_save_without_research_fields_keeps_them():
    # a Kanban drag or an accepted status request rebuilds the header without
    # knowing about kind/hypothesis — they must survive it
    client, slug = _research_project()
    with client:
        inv = _create(client, slug, kind="investigation", hypothesis="H").json()["id"]
        assert _header(client, slug, inv, status="in_progress").status_code == 200
        item = client.get(f"/api/projects/{slug}/items/{inv}").json()["metadata"]
        assert (item["kind"], item["hypothesis"], item["status"]) == ("investigation", "H", "in_progress")


def test_moving_a_task_off_its_investigation_is_refused():
    client, slug = _research_project()
    with client:
        inv = _create(client, slug, kind="investigation").json()["id"]
        task = _create(client, slug, kind="task", parent=inv).json()["id"]
        assert _header(client, slug, task, parent=None).status_code == 400
        assert _header(client, slug, inv, kind="artifact").status_code == 409


def test_a_task_from_before_the_workflow_can_still_change_status():
    client = TestClient(main.app)
    with client:
        client.post("/api/login", json={"username": "rita"})
        slug = client.post("/api/projects", json={"name": "Old lab"}).json()["slug"]
        client.put(f"/api/projects/{slug}/workflow", json={"research": False})  # a plain project — tasks need no investigation
        old = _create(client, slug, status="review").json()["id"]
        client.put(f"/api/projects/{slug}/workflow", json={"research": True})
        # the implicit default list was written out, so "review" still exists
        assert "review" in config.get_statuses(slug)
        assert _header(client, slug, old, status="done").status_code == 200


def test_statuses_are_edited_per_kind():
    client, slug = _research_project()
    with client:
        res = client.put(f"/api/projects/{slug}/statuses", json={
            "kind": "artifact",
            "statuses": [{"name": "drafting", "original": "drafting"}, {"name": "submitted", "original": "submitted"}],
        })
        assert res.status_code == 200
        cfg = res.json()
        assert cfg["kinds"]["artifact"]["statuses"] == ["drafting", "submitted"]
        assert cfg["kinds"]["task"]["statuses"] == config.DEFAULT_KIND_STATUSES["task"]


def test_investigation_with_all_tasks_done_shows_up_to_close():
    client, slug = _research_project()
    with client:
        inv = _create(client, slug, kind="investigation").json()["id"]
        task = _create(client, slug, kind="task", parent=inv).json()["id"]
        ids = lambda: [t["id"] for g in client.get("/api/me/to-close").json() if g["project"] == slug for t in g["tasks"]]
        assert ids() == []
        _header(client, slug, task, status="done")
        assert ids() == [inv]


def test_plain_projects_ignore_kinds():
    client = TestClient(main.app)
    with client:
        client.post("/api/login", json={"username": "rita"})
        slug = client.post("/api/projects", json={"name": "Plain lab"}).json()["slug"]
        client.put(f"/api/projects/{slug}/workflow", json={"research": False})  # a plain project — tasks need no investigation
        assert _create(client, slug).status_code == 200  # no parent needed
        assert client.get(f"/api/projects/{slug}/config").json()["kinds"] is None


def test_projects_from_before_the_workflow_move_into_it_once():
    client = TestClient(main.app)
    with client:
        client.post("/api/login", json={"username": "rita"})
        slug = client.post("/api/projects", json={"name": "Legacy lab"}).json()["slug"]
        client.put(f"/api/projects/{slug}/workflow", json={"research": False})  # a plain project — tasks need no investigation
        parent = _create(client, slug, status="review").json()["id"]
        child = _create(client, slug, status="ready", parent=parent).json()["id"]
        # what a project created before the workflow existed looks like
        cfg = config.read_project_config(slug)
        cfg.pop("workflow")
        config._write_project_config(slug, cfg)

        assert slug in scope_admin._migrate_projects_to_research()
        items = {i["id"]: i for i in client.get(f"/api/projects/{slug}/items").json()}
        assert items[parent]["kind"] == items[child]["kind"] == "investigation"
        # the statuses they already used are now the Investigations board's
        assert config.get_statuses(slug, "investigation") == config.DEFAULT_STATUSES
        assert config.get_statuses(slug, "task") == config.DEFAULT_KIND_STATUSES["task"]
        assert (items[parent]["status"], items[child]["status"]) == ("review", "ready")

        # turning it off afterwards is remembered — no second migration
        client.put(f"/api/projects/{slug}/workflow", json={"research": False})
        assert slug not in scope_admin._migrate_projects_to_research()
        assert not config.is_research_project(slug)


def test_personal_projects_are_left_alone():
    client = TestClient(main.app)
    with client:
        client.post("/api/login", json={"username": "rita"})
        slug = client.get("/api/me/personal-project").json()["slug"]
        assert slug not in scope_admin._migrate_projects_to_research()
        assert not config.is_research_project(slug)


def test_new_projects_start_with_the_research_workflow():
    client = TestClient(main.app)
    with client:
        client.post("/api/login", json={"username": "rita"})
        slug = client.post("/api/projects", json={"name": "Fresh lab"}).json()["slug"]
        cfg = client.get(f"/api/projects/{slug}/config").json()
        assert cfg["research"] is True
        assert cfg["kinds"]["investigation"]["statuses"] == config.DEFAULT_KIND_STATUSES["investigation"]
        assert slug not in scope_admin._migrate_projects_to_research()  # nothing left to migrate
