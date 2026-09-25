"""Turns a knowledge folder into a real git submodule, backed by its own
writable repo on the same Forgejo (archeion) instance the read-only
project mirror already uses (see archeion_mirror.py) — but a SEPARATE org
(PRAXIS_SUBMODULES_ORG), since the trust model is different: mirror repos
are pushed only by a bot with narrow "developers" write access; here,
students push directly with their own Forgejo accounts, so per-repo
collaborator entries actually matter. Reuses the same admin credentials
archeion_mirror's own collaborator sync already needs
(PRAXIS_ARCHEION_ADMIN_*) for repo/branch-protection/collaborator
management — there's no bot account here at all, nobody ever pushes as a
bot to a submodule repo.

Unlike archeion_mirror.py's silent best-effort (a failed mirror sync is a
skippable nice-to-have), every function here raises SubmoduleError with a
clear message on failure — main.py's conversion flow has to stop cleanly
partway through rather than leave a folder half-converted, and "not
configured at all" is itself a clear error here, not a quiet no-op, since
turning a folder into a submodule is a deliberate action someone just took,
not a fire-and-forget background sync.
"""

import hashlib
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from . import forgejo
from .archeion_mirror import ADMIN_PASSWORD, ADMIN_USERNAME, ARCHEION_URL

SUBMODULES_ORG = os.environ.get("PRAXIS_SUBMODULES_ORG", "")
# ARCHEION_URL is reused for server-side API calls and for the initial,
# admin-authenticated clone/push during conversion — but it's routed over
# the deployment's internal Docker network (e.g. http://forgejo:3000),
# unreachable from a student's own machine. PUBLIC_URL is the externally
# reachable address of that same Forgejo, used only for the clone URL
# actually shown to a student (public_clone_url) — never for an API call.
PUBLIC_URL = os.environ.get("PRAXIS_SUBMODULES_PUBLIC_URL", "").rstrip("/")
# Forgejo's own SSH port as seen from a student's machine (the container
# publishes 22 on a different host port, see the forgejo role) — only used to
# write the ssh:// clone URL shown next to the https one.
SSH_PORT = os.environ.get("PRAXIS_SUBMODULES_SSH_PORT", "22").strip() or "22"
# how long a fetched checkout is trusted before the next listing asks the
# remote again — pushes made straight to Forgejo show up within this window
SYNC_INTERVAL_SECONDS = float(os.environ.get("PRAXIS_SUBMODULES_SYNC_SECONDS", "15"))


class SubmoduleError(Exception):
    pass


def _configured() -> bool:
    return bool(ARCHEION_URL and SUBMODULES_ORG and ADMIN_USERNAME and ADMIN_PASSWORD and PUBLIC_URL)


def _require_configured() -> None:
    if not _configured():
        raise SubmoduleError(
            "Submodule folders need PRAXIS_ARCHEION_URL, PRAXIS_SUBMODULES_ORG, "
            "PRAXIS_SUBMODULES_PUBLIC_URL, and PRAXIS_ARCHEION_ADMIN_USERNAME/PASSWORD "
            "configured on the server — ask the admin."
        )


def _admin_api(method: str, path: str, **kw) -> httpx.Response:
    return forgejo.api(ARCHEION_URL, method, path, (ADMIN_USERNAME, ADMIN_PASSWORD), **kw)


