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


# What a submodule folder shows inside praxis.md: notes, PDFs and images.
# Anything else in the repo (code, data, …) is hidden here, never deleted.
VIEWABLE = {
    ".md": "md", ".markdown": "md", ".pdf": "pdf",
    ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image", ".webp": "image", ".svg": "image",
}
KEEP_FILE = ".gitkeep"  # git can't hold an empty directory — a new folder gets this


def file_kind(name: str) -> str | None:
    return VIEWABLE.get(Path(name).suffix.lower())


def shows_in_praxis(directory: Path) -> bool:
    """Whether a directory is listed: it holds something praxis.md shows, or it
    was made empty on purpose (a .gitkeep) — a `src/` of code alone isn't."""
    for dirpath, dirnames, filenames in os.walk(directory):
        dirnames[:] = [d for d in dirnames if d != ".git" and not (Path(dirpath) / d).is_symlink()]
        if any((file_kind(f) or f == KEEP_FILE) and not (Path(dirpath) / f).is_symlink() for f in filenames):
            return True
    return False


def blob_version(data: bytes) -> str:
    """git's own blob id for these bytes — the version an edit is based on, so
    the text that version stood for can be pulled back out of the repo to merge."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class SubmoduleInvalid(SubmoduleError):
    """The request itself can't be done (name taken, bad path, a folder with files praxis.md doesn't show) — the caller's to fix, unlike a Forgejo failure."""


class SubmoduleConflict(SubmoduleError):
    """Something changed on Forgejo under the caller. `payload` is what the API
    hands back (same shape as a conflicting note save: conflict/reason/version/…)."""

    def __init__(self, message: str, payload: dict | None = None):
        super().__init__(message)
        self.payload = payload or {"conflict": True, "reason": message}


def _scrub(err) -> str:
    detail = (getattr(err, "stderr", b"") or b"").decode("utf-8", "replace")
    return (detail.replace(ADMIN_PASSWORD, "***") if ADMIN_PASSWORD else detail).strip() or err.__class__.__name__


def commit_changes(checkout: Path, repo_name: str, message, author: str, mutate):
    """The one way anything is written to a submodule's repo: bring the checkout
    up to date with Forgejo, let `mutate(checkout)` change files (it may raise
    SubmoduleError/SubmoduleConflict — then nothing is kept), commit as `author`,
    push to the default branch. Never a force-push (the branch is protected
    anyway). A rejected push is undone locally, so the checkout only ever holds
    what's on Forgejo. `message` is a string or a callable(result). Returns
    whatever `mutate` returned."""
    branch = sync_checkout(checkout, repo_name, force=True)  # SubmoduleError if Forgejo can't be reached
    env = {
        **os.environ, "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": author, "GIT_AUTHOR_EMAIL": f"{author}@praxis.local",
        "GIT_COMMITTER_NAME": author, "GIT_COMMITTER_EMAIL": f"{author}@praxis.local",
    }
    url = forgejo.authenticated_clone_url(ARCHEION_URL, SUBMODULES_ORG, repo_name, ADMIN_USERNAME, ADMIN_PASSWORD)

    def git(*args, check=True):
        return subprocess.run(["git", "-C", str(checkout), *args], check=check, capture_output=True, timeout=30, env=env)

    def restore(to="HEAD"):
        subprocess.run(["git", "-C", str(checkout), "reset", "--hard", "--quiet", to], capture_output=True, env=env)
        subprocess.run(["git", "-C", str(checkout), "clean", "-fdq"], capture_output=True, env=env)

    try:
        result = mutate(checkout)
        git("add", "-A")
        if git("diff", "--cached", "--quiet", check=False).returncode == 0:
            return result  # nothing actually changed
        git("commit", "--quiet", "-m", message(result) if callable(message) else message)
    except SubmoduleError:
        restore()
        raise
    except (subprocess.SubprocessError, OSError) as err:
        restore()
        raise SubmoduleError(f"Could not save to the repository: {_scrub(err)}") from err
    try:
        git("push", "--quiet", url, f"HEAD:refs/heads/{branch}")
    except (subprocess.SubprocessError, OSError) as err:
        restore("HEAD~1")
        if isinstance(err, subprocess.CalledProcessError):
            raise SubmoduleConflict(f"The repository didn't accept the change: {_scrub(err)}") from err
        raise SubmoduleError(f"Could not save to the repository: {_scrub(err)}") from err
    _last_sync.pop(repo_name, None)
    return result


def _blob_text(checkout: Path, sha: str) -> str | None:
    if not sha or not all(c in "0123456789abcdef" for c in sha.lower()):
        return None
    out = subprocess.run(["git", "-C", str(checkout), "cat-file", "blob", sha], capture_output=True)
    return out.stdout.decode("utf-8", "replace") if out.returncode == 0 else None


