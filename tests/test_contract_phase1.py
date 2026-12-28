"""Contract tests for the routes Phase 1 of docs/roadmap.md changes.

Two kinds of test:

- Plain tests pin behavior that must keep working through the security fixes.
- `xfail(strict=True)` tests state the *intended* behavior for each known gap in
  docs/spec/07-issues-and-decisions.md (S1, S2, ...). They fail today. When a fix
  lands, the test starts passing, strict xfail turns that into a failure, and the
  marker must be removed in the same commit as the fix.

S8 (unsanitized markdown) lives in the browser and S11 (cookie, default secret)
in startup configuration; neither is reachable through these routes.

Run with:
    uv run pytest
"""

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, main, scopes

PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)
SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


def _login(user: str) -> TestClient:
    client = TestClient(main.app)
    client.__enter__()
    assert client.post("/api/login", json={"username": user}).status_code == 200
    return client


def _plain_project(client: TestClient, name: str) -> str:
    slug = client.post("/api/projects", json={"name": name}).json()["slug"]
    client.put(f"/api/projects/{slug}/workflow", json={"research": False})  # tasks need no investigation
    return slug


def _task(client: TestClient, slug: str, title: str = "A task") -> str:
    res = client.post(f"/api/projects/{slug}/items", json={"type": "task", "title": title})
    assert res.status_code == 200, res.text
    return res.json()["id"]


# --- behavior that must keep working ---------------------------------------------------------------


def test_dev_login_sets_the_session():
    client = _login("ct-ana")
    with client:
        assert client.get("/api/session").json() == {"user": "ct-ana"}
        client.post("/api/logout")
        assert client.get("/api/session").json() == {"user": None}


def test_creator_is_the_projects_admin():
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT creator")
        assert scopes.member_roles(scopes.project(slug)) == {"ct-owen": "admin"}


def test_item_from_a_shipped_template():
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT template")
        res = client.post(
            f"/api/projects/{slug}/items",
            json={"type": "task", "title": "Ship it", "template": "engineering.md"},
        )
        assert res.status_code == 200, res.text
        body = client.get(f"/api/projects/{slug}/items/{res.json()['id']}").json()["body"]
        assert body.startswith("# Ship it\n")


def test_unknown_template_is_404():
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT missing template")
        res = client.post(f"/api/projects/{slug}/items", json={"type": "task", "template": "nope.md"})
        assert res.status_code == 404


def test_body_save_and_header_save():
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT save")
        item_id = _task(client, slug)
        item = client.get(f"/api/projects/{slug}/items/{item_id}").json()
        res = client.put(
            f"/api/projects/{slug}/items/{item_id}",
            json={"body": item["body"] + "\nmore\n", "base_version": item["version"]},
        )
        assert res.status_code == 200, res.text
        assert client.get(f"/api/projects/{slug}/items/{item_id}").json()["body"].rstrip().endswith("more")

        res = client.put(
            f"/api/projects/{slug}/items/{item_id}/header",
            json={"tags": ["x"], "status": "in_progress", "assigned_to": [], "parent": None},
        )
        assert res.status_code == 200, res.text
        meta = client.get(f"/api/projects/{slug}/items/{item_id}").json()["metadata"]
        assert meta["status"] == "in_progress" and meta["tags"] == ["x"]


def test_members_add_change_and_remove():
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT members")
        res = client.post(f"/api/projects/{slug}/members", json={"username": "ct-bea", "role": "editor"})
        assert res.status_code == 200, res.text
        assert res.json()["members"] == {"ct-owen": "admin", "ct-bea": "editor"}
        res = client.post(f"/api/projects/{slug}/members", json={"username": "ct-bea", "role": "guest"})
        assert res.json()["members"]["ct-bea"] == "guest"
        res = client.delete(f"/api/projects/{slug}/members/ct-bea")
        assert res.json()["members"] == {"ct-owen": "admin"}


def test_non_member_is_refused():
    owner = _login("ct-owen")
    with owner:
        slug = _plain_project(owner, "CT closed")
    outsider = _login("ct-mallory")
    with outsider:
        assert outsider.get(f"/api/projects/{slug}/items").status_code == 403


def test_png_attachment_is_served_inline():
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT png")
        up = client.post(f"/api/projects/{slug}/attachments", data={"folder": ""}, files={"file": ("dot.png", PNG)})
        assert up.status_code == 200, up.text
        res = client.get(f"/api/projects/{slug}/attachments/{up.json()['filename']}")
        assert res.status_code == 200
        assert res.headers["content-type"] == "image/png"
        assert "attachment" not in res.headers.get("content-disposition", "")  # shown in the page, not downloaded


def test_encrypt_lock_and_unlock():
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT vault")
        _task(client, slug, "Secret plan")
        secret = client.post(f"/api/projects/{slug}/encrypt").json()["secret"]
        client.post(f"/api/projects/{slug}/lock")
        assert client.get(f"/api/projects/{slug}/lock-status").json() == {"encrypted": True, "open": False}
        assert client.post(f"/api/projects/{slug}/unlock", json={"secret": "wrong"}).status_code == 401
        assert client.post(f"/api/projects/{slug}/unlock", json={"secret": secret}).status_code == 200
        titles = [i["title"] for i in client.get(f"/api/projects/{slug}/items").json()]
        assert "Secret plan" in titles
        client.post(f"/api/projects/{slug}/lock")


