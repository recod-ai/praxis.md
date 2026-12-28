"""Phase 3 (docs/roadmap.md): a shared group per scope, and each person's own
pinned and hidden scopes."""

from fastapi.testclient import TestClient

from app import config, main


def _login(user: str) -> TestClient:
    client = TestClient(main.app)
    client.__enter__()
    assert client.post("/api/login", json={"username": user}).status_code == 200
    return client


def _entry(client: TestClient, kind: str, slug: str) -> dict:
    path = "/api/projects" if kind == "project" else "/api/knowledge-bases"
    return next(e for e in client.get(path).json() if e["slug"] == slug)


def _shared_project(owner: TestClient, other: str, name: str) -> str:
    slug = owner.post("/api/projects", json={"name": name}).json()["slug"]
    assert owner.post(f"/api/projects/{slug}/members", json={"username": other, "role": "editor"}).status_code == 200
    return slug


def test_group_is_shared_set_by_admins_and_kept_when_left_out():
    owner, guest = _login("org-owner"), _login("org-guest")
    slug = _shared_project(owner, "org-guest", "Grouped")

    res = owner.put(f"/api/projects/{slug}/config", json={"name": "Grouped", "icon": "folder", "group": "  PhD "})
    assert res.status_code == 200 and res.json()["group"] == "PhD"
    assert _entry(guest, "project", slug)["group"] == "PhD"  # everyone sees the same group
    assert guest.get(f"/api/projects/{slug}/config").json()["group"] == "PhD"

    # an older client that doesn't send `group` leaves it alone
    owner.put(f"/api/projects/{slug}/config", json={"name": "Grouped 2", "icon": "folder"})
    assert _entry(owner, "project", slug)["group"] == "PhD"

    # an editor can't change it
    res = guest.put(f"/api/projects/{slug}/config", json={"name": "x", "icon": "folder", "group": "Mine"})
    assert res.status_code == 403

    owner.put(f"/api/projects/{slug}/config", json={"name": "Grouped", "icon": "folder", "group": ""})
    assert _entry(owner, "project", slug)["group"] is None


def test_kb_group():
    owner = _login("org-kb")
    slug = owner.post("/api/knowledge-bases", json={"name": "Reading"}).json()["slug"]
    owner.put(f"/api/knowledge-bases/{slug}/config", json={"name": "Reading", "icon": "menu_book", "group": "Courses"})
    assert _entry(owner, "kb", slug)["group"] == "Courses"
    assert owner.get(f"/api/knowledge-bases/{slug}/config").json()["group"] == "Courses"


def test_pin_and_hide_are_per_person_and_exclusive():
    owner, other = _login("view-owner"), _login("view-other")
    slug = _shared_project(owner, "view-other", "Followed")

    assert owner.put(f"/api/me/scope-view/project/{slug}", json={"pinned": True}).json() == {"pinned": True, "hidden": False}
    assert _entry(owner, "project", slug)["pinned"] is True
    assert _entry(other, "project", slug)["pinned"] is False  # nobody else's view changes

    # hiding unpins, pinning unhides
    assert owner.put(f"/api/me/scope-view/project/{slug}", json={"hidden": True}).json() == {"pinned": False, "hidden": True}
    assert owner.put(f"/api/me/scope-view/project/{slug}", json={"pinned": True}).json() == {"pinned": True, "hidden": False}
    assert owner.get(f"/api/projects/{slug}/config").json()["pinned"] is True

    assert owner.put(f"/api/me/scope-view/project/{slug}", json={"pinned": False}).json() == {"pinned": False, "hidden": False}
    assert "pinned" not in config.get_user_profile("view-owner")


def test_pin_kb():
    owner = _login("view-kb")
    slug = owner.post("/api/knowledge-bases", json={"name": "Pinned notes"}).json()["slug"]
    owner.put(f"/api/me/scope-view/kb/{slug}", json={"pinned": True})
    assert _entry(owner, "kb", slug)["pinned"] is True


def test_scope_view_needs_access():
    owner, outsider = _login("view-closed"), _login("view-outsider")
    slug = _shared_project(owner, "view-closed-2", "Closed")
    assert outsider.put(f"/api/me/scope-view/project/{slug}", json={"pinned": True}).status_code == 404
    assert owner.put("/api/me/scope-view/project/no-such", json={"pinned": True}).status_code == 404
    assert owner.put(f"/api/me/scope-view/other/{slug}", json={"pinned": True}).status_code == 404


def test_profile_update_keeps_view():
    owner = _login("view-profile")
    slug = owner.post("/api/projects", json={"name": "Kept"}).json()["slug"]
    owner.put(f"/api/me/scope-view/project/{slug}", json={"hidden": True})
    config.set_user_profile("view-profile", "Name", None)
    assert config.get_scope_view("view-profile")["hidden"] == {f"project/{slug}"}
