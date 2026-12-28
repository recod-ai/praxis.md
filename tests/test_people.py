"""People: names and photos shown for accounts (main.py's _people, GET
/api/users and /api/people) and adding members by email or username
(_member_username). metroon's directory is replaced by a canned list.
Run with:
    uv run --with pytest pytest
"""

from fastapi.testclient import TestClient

from app import config, main
from app.api import people as people_api

DIRECTORY = [
    {"email": "rita@lab.org", "name": "Rita Lobo", "picture": "https://metroon/avatar/rita%40lab.org"},
    {"email": "zeca@lab.org", "name": "José Carlos", "picture": None},
]


def _client(monkeypatch, user="owen"):
    monkeypatch.setattr(people_api, "_metroon_directory", lambda: DIRECTORY)
    client = TestClient(main.app)
    client.__enter__()
    client.post("/api/login", json={"username": user})
    return client


def test_people_merge_accounts_with_the_directory_by_email(monkeypatch):
    client = _client(monkeypatch)
    with client:
        config.link_user_email("rita", "Rita@lab.org")  # an account metroon never synced a name to
        people = {p["email"]: p for p in client.get("/api/people").json() if p["email"]}
        assert people["rita@lab.org"]["username"] == "rita"
        assert people["rita@lab.org"]["name"] == "Rita Lobo"
        assert people["zeca@lab.org"]["username"] is None  # allowed, never signed in

        users = {u["username"]: u for u in client.get("/api/users").json()}
        assert users["rita"]["full_name"] == "Rita Lobo"
        assert "email" not in users["rita"]
    anonymous = TestClient(main.app)
    with anonymous:
        assert "Rita Lobo" not in str(anonymous.get("/api/users").json())  # the directory isn't shown before login


def test_adding_by_email_provisions_the_account_with_its_metroon_name(monkeypatch):
    client = _client(monkeypatch)
    with client:
        slug = client.post("/api/projects", json={"name": "People lab"}).json()["slug"]
        res = client.post(f"/api/projects/{slug}/members", json={"email": "Zeca@lab.org", "role": "editor"})
        assert res.status_code == 200, res.text
        username = res.json()["username"]
        assert res.json()["members"][username] == "editor"
        profile = config.get_user_profile(username)
        assert profile["email"] == "zeca@lab.org" and profile["full_name"] == "José Carlos"
        # the same email again finds the same account instead of making another
        again = client.post(f"/api/projects/{slug}/members", json={"email": "zeca@lab.org", "role": "guest"}).json()
        assert again["username"] == username and again["members"][username] == "guest"


def test_adding_never_relinks_someone_elses_email(monkeypatch):
    client = _client(monkeypatch)
    with client:
        config.link_user_email("mara", "mara@lab.org")
        slug = client.post("/api/projects", json={"name": "Safe lab"}).json()["slug"]
        # a username sent with another email used to overwrite her login email;
        # now the email decides who is added, and mara's stays as it was
        res = client.post(f"/api/projects/{slug}/members", json={"username": "mara", "email": "intruder@lab.org"})
        assert res.json()["username"] != "mara"
        assert config.get_user_profile("mara")["email"] == "mara@lab.org"
        assert client.post(f"/api/projects/{slug}/members", json={"username": "../x", "role": "editor"}).status_code == 400
        assert client.post(f"/api/projects/{slug}/members", json={"role": "editor"}).status_code == 400
        assert client.post(f"/api/projects/{slug}/members", json={"email": "not-an-email"}).status_code == 400
