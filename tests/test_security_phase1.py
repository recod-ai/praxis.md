"""Phase 1 security fixes (docs/roadmap.md, spec/07 §7.1): the cases the contract
tests in test_contract_phase1.py don't reach. S8 (sanitizing rendered Markdown)
is checked in the browser, in tests/e2e/test_smoke.py.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import config, main, scopes, settings

ROOT = Path(__file__).resolve().parents[1]
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _pdf() -> bytes:
    import io

    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=300, height=400)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def _login(user: str) -> TestClient:
    client = TestClient(main.app)
    client.__enter__()
    assert client.post("/api/login", json={"username": user}).status_code == 200
    return client


def _project(client: TestClient, name: str) -> str:
    slug = client.post("/api/projects", json={"name": name}).json()["slug"]
    client.put(f"/api/projects/{slug}/workflow", json={"research": False})
    return slug


# --- S1: one username grammar --------------------------------------------------------------------


@pytest.mark.parametrize("email", ["_Odd.Name+tag@x.org", "..dots..@x.org", "a" * 90 + "@x.org", "@x.org"])
def test_s1_provisioned_usernames_follow_the_grammar(email):
    assert config.is_valid_username(config.provision_user_from_email(email))


# --- S4, S5: an explicit open flag; a scope always keeps an admin ----------------------------------


def test_s4_old_style_open_scope_is_migrated_and_closes_on_first_member():
    owner = _login("sec-owner")
    with owner:
        slug = _project(owner, "Sec legacy open")
    scope = scopes.project(slug)
    cfg = scopes.read_config(scope)
    cfg["members"] = {}  # how an open project looked before the flag
    scopes.write_config(scope, cfg)
    assert not scopes.is_open(scope)  # an empty map alone opens nothing
    assert scope in scopes.migrate_open_flag()
    assert scopes.is_open(scope)

    visitor = _login("sec-visitor")
    with visitor:
        assert visitor.get(f"/api/projects/{slug}/items").status_code == 200
        assert visitor.get(f"/api/projects/{slug}/config").json()["open"] is True
        res = visitor.post(f"/api/projects/{slug}/members", json={"username": "sec-bea", "role": "editor"})
        assert res.status_code == 200, res.text
        assert res.json()["members"] == {"sec-bea": "editor", "sec-visitor": "admin"}
    assert not scopes.is_open(scope)
    stranger = _login("sec-stranger")
    with stranger:
        assert stranger.get(f"/api/projects/{slug}/items").status_code == 403


def test_s5_last_admin_of_a_note_base_stays():
    owner = _login("sec-owner")
    with owner:
        kb = owner.post("/api/knowledge-bases", json={"name": "Sec base"}).json()["slug"]
        assert owner.delete(f"/api/knowledge-bases/{kb}/members/sec-owner").status_code == 409
        assert owner.post(f"/api/knowledge-bases/{kb}/members", json={"username": "sec-owner", "role": "guest"}).status_code == 409
        # with a second admin, the first may step down
        owner.post(f"/api/knowledge-bases/{kb}/members", json={"username": "sec-bea", "role": "admin"})
        assert owner.delete(f"/api/knowledge-bases/{kb}/members/sec-owner").status_code == 200


# --- S9: every user file opened on its own URL is inert ---------------------------------------------


def test_s9_every_attachment_but_pdf_is_sandboxed():
    client = _login("sec-owner")
    with client:
        slug = _project(client, "Sec files")
        up = client.post(f"/api/projects/{slug}/attachments", data={"folder": ""}, files={"file": ("dot.png", PNG)})
        res = client.get(f"/api/projects/{slug}/attachments/{up.json()['filename']}")
        assert "sandbox" in res.headers["content-security-policy"]
        assert res.headers["x-content-type-options"] == "nosniff"

        up = client.post(f"/api/projects/{slug}/attachments", data={"folder": ""}, files={"file": ("p.pdf", _pdf())})
        res = client.get(f"/api/projects/{slug}/attachments/{up.json()['filename']}")
        assert "content-security-policy" not in res.headers  # the browser's PDF viewer refuses a sandbox
        assert res.headers["x-content-type-options"] == "nosniff"


# --- S10: object ids are hex ---------------------------------------------------------------------------


def test_s10_save_rejects_a_non_hex_base_version():
    client = _login("sec-owner")
    with client:
        slug = _project(client, "Sec versions")
        item_id = client.post(f"/api/projects/{slug}/items", json={"type": "task", "title": "T"}).json()["id"]
        res = client.put(f"/api/projects/{slug}/items/{item_id}", json={"body": "# T\n", "base_version": "HEAD"})
        assert res.status_code == 400


# --- S11: secure cookie and a real secret in production -----------------------------------------------


def _import_main(**env) -> subprocess.CompletedProcess:
    oidc = {
        "PRAXIS_AUTH_MODE": "oidc",
        "PRAXIS_OIDC_DISCOVERY_URL": "https://id.invalid/.well-known/openid-configuration",
        "PRAXIS_OIDC_CLIENT_ID": "x",
        "PRAXIS_OIDC_CLIENT_SECRET": "x",
    }
    full = {**os.environ, **oidc, **env}
    full.pop("PRAXIS_SESSION_SECRET", None) if "PRAXIS_SESSION_SECRET" not in env else None
    code = "import app.main; from app import settings; print('secure', settings.SECURE_COOKIE)"
    return subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=full, capture_output=True, text=True)


def test_s11_oidc_mode_refuses_the_default_secret():
    res = _import_main()
    assert res.returncode != 0 and "PRAXIS_SESSION_SECRET" in res.stderr


def test_s11_oidc_mode_sends_the_cookie_over_https_only():
    res = _import_main(PRAXIS_SESSION_SECRET="a-real-secret-for-the-test")
    assert res.returncode == 0, res.stderr
    assert "secure True" in res.stdout


# --- S12: templates belong to site admins -------------------------------------------------------------


def test_s12_site_admin_saves_templates(monkeypatch):
    monkeypatch.setattr(settings, "SITE_ADMINS", frozenset({"sec-admin"}))
    admin = _login("sec-admin")
    with admin:
        assert admin.get("/api/me").json() == {"user": "sec-admin", "site_admin": True}
        res = admin.put("/api/templates/task/sec-probe.md", json={"body": "# probe\n"})
        assert res.status_code == 200, res.text
    other = _login("sec-owner")
    with other:
        assert other.get("/api/me").json()["site_admin"] is False


# --- S13: accepting a status request takes edit access --------------------------------------------------


def test_s13_owner_demoted_to_guest_cannot_accept():
    admin = _login("sec-xavier")
    with admin:
        slug = _project(admin, "Sec requests")
        for name in ("sec-tom", "sec-amy"):
            admin.post(f"/api/projects/{slug}/members", json={"username": name, "role": "editor"})
    tom = _login("sec-tom")
    with tom:
        task = tom.post(
            f"/api/projects/{slug}/items", json={"type": "task", "title": "Tom's", "assigned_to": ["sec-amy"]}
        ).json()["id"]
    amy = _login("sec-amy")
    with amy:
        res = amy.post(f"/api/projects/{slug}/items/{task}/status-requests", json={"to_status": "in_progress"})
        assert res.status_code == 200, res.text
    with admin:
        admin.post(f"/api/projects/{slug}/members", json={"username": "sec-tom", "role": "guest"})
    with tom:
        rid = next(r["id"] for r in tom.get("/api/me/requests").json()["received"] if r["task"]["id"] == task)
        assert tom.post(f"/api/me/requests/{rid}/accept").status_code == 403