def _seed_empty_repo(admin_url: str, branch: str) -> None:
    """One empty commit, no files — before the branch protection below, so the
    branch is created by a plain push."""
    tmp = Path(tempfile.mkdtemp(prefix="praxis-seed-"))
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        for cmd in (
            ["git", "init", "-q", "-b", branch],
            ["git", "-c", "user.name=praxis.md", "-c", "user.email=praxis@praxis.local", "commit", "-q", "--allow-empty", "-m", "Initial commit"],
            ["git", "push", "-q", admin_url, f"HEAD:refs/heads/{branch}"],
        ):
            subprocess.run(cmd, cwd=tmp, check=True, capture_output=True, timeout=30, env=env)
    except (subprocess.SubprocessError, OSError) as err:
        detail = (getattr(err, "stderr", b"") or b"").decode("utf-8", "replace").replace(ADMIN_PASSWORD, "***").strip()
        raise SubmoduleError(f"Could not create the first commit of the submodule repo: {detail or err}") from err
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def create_submodule_repo(repo_name: str) -> str:
    """Creates the repo (private, under SUBMODULES_ORG, idempotent — a
    retry after a partial failure won't create a duplicate) and locks its
    default branch against force-push/deletion before returning — see this
    module's docstring for why that has to happen up front, not as an
    afterthought. Returns an admin-authenticated clone URL, used exactly
    once by main.py's conversion flow for the initial server-side `git
    submodule add`/content push — students clone/push afterward with their
    own Forgejo accounts (see sync_collaborators), never this URL."""
    _require_configured()
    try:
        res = _admin_api("GET", f"/repos/{SUBMODULES_ORG}/{repo_name}")
        if res.status_code != 200:
            # No auto_init: a new repo must not start with a README (or any
            # other file nobody chose). It gets one empty commit instead, see
            # _seed_empty_repo — `git submodule add` refuses a repo with no
            # commit at all.
            res = _admin_api(
                "POST",
                f"/orgs/{SUBMODULES_ORG}/repos",
                json={
                    "name": repo_name,
                    "description": "praxis.md — submodule folder (a real, writable git repo)",
                    "private": True,
                    "auto_init": False,
                    "default_branch": "main",
                },
            )
            res.raise_for_status()
        info = res.json()
        branch = info.get("default_branch") or "main"
        if info.get("empty", False):
            _seed_empty_repo(forgejo.authenticated_clone_url(ARCHEION_URL, SUBMODULES_ORG, repo_name, ADMIN_USERNAME, ADMIN_PASSWORD), branch)

        # No force-push, no branch deletion — the one hard requirement for
        # a submodule folder (docs/design/schema.md): praxis.md's own
        # "delete" action only ever unlinks the reference (see
        # git_store.remove_submodule), never the repo itself, but that
        # guarantee is worthless if a student (or anyone with push access)
        # could rewrite/delete history themselves. Confirmed live against
        # the deployed Forgejo (v9, codeberg.org/forgejo/forgejo:9): its
        # branch-protection API has no separate "allow force push" field at
        # all (checked the live swagger schema) — simply creating a
        # protection rule for a branch is enough on its own to make it
        # reject both a force-push ("branch main is protected from force
        # push") and a delete of the repo's default branch. `enable_push`
        # here only controls whether a *plain* (fast-forward) push is
        # allowed at all — turning it off would make this a read-only
        # mirror instead of a repo students can actually work in.
        _admin_api(
            "POST",
            f"/repos/{SUBMODULES_ORG}/{repo_name}/branch_protections",
            json={"branch_name": branch, "enable_push": True},
        )
    except httpx.HTTPError as err:
        raise SubmoduleError(f"Could not create/protect the submodule repo on Forgejo: {err}") from err
    return forgejo.authenticated_clone_url(ARCHEION_URL, SUBMODULES_ORG, repo_name, ADMIN_USERNAME, ADMIN_PASSWORD)


def public_clone_url(repo_name: str) -> str:
    """The URL shown to a student — externally reachable (PUBLIC_URL, not
    ARCHEION_URL) and with no embedded credentials, they authenticate as
    themselves (unlike create_submodule_repo's admin URL, which is only
    ever used once, server-side, over the internal ARCHEION_URL)."""
    return f"{PUBLIC_URL}/{SUBMODULES_ORG}/{repo_name}.git"