def test_now_takes_a_visible_task():
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT now")
        task_id = _task(client, slug)
        res = client.post("/api/me/now", json={"project": slug, "task_id": task_id})
        assert res.status_code == 200, res.text
        client.delete(f"/api/me/now/{slug}/{task_id}")


# --- known gaps: intended behavior (spec/07 §7.1) -----------------------------------------------------


@pytest.mark.xfail(strict=True, reason="S1: usernames are not validated")
@pytest.mark.parametrize("username", ["../escape", "", "a/b", "Ana Lima"])
def test_s1_invalid_usernames_are_refused_at_login(username):
    client = TestClient(main.app)
    with client:
        assert client.post("/api/login", json={"username": username}).status_code in (400, 422)


def test_s1_invalid_username_refused_on_member_add():  # fixed 2026-10-31 (UC-4); kept as a guard
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT s1 member")
        res = client.post(f"/api/projects/{slug}/members", json={"username": "../../evil", "role": "editor"})
        assert res.status_code in (400, 422)


@pytest.mark.xfail(strict=True, reason="S2: the template name is joined to a path unchecked")
def test_s2_template_cannot_read_outside_the_templates_dir():
    outside = Path(config.WORKSPACE_DIR).parent / "outside-secret.txt"
    outside.write_text("TOP SECRET\n", encoding="utf-8")
    rel = os.path.relpath(outside, config.TEMPLATES_DIR / "task")
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT s2")
        res = client.post(f"/api/projects/{slug}/items", json={"type": "task", "template": rel})
        assert res.status_code in (400, 404)


@pytest.mark.xfail(strict=True, reason="S4: an empty member map means 'open to everyone'")
def test_s4_emptying_the_member_list_does_not_open_the_project():
    owner = _login("ct-owen")
    with owner:
        slug = _plain_project(owner, "CT s4")
        owner.post(f"/api/projects/{slug}/members", json={"username": "ct-bea", "role": "editor"})
        owner.delete(f"/api/projects/{slug}/members/ct-bea")
        owner.delete(f"/api/projects/{slug}/members/ct-owen")  # S5 lets this through today
    outsider = _login("ct-mallory")
    with outsider:
        assert outsider.get(f"/api/projects/{slug}/items").status_code == 403


@pytest.mark.xfail(strict=True, reason="S5: nothing stops removing the last admin")
def test_s5_last_admin_cannot_be_removed():
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT s5")
        client.post(f"/api/projects/{slug}/members", json={"username": "ct-bea", "role": "editor"})
        assert client.delete(f"/api/projects/{slug}/members/ct-owen").status_code in (400, 409)


@pytest.mark.xfail(strict=True, reason="S5: nothing stops demoting the last admin")
def test_s5_last_admin_cannot_be_demoted():
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT s5 demote")
        res = client.post(f"/api/projects/{slug}/members", json={"username": "ct-owen", "role": "editor"})
        assert res.status_code in (400, 409)


@pytest.mark.xfail(strict=True, reason="S6: unlocking an already-open project accepts any secret")
def test_s6_unlock_always_checks_the_secret():
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT s6")
        secret = client.post(f"/api/projects/{slug}/encrypt").json()["secret"]
        client.post(f"/api/projects/{slug}/unlock", json={"secret": secret})  # now open
        try:
            assert client.post(f"/api/projects/{slug}/unlock", json={"secret": "wrong"}).status_code != 200
        finally:
            client.post(f"/api/projects/{slug}/lock")


@pytest.mark.xfail(strict=True, reason="S9: SVG attachments are served without CSP or nosniff")
def test_s9_svg_attachment_gets_protective_headers():
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT s9")
        up = client.post(f"/api/projects/{slug}/attachments", data={"folder": ""}, files={"file": ("x.svg", SVG)})
        res = client.get(f"/api/projects/{slug}/attachments/{up.json()['filename']}")
        assert res.headers.get("x-content-type-options") == "nosniff"
        assert "content-security-policy" in res.headers


@pytest.mark.xfail(strict=True, reason="S10: the restore sha goes to git unvalidated")
def test_s10_restore_rejects_a_non_hex_sha():
    client = _login("ct-owen")
    with client:
        slug = _plain_project(client, "CT s10")
        item_id = _task(client, slug)
        res = client.post(f"/api/projects/{slug}/items/{item_id}/history/HEAD~1/restore")
        assert res.status_code in (400, 422)


@pytest.mark.xfail(strict=True, reason="S12: any logged-in user can overwrite global templates")
def test_s12_ordinary_user_cannot_overwrite_a_template():
    client = _login("ct-mallory")
    with client:
        res = client.put("/api/templates/task/ct-probe.md", json={"body": "# probe\n"})
        assert res.status_code == 403


@pytest.mark.xfail(strict=True, reason="S12: listing templates needs no login")
def test_s12_listing_templates_needs_login():
    client = TestClient(main.app)
    with client:
        assert client.get("/api/templates").status_code == 401


@pytest.mark.xfail(strict=True, reason="S14: Now reveals 'encrypted' before checking membership")
def test_s14_now_does_not_reveal_an_encrypted_project_to_outsiders():
    owner = _login("ct-owen")
    with owner:
        slug = _plain_project(owner, "CT s14")
        owner.post(f"/api/projects/{slug}/encrypt")
    outsider = _login("ct-mallory")
    with outsider:
        res = outsider.post("/api/me/now", json={"project": slug, "task_id": "task-2026-001"})
        assert res.status_code == 404
