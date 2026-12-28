"""archeion mirror collaborator sync: a member with no archeion account yet is
skipped quietly (reported once) and doesn't block the others."""

import httpx

from app import archeion_mirror


class _Res:
    def __init__(self, status, payload=None):
        self.status_code = status
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("err", request=httpx.Request("GET", "http://x"), response=None)


def _fake_archeion(monkeypatch, existing):
    calls = []

    def admin_api(method, path, **kw):
        calls.append((method, path))
        if method == "GET":
            return _Res(200, [])
        login = path.rsplit("/", 1)[1]
        return _Res(204) if login in existing else _Res(422)

    monkeypatch.setattr(archeion_mirror, "_configured", lambda: True)
    monkeypatch.setattr(archeion_mirror, "_collaborators_configured", lambda: True)
    monkeypatch.setattr(archeion_mirror, "_ensure_repo", lambda slug, name: None)
    monkeypatch.setattr(archeion_mirror, "_admin_api", admin_api)
    monkeypatch.setattr(archeion_mirror, "_NO_ACCOUNT_REPORTED", set())
    return calls


def test_missing_account_is_skipped_quietly_and_reported_once(monkeypatch, capsys):
    calls = _fake_archeion(monkeypatch, existing={"alice"})
    emails = {"alice": "alice@x.org", "bob": "bob@x.org"}

    for _ in range(2):  # the periodic resync runs the same sync again
        archeion_mirror.sync_collaborators("p", "P", ["alice", "bob"], emails.get)

    puts = [p for m, p in calls if m == "PUT"]
    assert puts.count("/repos/" + archeion_mirror.ARCHEION_ORG + "/p/collaborators/alice") == 2
    out = capsys.readouterr().out
    assert out.count("bob has no archeion account yet") == 1
    assert "couldn't add" not in out


def test_account_created_later_is_added_and_forgotten(monkeypatch, capsys):
    existing = set()
    _fake_archeion(monkeypatch, existing=existing)
    archeion_mirror.sync_collaborators("p", "P", ["bob"], lambda u: "bob@x.org")
    existing.add("bob")  # bob logs into archeion
    archeion_mirror.sync_collaborators("p", "P", ["bob"], lambda u: "bob@x.org")
    assert "bob" not in archeion_mirror._NO_ACCOUNT_REPORTED


def test_other_errors_are_still_reported(monkeypatch, capsys):
    _fake_archeion(monkeypatch, existing=set())
    monkeypatch.setattr(
        archeion_mirror, "_admin_api", lambda m, p, **kw: _Res(200, []) if m == "GET" else _Res(500)
    )
    archeion_mirror.sync_collaborators("p", "P", ["bob"], lambda u: "bob@x.org")
    assert "couldn't add bob to p" in capsys.readouterr().out