def ssh_clone_url(https_url: str) -> str:
    """The SSH twin of a public https clone URL — same org/repo path, the
    `git` user Forgejo's SSH server always expects, and the SSH port. Port 22
    gets the short scp form (git@host:org/repo.git); any other port has to use
    the ssh:// form, the only one that can carry a port."""
    parts = urlsplit(https_url or "")
    if not parts.hostname:
        return ""
    path = parts.path.lstrip("/")
    if SSH_PORT == "22":
        return f"git@{parts.hostname}:{path}"
    return f"ssh://git@{parts.hostname}:{SSH_PORT}/{path}"


def web_url(repo_name: str, branch: str = "", path: str = "") -> str:
    """Where a repo (or one file/dir of it) is browsable on Forgejo itself."""
    base = f"{PUBLIC_URL}/{SUBMODULES_ORG}/{repo_name}"
    if not branch:
        return base
    return f"{base}/src/branch/{branch}" + (f"/{path}" if path else "")


_last_sync: dict[str, float] = {}


def sync_checkout(checkout: Path, repo_name: str, force: bool = False) -> str:
    """Brings this submodule's local checkout up to the default branch of the
    repo on Forgejo — whatever was pushed straight to archeion, not through
    praxis.md. praxis.md itself never commits inside a checkout, so a hard
    reset to what was fetched can't lose anything. Throttled, since it runs
    whenever someone opens the folder. Returns the default branch's name.
    Raises SubmoduleError if Forgejo can't be reached (callers keep showing
    the last checkout they have)."""
    _require_configured()
    try:
        info = _admin_api("GET", f"/repos/{SUBMODULES_ORG}/{repo_name}")
        info.raise_for_status()
        branch = info.json().get("default_branch") or "main"
    except (httpx.HTTPError, ValueError) as err:
        raise SubmoduleError(f"Could not reach Forgejo: {err}") from err
    now = time.monotonic()
    if not force and now - _last_sync.get(repo_name, 0) < SYNC_INTERVAL_SECONDS:
        return branch
    url = forgejo.authenticated_clone_url(ARCHEION_URL, SUBMODULES_ORG, repo_name, ADMIN_USERNAME, ADMIN_PASSWORD)
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    try:
        # the credentialed URL is passed on the command line only — nothing is
        # written to the checkout's config
        subprocess.run(["git", "-C", str(checkout), "fetch", "--quiet", url, branch], check=True, capture_output=True, timeout=30, env=env)
        subprocess.run(["git", "-C", str(checkout), "reset", "--hard", "--quiet", "FETCH_HEAD"], check=True, capture_output=True, timeout=30, env=env)
    except (subprocess.SubprocessError, OSError) as err:
        detail = getattr(err, "stderr", b"") or b""
        message = detail.decode("utf-8", "replace").replace(ADMIN_PASSWORD, "***").strip() if ADMIN_PASSWORD else str(err)
        raise SubmoduleError(f"Could not fetch from Forgejo: {message or err.__class__.__name__}") from err
    _last_sync[repo_name] = now
    return branch


def sync_collaborators(repo_name: str, member_roles: dict[str, str], get_email) -> None:
    """Read for every member regardless of role (read is open to everyone
    in praxis.md's own model, see docs/design/schema.md) — write for
    editor/admin only. No per-person write list here (unlike a normal
    folder's `users:`, see permissions.check_folder_write) — this
    implements "anyone with editor access can push, on purpose, to keep
    the student's own git workflow simple." Best-effort/silent, same as
    archeion_mirror.sync_collaborators: a stale collaborator list for a
    moment isn't worth blocking a member-list save over. `get_email` is
    injected the same way archeion_mirror's own sync_collaborators does
    it — this module stays a thin Forgejo client, no opinion on where an
    email comes from."""
    if not _configured():
        return
    try:
        writers, readers = set(), set()
        for username, role in member_roles.items():
            email = get_email(username)
            if not email:
                continue
            login = forgejo.login_for_email(email)
            (writers if role in ("admin", "editor") else readers).add(login)

        res = _admin_api("GET", f"/repos/{SUBMODULES_ORG}/{repo_name}/collaborators")
        res.raise_for_status()
        current = {c["login"] for c in res.json()}

        for login in writers:
            _admin_api(
                "PUT", f"/repos/{SUBMODULES_ORG}/{repo_name}/collaborators/{login}", json={"permission": "write"}
            ).raise_for_status()
        for login in readers - writers:
            _admin_api(
                "PUT", f"/repos/{SUBMODULES_ORG}/{repo_name}/collaborators/{login}", json={"permission": "read"}
            ).raise_for_status()
        for login in current - writers - readers:
            _admin_api("DELETE", f"/repos/{SUBMODULES_ORG}/{repo_name}/collaborators/{login}").raise_for_status()
    except httpx.HTTPError as err:
        print(f"submodules: collaborator sync failed for {repo_name}: {err}")