def save_note(checkout: Path, repo_name: str, relpath: str, text: str, base_version: str, author: str) -> dict:
    """An edit of an existing note, merged like a normal note's: if the file
    changed on Forgejo since `base_version`, the two edits are merged (three-way,
    from the repo's own history); overlapping lines raise SubmoduleConflict whose
    payload carries the text with conflict markers to resolve by hand."""
    from . import git_store  # not at import time: git_store is heavier than this module needs on its own

    def mutate(co: Path) -> dict:
        target = co / relpath
        if not target.is_file():
            raise SubmoduleConflict("This note no longer exists on the repository.")
        current = target.read_bytes()
        current_version = blob_version(current)
        new_text, merged = text, False
        if base_version != current_version:
            base = _blob_text(co, base_version)
            if base is None:
                raise SubmoduleConflict("Someone else changed this note and the version you started from is gone — reload to see the latest.", {
                    "conflict": True,
                    "reason": "Someone else changed this note and the version you started from is gone — reload to see the latest.",
                    "current_body": current.decode("utf-8", "replace"), "version": current_version,
                })
            merged_text, had_conflicts = git_store.merge_body(base, current.decode("utf-8", "replace"), text)
            if had_conflicts:
                reason = "Someone else edited this note at the same time. Resolve the conflict markers below and save again."
                raise SubmoduleConflict(reason, {"conflict": True, "reason": reason, "merged_body": merged_text, "version": current_version})
            if not merged_text.endswith("\n") and (current.endswith(b"\n") or text.endswith("\n")):
                merged_text += "\n"  # merge_body was written for note bodies and drops the last newline; a file keeps its own
            new_text, merged = merged_text, True
        target.write_bytes(new_text.encode("utf-8"))
        return {"merged": merged, "body": new_text if merged else None, "version": blob_version(new_text.encode("utf-8"))}

    return commit_changes(checkout, repo_name, lambda r: f"Merge concurrent edits to {relpath}" if r["merged"] else f"Edit {relpath}", author, mutate)


def _target(co: Path, relpath: str) -> Path:
    """`relpath` inside the checkout — never .git, never outside, never through a symlink."""
    parts = [p for p in relpath.split("/") if p]
    if not parts or any(p in (".", "..", ".git") for p in parts):
        raise SubmoduleInvalid("Invalid path.")
    target = co.joinpath(*parts)
    probe = co
    for part in parts[:-1]:
        probe = probe / part
        if probe.is_symlink():
            raise SubmoduleInvalid("Invalid path.")
    if target.is_symlink() or not target.resolve().is_relative_to(co.resolve()):
        raise SubmoduleInvalid("Invalid path.")
    return target


def create_note(checkout: Path, repo_name: str, relpath: str, text: str, author: str) -> None:
    def mutate(co: Path) -> None:
        target = _target(co, relpath)
        if target.exists():
            raise SubmoduleInvalid(f"{target.name} already exists here.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    commit_changes(checkout, repo_name, f"Add {relpath}", author, mutate)


def create_folder(checkout: Path, repo_name: str, relpath: str, author: str) -> None:
    def mutate(co: Path) -> None:
        target = _target(co, relpath)
        if target.exists():
            raise SubmoduleInvalid(f"{target.name} already exists here.")
        target.mkdir(parents=True)
        (target / KEEP_FILE).touch()
    commit_changes(checkout, repo_name, f"Add folder {relpath}", author, mutate)


def store_file(checkout: Path, repo_name: str, relpath: str, data: bytes, author: str) -> None:
    def mutate(co: Path) -> None:
        target = _target(co, relpath)
        if target.exists():
            raise SubmoduleInvalid(f"{target.name} already exists here.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    commit_changes(checkout, repo_name, f"Add {relpath}", author, mutate)


def delete_entry(checkout: Path, repo_name: str, relpath: str, author: str) -> None:
    def mutate(co: Path) -> None:
        target = _target(co, relpath)
        if target.is_file():
            if not file_kind(target.name):
                raise SubmoduleInvalid("praxis.md only manages notes, PDFs and images.")
            target.unlink()
            return
        if not target.is_dir():
            raise SubmoduleInvalid("Nothing to delete there.")
        # a folder can hold files praxis.md doesn't show — refuse rather than delete what nobody can see
        for dirpath, dirnames, filenames in os.walk(target):
            dirnames[:] = [d for d in dirnames if d != ".git"]
            hidden = [f for f in filenames if not file_kind(f) and f != KEEP_FILE]
            if hidden:
                raise SubmoduleInvalid(f"This folder also holds files praxis.md doesn't show (like {hidden[0]}) — delete it from git instead.")
        shutil.rmtree(target)
    commit_changes(checkout, repo_name, f"Delete {relpath}", author, mutate)


def move_entry(checkout: Path, repo_name: str, src: str, dst: str, author: str) -> None:
    """Rename or move a note/PDF/image or a whole folder — `dst` is the full new path."""
    def mutate(co: Path) -> None:
        source, target = _target(co, src), _target(co, dst)
        if not source.exists():
            raise SubmoduleInvalid("Nothing to move there.")
        if source.is_file() and not file_kind(source.name):
            raise SubmoduleInvalid("praxis.md only manages notes, PDFs and images.")
        if source.is_file() and target.suffix.lower() != source.suffix.lower():
            raise SubmoduleInvalid("Keep the file's extension.")
        if target.exists():
            raise SubmoduleInvalid(f"{target.name} already exists there.")
        if source.is_dir() and target.resolve().is_relative_to(source.resolve()):
            raise SubmoduleInvalid("A folder can't go inside itself.")
        target.parent.mkdir(parents=True, exist_ok=True)
        source.rename(target)
    commit_changes(checkout, repo_name, f"Move {src} to {dst}", author, mutate)