def content_version(data: bytes) -> str:
    """What a file's edit is based on — the editor sends it back with the
    save, and a save is refused if the file has since changed."""
    return hashlib.sha256(data).hexdigest()


class SubmoduleConflict(SubmoduleError):
    """The file (or the branch) changed on Forgejo since the editor loaded it."""


def commit_file(checkout: Path, repo_name: str, relpath: str, text: str, base_version: str, author: str) -> str:
    """Saves one edited file as a commit on the repo's default branch, on
    Forgejo. Brings the checkout up to date first and refuses (SubmoduleConflict)
    if the file is no longer what the editor started from — nobody's push is
    silently overwritten, and there is never a force-push (the branch is
    protected against it anyway). Returns the file's new version. If the push
    is rejected the local commit is undone, so the checkout still mirrors Forgejo."""
    branch = sync_checkout(checkout, repo_name, force=True)  # SubmoduleError if Forgejo can't be reached
    target = checkout / relpath
    current = target.read_bytes() if target.is_file() else None
    if current is None or content_version(current) != base_version:
        raise SubmoduleConflict("This file was changed on the repository since you opened it — close it and open it again.")
    data = text.encode("utf-8")
    if data == current:
        return base_version
    target.write_bytes(data)
    who = {
        "GIT_AUTHOR_NAME": author, "GIT_AUTHOR_EMAIL": f"{author}@praxis.local",
        "GIT_COMMITTER_NAME": author, "GIT_COMMITTER_EMAIL": f"{author}@praxis.local",
    }
    env = {**os.environ, **who, "GIT_TERMINAL_PROMPT": "0"}
    url = forgejo.authenticated_clone_url(ARCHEION_URL, SUBMODULES_ORG, repo_name, ADMIN_USERNAME, ADMIN_PASSWORD)

    def git(*args, timeout=30):
        return subprocess.run(["git", "-C", str(checkout), *args], check=True, capture_output=True, timeout=timeout, env=env)

    def scrub(err) -> str:
        detail = (getattr(err, "stderr", b"") or b"").decode("utf-8", "replace")
        return detail.replace(ADMIN_PASSWORD, "***").strip() or err.__class__.__name__

    try:
        git("add", "--", relpath)
        git("commit", "--quiet", "-m", f"Edit {relpath}")
    except (subprocess.SubprocessError, OSError) as err:
        subprocess.run(["git", "-C", str(checkout), "reset", "--hard", "--quiet", "HEAD"], capture_output=True)
        raise SubmoduleError(f"Could not save to the repository: {scrub(err)}") from err
    try:
        git("push", "--quiet", url, f"HEAD:refs/heads/{branch}")
    except (subprocess.SubprocessError, OSError) as err:
        # not on Forgejo, so not here either — the checkout goes back to mirroring it
        subprocess.run(["git", "-C", str(checkout), "reset", "--hard", "--quiet", "HEAD~1"], capture_output=True)
        if isinstance(err, subprocess.CalledProcessError):
            raise SubmoduleConflict(f"The repository didn't accept the change: {scrub(err)}") from err
        raise SubmoduleError(f"Could not save to the repository: {scrub(err)}") from err
    _last_sync.pop(repo_name, None)
    return content_version(data)
