import asyncio
import datetime
import json
import logging
import mimetypes
import re
import secrets
import shutil
import subprocess
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from urllib.parse import quote, unquote

import frontmatter
import git
import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.middleware.sessions import SessionMiddleware

from . import archeion_mirror, bib, config, events, scopes, settings, git_store, highlights, index, state_db, storage, submodules, vault
from .permissions import check_body_save, check_folder_write, check_header_save


def _close_project(slug: str) -> None:
    """Reseal an open project and drop its cached repo handle — the one
    place both of those have to happen together, whether it's an idle
    timeout, an explicit lock, or shutdown (see lifespan/sweep below)."""
    vault.lock_project(slug, on_before_wipe=git_store.forget_repo)


async def _idle_sweep_loop() -> None:
    """Reseal any project nobody's touched in a while — see
    vault.IDLE_TIMEOUT_SECONDS. A minute's granularity is plenty; nothing
    here is time-critical."""
    while True:
        await asyncio.sleep(60)
        with git_store.LOCK:
            vault.sweep_idle(on_before_wipe=git_store.forget_repo)


@asynccontextmanager
async def lifespan(app: FastAPI):
    git_store.repo(config.WORKSPACE_DIR)  # create/open the shared workspace repo (note bases + unencrypted projects)
    git_store.ensure_baseline_commit(config.WORKSPACE_DIR)  # see its docstring — a one-time bootstrap for a pre-existing workspace
    config.ensure_default_templates()  # seed workspace/templates/ once — see its docstring
    index.rebuild_all()  # the index is a cache — always rebuilt fresh from the files at startup
    sweep_task = asyncio.create_task(_idle_sweep_loop())
    _migrate_personal_project_statuses()
    migrated = _migrate_projects_to_research()
    asyncio.get_running_loop().run_in_executor(None, _backfill_archeion_mirrors)
    for slug in migrated:
        asyncio.get_running_loop().run_in_executor(None, _mirror_project_to_archeion, slug, "praxis", "Adopt the research workflow")
    yield
    sweep_task.cancel()
    with git_store.LOCK:
        vault.lock_all(on_before_wipe=git_store.forget_repo)  # don't leave any project decrypted on disk across a restart


app = FastAPI(title="praxis.md", lifespan=lifespan)

# Dev-only default — override with a real secret via PRAXIS_SESSION_SECRET
# before this ever runs anywhere but a single developer's machine; it's
# what signs the session cookie.
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.SESSION_SECRET,
    same_site="lax",
)


@app.exception_handler(vault.ProjectLocked)
def _project_locked_handler(request: Request, exc: vault.ProjectLocked):
    return JSONResponse(status_code=423, content={"locked": True, "slug": exc.slug, "detail": str(exc)})


class LoginRequest(BaseModel):
    username: str


class MemberRequest(BaseModel):
    # who: an existing username, or an email for someone who hasn't signed
    # in yet (see _member_username). Changing a member's role sends the username.
    username: str | None = None
    role: str = config.DEFAULT_ROLE
    email: str | None = None


class TransferOwnerRequest(BaseModel):
    new_owner: str


class RenameRequest(BaseModel):
    filename: str  # basename only, no extension — see _rename_item_file


class SubmoduleFileSave(BaseModel):
    path: str  # submodule folder + path inside the repo, like GET .../submodule-file
    content: str
    base: str  # the version (X-Content-Version) the edit started from


class FolderRequest(BaseModel):
    path: str  # relative to the notes root, e.g. "meetings" or "meetings/2026"


class FolderSettingsRequest(BaseModel):
    """The gear-icon panel on a folder — a full replace of its write-ACL,
    same "always submits everything it currently shows" pattern as a
    project member's role or an item's header (see docs/design/schema.md)."""

    users: list[str] = []


class FolderRenameRequest(BaseModel):
    name: str  # the folder's new last segment only — renaming never moves it to another parent


class MoveRequest(BaseModel):
    folder: str  # relative to the notes root; "" moves it back to the root


class UserProfileRequest(BaseModel):
    full_name: str | None = None
    photo: str | None = None  # a data: URI (see set_user_profile) — full replace, like the header form


class KbConfigRequest(BaseModel):
    name: str
    icon: str


class StatusEntry(BaseModel):
    name: str
    original: str | None = None  # the name it had before this save — how a rename is told apart from remove+add
    color: str | None = None
    archived: bool = False


class StatusesRequest(BaseModel):
    statuses: list[StatusEntry]
    kind: Literal["investigation", "task", "artifact"] = "task"  # which list — see config.get_statuses


class WorkflowRequest(BaseModel):
    research: bool


class ProjectConfigRequest(BaseModel):
    name: str
    icon: str


class ArchiveRequest(BaseModel):
    archived: bool


class DeleteScopeRequest(BaseModel):
    confirm: str  # the scope's current name, typed by the person deleting it


class NewScopeRequest(BaseModel):
    """Creating a project or note base — just a name (icon optional, falls
    back to the type's default). Slug is derived from the name server-side,
    never supplied by the client (see config.create_project/create_kb)."""

    name: str
    icon: str | None = None


class CreateRequest(BaseModel):
    type: Literal["task", "knowledge"]
    title: str = ""  # becomes the body's H1 — see _apply_title
    template: str | None = None
    assigned_to: list[str] = []
    tags: list[str] = []
    due_date: str | None = None
    priority: str | None = None  # tasks only — one of config.PRIORITIES
    status: str | None = None
    parent: str | None = None
    folder: str | None = None  # notes only — which subfolder of knowledge/ to create it in
    # research workflow only (see _apply_research_fields)
    kind: Literal["investigation", "task", "artifact"] | None = None
    hypothesis: str | None = None
    proof_criterion: str | None = None
    artifact_type: str | None = None
    evidence: list[str] | None = None


class SaveRequest(BaseModel):
    body: str
    # the blob version the client started editing from (see GET .../items/{id});
    # omitted (or stale) just falls back to last-write-wins — see _save_item
    base_version: str | None = None


class HeaderUpdateRequest(BaseModel):
    """The owner-editable header fields, sent as a full replace (the client's
    structured form always submits every current value, never a partial
    patch) — see docs/design/schema.md#editor. status/due_date only apply
    to tasks and are ignored for knowledge; assigned_to applies to both
    ("Assigned to" vs "Users" in the UI — see check_body_save)."""

    tags: list[str] = []
    parent: str | None = None
    status: str | None = None
    due_date: str | None = None
    priority: str | None = None  # tasks only; None clears it (full replace, like every other field)
    assigned_to: list[str] = []
    # Research workflow fields — unlike the ones above, None means "leave as
    # is", so callers that rebuild a header from an item (dragging a card,
    # accepting a status request) don't have to know about them.
    kind: Literal["investigation", "task", "artifact"] | None = None
    hypothesis: str | None = None
    proof_criterion: str | None = None
    artifact_type: str | None = None
    evidence: list[str] | None = None


def _check_priority(value: str | None) -> str | None:
    value = (value or "").strip().lower() or None
    if value is not None and value not in config.PRIORITIES:
        raise HTTPException(400, f"Invalid priority: {value!r} (one of {', '.join(config.PRIORITIES)}).")
    return value


def get_current_user(request: Request) -> str:
    user = request.session.get("user")
    if not user:
        raise HTTPException(401, "Not logged in")
    return user


def require_project_access(slug: str, user: str = Depends(get_current_user)) -> str:
    if slug not in config.list_projects():
        raise HTTPException(404, "Project not found")
    members = scopes.members(scopes.project(slug))
    if members and user not in members:
        raise HTTPException(403, f"'{user}' is not a member of project '{slug}'")
    return user


def require_project_admin(slug: str, user: str = Depends(require_project_access)) -> str:
    if not scopes.is_admin(scopes.project(slug), user):
        raise HTTPException(403, f"'{user}' is not an admin of project '{slug}'")
    return user


def require_project_editor(slug: str, user: str = Depends(require_project_access)) -> str:
    if not scopes.can_edit(scopes.project(slug), user):
        raise HTTPException(403, f"'{user}' has guest (read-only) access to project '{slug}'")
    return user


def require_kb_access(slug: str, user: str = Depends(get_current_user)) -> str:
    if slug not in config.list_knowledge_bases():
        raise HTTPException(404, "Note base not found")
    members = scopes.members(scopes.kb(slug))
    if members and user not in members:
        raise HTTPException(403, f"'{user}' is not a member of note base '{slug}'")
    return user


def require_kb_admin(slug: str, user: str = Depends(require_kb_access)) -> str:
    if not scopes.is_admin(scopes.kb(slug), user):
        raise HTTPException(403, f"'{user}' is not an admin of note base '{slug}'")
    return user


def require_kb_editor(slug: str, user: str = Depends(require_kb_access)) -> str:
    if not scopes.can_edit(scopes.kb(slug), user):
        raise HTTPException(403, f"'{user}' has guest (read-only) access to note base '{slug}'")
    return user


# --- shared helpers, parametrized by scope directory ---


def _notes_root(scope_dir: Path) -> Path:
    return scope_dir / "knowledge"


def _is_project_scope(scope_dir: Path) -> bool:
    return scope_dir.parent == config.PROJECTS_DIR


def _scope_channel(scope_dir: Path) -> str:
    """The events.py channel name for a scope directory — "project:<slug>"
    or "kb:<slug>" — so a single publish reaches every client subscribed to
    that project/note base's SSE stream, see events."""
    return scopes.of_dir(scope_dir).channel


def _role_for_scope(scope_dir: Path, user: str) -> str:
    """A project's or a note base's role for `user`, whichever this
    scope_dir is — used by folder-level checks (check_folder_write) that
    don't otherwise care which kind of scope they're in, same
    parametrized-by-scope_dir spirit as every other helper in this file."""
    return scopes.role(scopes.of_dir(scope_dir), user)


async def _sse_stream(request: Request, channel: str):
    q = events.bus.subscribe(channel)
    try:
        while True:
            if await request.is_disconnected():
                break
            try:
                event = await asyncio.wait_for(q.get(), timeout=15)
                yield f"data: {json.dumps(event)}\n\n"
            except asyncio.TimeoutError:
                yield ": keep-alive\n\n"  # SSE comment line — keeps proxies/browsers from timing out the connection
    finally:
        events.bus.unsubscribe(channel, q)


def _publish_item_changed(scope_dir: Path, item_id: str | None, acting_user: str) -> None:
    """Tell every client subscribed to this scope's SSE stream that an item
    changed — the frontend refreshes its list and, if it's the item
    currently open, offers to reload rather than silently overwriting an
    in-progress edit. `by` lets the saving client's own tab recognize and
    ignore its own change instead of notifying itself. Only called when
    commit_all actually made a commit (rewriting identical bytes is a no-op,
    not a real change)."""
    events.bus.publish(_scope_channel(scope_dir), {"type": "item_changed", "id": item_id, "by": acting_user})


def _mirror_project_to_archeion(slug: str, acting_user: str, message: str) -> None:
    """Best-effort push of a project's current state to its archeion mirror
    (see archeion_mirror.py) — called after every project-scope item
    mutation. Never touches an encrypted project: its whole point is
    staying off any second copy, mirror included."""
    if vault.has_vault(slug):
        return
    archeion_mirror.sync_project(slug, scopes.name(scopes.project(slug)), config.project_dir(slug), acting_user, message)


def _sync_project_collaborators_to_archeion(slug: str) -> None:
    if vault.has_vault(slug):
        return
    archeion_mirror.sync_collaborators(
        slug, scopes.name(scopes.project(slug)), scopes.members(scopes.project(slug)), lambda u: config.get_user_profile(u).get("email")
    )


def _mirror_kb_to_archeion(slug: str, acting_user: str, message: str) -> None:
    archeion_mirror.sync_project(
        archeion_mirror.kb_repo_name(slug), scopes.name(scopes.kb(slug)), config.kb_dir(slug), acting_user, message
    )


def _sync_kb_collaborators_to_archeion(slug: str) -> None:
    archeion_mirror.sync_collaborators(
        archeion_mirror.kb_repo_name(slug),
        scopes.name(scopes.kb(slug)),
        scopes.members(scopes.kb(slug)),
        lambda u: config.get_user_profile(u).get("email"),
    )


def _backfill_archeion_mirrors() -> None:
    """Brings every project and note base's archeion mirror (repo, content
    and member access) up to date — run once at startup so scopes that
    predate the mirror, or whose members were set before collaborator sync
    existed, show up for everyone in them without needing an edit first.
    Best-effort like everything in archeion_mirror."""
    for slug in config.list_projects():
        if vault.has_vault(slug):
            continue
        _mirror_project_to_archeion(slug, "praxis", "Sync mirror")
        _sync_project_collaborators_to_archeion(slug)
    for slug in config.list_knowledge_bases():
        _mirror_kb_to_archeion(slug, "praxis", "Sync mirror")
        _sync_kb_collaborators_to_archeion(slug)


def _sanitize_relpath(raw: str) -> str:
    """A folder path made only of sanitized segments, "/"-joined — used for
    both creating a folder and placing/moving a note into one. Empty
    segments (leading/trailing/doubled slashes, ".", "..") are dropped
    rather than rejected, so "a//b/" and "a/b" land the same place. Spaces
    are kept (runs collapsed to one) — a folder is named for people to read
    in the tree, unlike a note's file, which is addressed by its id."""
    parts = [re.sub(r"[^\w\- ]", "-", re.sub(r"\s+", " ", part).strip()) for part in raw.split("/")]
    return "/".join(p for p in parts if p and p != "." and p != "..")


def _refuse_inside_submodule(root: Path, safe_path: str) -> None:
    """The workspace's own notes/folders/attachments are written straight to
    disk and committed to the workspace repo — inside a submodule folder that
    would leave files in its checkout that no repo has. Those folders are
    written through the submodule routes only (commits on their own repo)."""
    for key in config.read_submodules_registry(root):
        if safe_path == key or safe_path.startswith(key + "/"):
            raise HTTPException(400, "That folder is a git repository — add to it from its own folder view.")


def _list_items(scope_dir: Path) -> list[dict]:
    return index.list_items(config.resolve_content_dir(scope_dir))


def _folder_info(root: Path, path: str) -> dict:
    """One folder's listing entry. A submodule folder's metadata comes from
    the scope's .submodules.yml registry, never from inside the folder
    itself (see config.read_submodules_registry for why); anything else
    reads its own folder.yml (or the all-open defaults if it doesn't have
    one yet)."""
    submodule = config.read_submodules_registry(root).get(path)
    if submodule:
        remote = submodule.get("remote")
        return {
            "path": path, "owner": submodule.get("owner"), "type": "submodule", "users": [],
            "remote": remote, "remote_ssh": submodules.ssh_clone_url(remote),
        }
    cfg = config.read_folder_config(root / path)
    return {
        "path": path,
        "owner": cfg.get("owner"),
        "type": cfg.get("type") or config.DEFAULT_FOLDER_TYPE,
        "users": cfg.get("users") or [],
        "remote": cfg.get("remote"),
    }


def _list_folders(scope_dir: Path) -> list[dict]:
    """Every folder under knowledge/, flat (not just ones with notes
    directly in them — an empty folder someone just created has to be
    navigable too, and _list_items only sees files) — each with its
    folder.yml metadata (owner/type/remote), see _folder_info.

    Never descends into a submodule folder's own checkout (a directory with
    a `.git` entry directly inside it — see storage.all_files for the same
    check) — its subdirectories belong to its own separate repo, not this
    scope's folder tree."""
    root = _notes_root(config.resolve_content_dir(scope_dir))
    if not root.exists():
        return []
    found: list[str] = []

    def walk(d: Path, rel: str) -> None:
        for child in sorted(d.iterdir()):
            if not child.is_dir():
                continue
            child_rel = f"{rel}/{child.name}" if rel else child.name
            found.append(child_rel)
            if not (child / ".git").exists():
                walk(child, child_rel)

    walk(root, "")
    return [_folder_info(root, path) for path in sorted(found)]


def _create_folder(scope_dir: Path, req: FolderRequest, acting_user: str) -> dict:
    safe_path = _sanitize_relpath(req.path)
    if not safe_path:
        raise HTTPException(400, "Invalid folder path.")
    content_dir, git_root = config.resolve_scope(scope_dir)
    parent_path = "/".join(safe_path.split("/")[:-1])
    with git_store.LOCK:
        root = _notes_root(content_dir)
        _refuse_inside_submodule(root, safe_path)
        parent_meta = config.read_folder_config(root / parent_path) if parent_path else {}
        decision = check_folder_write(parent_meta, _role_for_scope(scope_dir, acting_user), acting_user)
        if not decision.allowed:
            raise HTTPException(403, decision.reason)

        folder_dir = root / safe_path
        folder_dir.mkdir(parents=True, exist_ok=True)
        # git tracks files, not directories — an empty folder needs a
        # placeholder to survive a fresh clone/checkout of the history
        (folder_dir / ".gitkeep").touch()
        config.write_folder_config(folder_dir, {"owner": acting_user, "type": config.DEFAULT_FOLDER_TYPE, "users": []})
        if git_store.commit_all(git_root, f"Create folder {safe_path}", acting_user):
            _publish_item_changed(scope_dir, None, acting_user)
    return _folder_info(root, safe_path)


def _move_item(scope_dir: Path, item_id: str, req: MoveRequest, acting_user: str) -> dict:
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        path = index.find_path_by_id(content_dir, item_id)
        if path is None:
            raise HTTPException(404, "Item not found")
        post = storage.load(path)
        if post.metadata.get("owner") != acting_user:
            raise HTTPException(403, "Only the owner can move this note.")
        if post.metadata.get("type") != "knowledge":
            raise HTTPException(400, "Only notes can be organized into folders.")

        dest_path = _sanitize_relpath(req.folder)
        _refuse_inside_submodule(_notes_root(content_dir), dest_path)
        dest_meta = config.read_folder_config(_notes_root(content_dir) / dest_path) if dest_path else {}
        decision = check_folder_write(dest_meta, _role_for_scope(scope_dir, acting_user), acting_user)
        if not decision.allowed:
            raise HTTPException(403, decision.reason)

        dest_dir = _notes_root(content_dir) / dest_path
        dest_dir.mkdir(parents=True, exist_ok=True)
        new_path = dest_dir / path.name
        if new_path != path and new_path.exists():
            raise HTTPException(409, f"A file named {new_path.name} already exists there.")
        path.rename(new_path)
        index.reindex_item(content_dir, new_path)
        if git_store.commit_all(git_root, f"Move {item_id} to {req.folder or '(root)'}", acting_user):
            _publish_item_changed(scope_dir, item_id, acting_user)
    return {"path": str(new_path.relative_to(content_dir))}


def _folder_owned_entirely_by(content_dir: Path, safe_path: str, acting_user: str) -> list[str]:
    """Every note id in this folder's subtree (itself plus nested
    subfolders) NOT owned by acting_user — empty means "yes, entirely
    theirs". Shared by _delete_folder (deleting requires this) and the
    submodule-conversion flow (converting a folder with existing content
    requires it too, same reasoning: an all-or-nothing action over content
    that includes someone else's work needs their notes' owner-only
    protection to still mean something)."""
    inside = [
        item for item in index.list_items(content_dir)
        if item.get("folder") == safe_path or (item.get("folder") or "").startswith(f"{safe_path}/")
    ]
    return sorted(item["id"] for item in inside if item.get("owner") != acting_user)


def _delete_folder(scope_dir: Path, raw_path: str, acting_user: str) -> dict:
    """Deleting a folder deletes everything inside it (notes and any
    nested subfolders) — allowed only when acting_user owns every note in
    that subtree, checked up front so it's all-or-nothing: no partial
    delete that leaves someone else's notes orphaned in a folder that no
    longer shows up in the tree. A note can never be another item's
    `parent` (only a task can be — see _check_parent_is_task), so unlike
    _delete_item there's no "still referenced elsewhere" case to guard.

    A submodule folder (docs/design/schema.md) is never actually deleted
    this way — see main.py's unlink_submodule_folder — but removing its
    local folder.yml/gitlink here would be equally destructive without the
    same protection, so this function doesn't special-case it: the route
    layer sends submodule folders to unlink_submodule_folder instead of
    calling this at all."""
    safe_path = _sanitize_relpath(raw_path)
    if not safe_path:
        raise HTTPException(400, "Invalid folder path.")
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        folder_dir = _notes_root(content_dir) / safe_path
        if not folder_dir.is_dir():
            raise HTTPException(404, "Folder not found.")

        not_owned = _folder_owned_entirely_by(content_dir, safe_path, acting_user)
        if not_owned:
            raise HTTPException(
                403,
                "Can only delete a folder if you own every note inside it — "
                f"not the owner of: {', '.join(not_owned)}.",
            )

        shutil.rmtree(folder_dir)
        index.rebuild_scope(content_dir)
        if git_store.commit_all(git_root, f"Delete folder {safe_path}", acting_user):
            _publish_item_changed(scope_dir, None, acting_user)
    return {"path": safe_path}


_ATTACHMENT_FOLDER_PARAM = re.compile(r"(/attachments/[^?\s)\"']+\?folder=)([^)\s\"'&#]*)")


def _rewrite_attachment_links(content_dir: Path, old_path: str, new_path: str) -> None:
    """A note embeds an attachment by URL — `.../attachments/{file}?folder=
    {path}` (see app.js's attachmentUrl) — so a folder rename has to rewrite
    every such link pointing into the renamed subtree, or those images and
    PDFs break. Any note in the scope can embed them, not only notes inside
    the folder itself, hence the whole-scope scan."""
    def fix(match: re.Match) -> str:
        folder = unquote(match.group(2))
        if folder == old_path or folder.startswith(old_path + "/"):
            return match.group(1) + quote(new_path + folder[len(old_path):], safe="")
        return match.group(0)

    for path in storage.all_files(content_dir):
        text = path.read_text(encoding="utf-8")
        updated = _ATTACHMENT_FOLDER_PARAM.sub(fix, text)
        if updated != text:
            path.write_text(updated, encoding="utf-8")


def _rename_folder(scope_dir: Path, raw_path: str, req: FolderRenameRequest, acting_user: str) -> dict:
    """Renames a folder in place (same parent, new last segment) — its notes,
    attachments and subfolders go with it. Same who-may rule as the settings
    panel (_update_folder_settings): the folder's owner, an admin, or anyone
    if it has no owner yet — unlike _delete_folder nobody's notes are lost,
    so owning every note inside isn't required. A submodule folder, or one
    holding a submodule, is refused: its path is baked into .gitmodules,
    the registry and its Forgejo repo's name."""
    safe_path = _sanitize_relpath(raw_path)
    new_name = _sanitize_relpath(req.name.replace("/", " "))
    if not safe_path or not new_name:
        raise HTTPException(400, "Invalid folder name.")
    parent_path = "/".join(safe_path.split("/")[:-1])
    new_path = f"{parent_path}/{new_name}" if parent_path else new_name
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        root = _notes_root(content_dir)
        folder_dir = root / safe_path
        if not folder_dir.is_dir():
            raise HTTPException(404, "Folder not found.")
        if new_path == safe_path:
            return _folder_info(root, safe_path)
        registry = config.read_submodules_registry(root)
        _refuse_inside_submodule(root, safe_path)
        if any(key.startswith(safe_path + "/") for key in registry):
            raise HTTPException(400, "This folder holds a git repository folder — it can't be renamed.")

        owner = config.read_folder_config(folder_dir).get("owner")
        if owner is not None and acting_user != owner and _role_for_scope(scope_dir, acting_user) != "admin":
            raise HTTPException(403, f"Only {owner} (or an admin) can rename this folder.")
        new_dir = root / new_path
        # a case-only rename on a case-insensitive disk is the same directory
        if new_dir.exists() and not (new_dir.samefile(folder_dir)):
            raise HTTPException(409, f"A folder named {new_name} already exists there.")

        folder_dir.rename(new_dir)
        _rewrite_attachment_links(content_dir, safe_path, new_path)
        index.rebuild_scope(content_dir)
        if git_store.commit_all(git_root, f"Rename folder {safe_path} to {new_path}", acting_user):
            _publish_item_changed(scope_dir, None, acting_user)
    return _folder_info(root, new_path)


def _update_folder_settings(scope_dir: Path, raw_path: str, req: FolderSettingsRequest, acting_user: str) -> dict:
    """The gear-icon panel: only the folder's own owner (or a project/kb
    admin, same escape hatch admins get everywhere else) can change who
    else is allowed to write there — see permissions.check_folder_write for
    how `users` is then used. A folder with no folder.yml yet (created
    before this feature, or the root) gets one now, owned by whoever's
    editing it first."""
    safe_path = _sanitize_relpath(raw_path)
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        root = _notes_root(content_dir)
        folder_dir = root / safe_path
        if not folder_dir.is_dir():
            raise HTTPException(404, "Folder not found.")
        if safe_path in config.read_submodules_registry(root):
            raise HTTPException(400, "A submodule folder has no write-user list — anyone with editor access can push.")
        cfg = config.read_folder_config(folder_dir)
        owner = cfg.get("owner")
        role = _role_for_scope(scope_dir, acting_user)
        if owner is not None and acting_user != owner and role != "admin":
            raise HTTPException(403, f"Only {owner} (or an admin) can change this folder's settings.")
        cfg = config.set_folder_users(folder_dir, acting_user, req.users)
        git_store.commit_all(git_root, f"Update settings for folder {safe_path}", acting_user)
    return _folder_info(root, safe_path)


def _submodule_repo_name(scope_dir: Path, safe_path: str) -> str:
    kind = "project" if _is_project_scope(scope_dir) else "kb"
    return f"{kind}-{scope_dir.name}-{re.sub(r'[/ ]', '-', safe_path)}"


def _member_roles_for_scope(scope_dir: Path) -> dict[str, str]:
    return scopes.member_roles(scopes.of_dir(scope_dir))


def _sync_submodule_collaborators(scope_dir: Path) -> None:
    """Resync every submodule folder's Forgejo collaborators to this
    scope's current member list — called wherever project/kb membership
    changes, same trigger points as _sync_project_collaborators_to_archeion.
    Best-effort (submodules.sync_collaborators already never raises) and
    skips entirely for an encrypted-and-currently-locked project — there's
    nothing to resync since submodules aren't supported there in the first
    place (see _convert_folder_to_submodule)."""
    try:
        content_dir = config.resolve_content_dir(scope_dir)
    except vault.ProjectLocked:
        return
    root = _notes_root(content_dir)
    registry = config.read_submodules_registry(root)
    if not registry:
        return
    member_roles = _member_roles_for_scope(scope_dir)
    for path in registry:
        submodules.sync_collaborators(
            _submodule_repo_name(scope_dir, path), member_roles, lambda u: config.get_user_profile(u).get("email")
        )


def _convert_folder_to_submodule(scope_dir: Path, raw_path: str, acting_user: str) -> dict:
    """Turns an existing (possibly non-empty) folder into a real git
    submodule — see docs/design/schema.md, "Pastas submódulo". Requires
    owning every note already in that folder's subtree, same rule and same
    reasoning as _delete_folder (this is just as all-or-nothing an action
    over content that might include someone else's work)."""
    safe_path = _sanitize_relpath(raw_path)
    if not safe_path:
        raise HTTPException(400, "The notes root itself can't become a submodule.")
    if _is_project_scope(scope_dir) and vault.has_vault(scope_dir.name):
        # reaching Forgejo on every unlock, and keeping a live external git
        # remote for content whose whole point is staying off any second
        # copy, both argue against supporting this here (see
        # docs/design/schema.md for the fuller reasoning)
        raise HTTPException(400, "Submodule folders aren't supported in an encrypted project.")
    content_dir, git_root = config.resolve_scope(scope_dir)

    with git_store.LOCK:
        root = _notes_root(content_dir)
        folder_dir = root / safe_path
        if not folder_dir.is_dir():
            raise HTTPException(404, "Folder not found.")
        if safe_path in config.read_submodules_registry(root):
            raise HTTPException(400, "This folder is already a submodule.")

        not_owned = _folder_owned_entirely_by(content_dir, safe_path, acting_user)
        if not_owned:
            raise HTTPException(
                403,
                "Can only convert a folder to a submodule if you own every note inside it — "
                f"not the owner of: {', '.join(not_owned)}.",
            )

        repo_name = _submodule_repo_name(scope_dir, safe_path)
        try:
            admin_url = submodules.create_submodule_repo(repo_name)
        except submodules.SubmoduleError as err:
            raise HTTPException(400, str(err))

        existing_files = [p for p in folder_dir.iterdir() if p.name not in (".gitkeep", "folder.yml", config.ATTACHMENTS_INDEX_FILENAME)]
        if existing_files:
            tmp_dir = Path(tempfile.mkdtemp(prefix="praxis-submodule-"))
            try:
                clone = git.Repo.clone_from(admin_url, tmp_dir)
                for item in existing_files:
                    dest = tmp_dir / item.name
                    if item.is_dir():
                        shutil.copytree(item, dest)
                    else:
                        shutil.copy2(item, dest)
                actor = git.Actor(acting_user, f"{acting_user}@praxis.local")
                clone.git.add(A=True)
                if clone.is_dirty(index=True, working_tree=False, untracked_files=True):
                    clone.index.commit(f"Initial content from {safe_path}", author=actor, committer=actor)
                    clone.git.push("origin", "HEAD")
            finally:
                shutil.rmtree(tmp_dir, ignore_errors=True)

        relpath = str(folder_dir.relative_to(git_root))
        git_root_repo = git_store.repo(git_root)
        git_root_repo.git.rm("-r", relpath)
        git_store.add_submodule(git_root, relpath, admin_url, clean_url=submodules.public_clone_url(repo_name))

        config.register_submodule(root, safe_path, acting_user, submodules.public_clone_url(repo_name))
        submodules.sync_collaborators(repo_name, _member_roles_for_scope(scope_dir), lambda u: config.get_user_profile(u).get("email"))

        index.rebuild_scope(content_dir)  # any notes that used to be in this folder are gone from here now
        git_store.commit_all(git_root, f"Convert folder {safe_path} to a submodule", acting_user)
        _publish_item_changed(scope_dir, None, acting_user)
    return _folder_info(root, safe_path)


def _delete_folder_or_unlink(scope_dir: Path, raw_path: str, acting_user: str) -> dict:
    """Route-layer dispatch for the one DELETE endpoint a folder tile's
    delete button always calls: a submodule folder unlinks (see
    _unlink_submodule_folder), a normal one really deletes (_delete_folder)
    — _delete_folder itself doesn't know about submodules at all, by
    design (see its own docstring)."""
    safe_path = _sanitize_relpath(raw_path)
    content_dir = config.resolve_content_dir(scope_dir)
    if safe_path in config.read_submodules_registry(_notes_root(content_dir)):
        return _unlink_submodule_folder(scope_dir, raw_path, acting_user)
    return _delete_folder(scope_dir, raw_path, acting_user)


def _unlink_submodule_folder(scope_dir: Path, raw_path: str, acting_user: str) -> dict:
    """Removes the submodule reference from this scope's tree — never the
    underlying Forgejo repo itself (see git_store.remove_submodule's
    docstring). Anyone who can edit this scope can unlink one — matching
    the "no per-person granularity" design of a submodule folder, unlike
    _delete_folder's owner-of-everything-inside rule for a normal one."""
    safe_path = _sanitize_relpath(raw_path)
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        root = _notes_root(content_dir)
        if safe_path not in config.read_submodules_registry(root):
            raise HTTPException(404, "This isn't a submodule folder.")
        relpath = str((root / safe_path).relative_to(git_root))
        git_store.remove_submodule(git_root, relpath)
        config.unregister_submodule(root, safe_path)
        git_store.commit_all(git_root, f"Unlink submodule folder {safe_path} (repo kept on Forgejo)", acting_user)
        _publish_item_changed(scope_dir, None, acting_user)
    return {"path": safe_path}


def _sanitize_filename(raw: str) -> str:
    """Basename-only sanitizing for an uploaded file — keeps the extension
    (needed for content-type/allowlist checks and for the browser to know
    how to render it), sanitizes everything before it the same way
    _sanitize_relpath sanitizes a folder segment."""
    stem, _, ext = raw.rpartition(".")
    stem = re.sub(r"[^\w-]", "-", (stem or raw).strip()) or "file"
    return f"{stem}.{ext.lower()}" if ext else stem


def _unique_attachment_name(folder_dir: Path, name: str) -> str:
    if not (folder_dir / name).exists():
        return name
    stem, _, ext = name.rpartition(".")
    n = 2
    while (folder_dir / f"{stem}-{n}.{ext}").exists():
        n += 1
    return f"{stem}-{n}.{ext}"


def _list_attachments(scope_dir: Path, raw_path: str) -> list[dict]:
    """Every attachment directly in this folder (not recursive, same as
    notesInCurrentFolder client-side) — cross-referenced against what's
    actually still on disk, in case one was removed outside the app (same
    ground-truth-is-the-filesystem spirit as storage.py)."""
    safe_path = _sanitize_relpath(raw_path)
    content_dir = config.resolve_content_dir(scope_dir)
    folder_dir = _notes_root(content_dir) / safe_path
    entries = config.read_attachments_index(folder_dir)
    return [
        {"folder": safe_path, "filename": name, "owner": meta.get("owner"), "uploaded": meta.get("uploaded")}
        for name, meta in entries.items()
        if (folder_dir / name).is_file()
    ]


def _resolve_submodule_path(scope_dir: Path, raw_path: str) -> tuple[str, Path, str, dict]:
    """(submodule folder path, its checkout, the path inside the repo, the
    scope's submodule registry) for a folder/file path that starts inside a
    submodule folder — 404 otherwise. `..` segments are dropped, and the
    caller still has to check the final path stays inside the checkout."""
    parts = [p for p in raw_path.split("/") if p and p not in (".", "..")]
    content_dir, _git_root = config.resolve_scope(scope_dir)
    root = _notes_root(content_dir)
    registry = config.read_submodules_registry(root)
    sm_path = next((k for k in registry if parts[: len(k.split("/"))] == k.split("/")), None)
    if not sm_path:
        raise HTTPException(404, "This isn't a submodule folder.")
    checkout = root / sm_path
    if not (checkout / ".git").exists():
        raise HTTPException(404, "This submodule isn't checked out on the server.")
    return sm_path, checkout, "/".join(parts[len(sm_path.split("/")):]), registry


def _recorded_repo_name(scope_dir: Path, sm_path: str, registry: dict) -> str:
    """The repo's real name is whatever the recorded clone URL says —
    recomputing it from the slug would stop matching if the project were
    ever renamed."""
    remote = registry[sm_path].get("remote") or ""
    return remote.rstrip("/").rsplit("/", 1)[-1].removesuffix(".git") or _submodule_repo_name(scope_dir, sm_path)


def _last_change(checkout: Path, relpath: str) -> tuple[str | None, str | None]:
    """Who last committed to this path and when (date) — the repo's counterpart
    of a note's owner/modified columns."""
    out = subprocess.run(
        ["git", "-C", str(checkout), "log", "-1", "--format=%an%x1f%as", "--", relpath],
        capture_output=True, text=True, timeout=10,
    )
    if out.returncode != 0 or "\x1f" not in out.stdout:
        return None, None
    author, date = out.stdout.strip().split("\x1f", 1)
    return author or None, date or None


def _list_submodule_files(scope_dir: Path, raw_path: str) -> dict:
    """The notes, PDFs and images of a submodule folder (or of a directory
    inside it), read from its local checkout after bringing that up to date
    with what's on Forgejo — so what was pushed straight to archeion shows up
    here. If Forgejo can't be reached the last checkout is still listed, with
    `sync_error` saying why it may be stale."""
    sm_path, checkout, sub, registry = _resolve_submodule_path(scope_dir, raw_path)
    remote = registry[sm_path].get("remote") or ""
    repo_name = _recorded_repo_name(scope_dir, sm_path, registry)

    branch, sync_error = "", None
    with git_store.LOCK:
        try:
            branch = submodules.sync_checkout(checkout, repo_name)
        except submodules.SubmoduleError as err:
            sync_error = str(err)

    target = (checkout / sub).resolve()
    if not target.is_relative_to(checkout.resolve()) or not target.is_dir():
        raise HTTPException(404, "No such folder in this repository.")
    entries = []
    for child in sorted(target.iterdir(), key=lambda c: (not c.is_dir(), c.name.lower())):
        if child.name == ".git" or child.is_symlink():
            continue
        rel = f"{sub}/{child.name}" if sub else child.name
        if child.is_dir():
            if not submodules.shows_in_praxis(child):
                continue
            kind, size = "dir", None
        else:
            kind = submodules.file_kind(child.name)
            if not kind:
                continue
            size = child.stat().st_size
        author, modified = _last_change(checkout, rel) if len(entries) < 200 else (None, None)
        entries.append({"name": child.name, "kind": kind, "size": size, "author": author, "modified": modified})
    return {
        "submodule": sm_path,
        "subpath": sub,
        "remote": remote,
        "remote_ssh": submodules.ssh_clone_url(remote),
        "branch": branch,
        "sync_error": sync_error,
        "entries": entries,
    }


def _submodule_file_response(scope_dir: Path, raw_path: str) -> FileResponse:
    """One note/PDF/image out of a submodule folder's checkout, for the viewer
    inside praxis.md. Only the kinds listed above are ever served, and never
    anything outside the checkout (or through a symlink)."""
    sm_path, checkout, sub, registry = _resolve_submodule_path(scope_dir, raw_path)
    kind = submodules.file_kind(sub)
    if kind == "md":
        # a note is about to be opened (maybe for editing): don't hand out a copy older than the repo — best effort, the last checkout is still served if Forgejo can't be reached
        with git_store.LOCK:
            try:
                submodules.sync_checkout(checkout, _recorded_repo_name(scope_dir, sm_path, registry))
            except submodules.SubmoduleError:
                pass
    target = checkout / sub
    if not sub or not kind or target.is_symlink() or not target.is_file() or not target.resolve().is_relative_to(checkout.resolve()):
        raise HTTPException(404, "File not found.")
    if target.stat().st_size > config.MAX_UPLOAD_BYTES:
        raise HTTPException(413, "This file is too large to open here.")
    media_type = "text/markdown; charset=utf-8" if kind == "md" else (mimetypes.guess_type(target.name)[0] or "application/octet-stream")
    headers = {"X-Content-Type-Options": "nosniff"}
    if target.suffix.lower() == ".svg":
        # opened on its own an SVG could run script — as an <img> it can't,
        # and this makes the direct URL just as inert
        headers["Content-Security-Policy"] = "default-src 'none'; style-src 'unsafe-inline'; sandbox"
    if kind == "md":
        headers["X-Content-Version"] = submodules.blob_version(target.read_bytes())
    return FileResponse(target, media_type=media_type, content_disposition_type="inline", headers=headers)


def _submodule_write(scope_dir: Path, raw_path: str, action, *, need_sub: bool = True):
    """Runs one write against a submodule's repo (`action(checkout, repo_name,
    sub)`), holding the workspace lock, and turns the module's errors into
    HTTP ones: a conflict is 409, anything else about the repo 400/502."""
    sm_path, checkout, sub, registry = _resolve_submodule_path(scope_dir, raw_path)
    if need_sub and not sub:
        raise HTTPException(400, "That's the submodule folder itself.")
    repo_name = _recorded_repo_name(scope_dir, sm_path, registry)
    with git_store.LOCK:
        try:
            return action(checkout, repo_name, sub)
        except submodules.SubmoduleConflict as err:
            raise HTTPException(409, err.payload)
        except submodules.SubmoduleInvalid as err:
            raise HTTPException(400, str(err))
        except submodules.SubmoduleError as err:
            raise HTTPException(502, str(err))


def _save_submodule_file(scope_dir: Path, req: SubmoduleFileSave, acting_user: str) -> dict:
    """Edits one markdown note of a submodule folder — a commit (authored by
    the person editing) pushed to the repo on Forgejo, merged with concurrent
    edits like a normal note's save (409 with conflict markers on overlap)."""
    if len(req.content.encode("utf-8")) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(413, "This note is too large to save here.")

    def act(checkout, repo_name, sub):
        target = checkout / sub
        if submodules.file_kind(sub) != "md" or target.is_symlink() or not target.is_file():
            raise HTTPException(404, "Only existing notes (.md) can be edited here.")
        return submodules.save_note(checkout, repo_name, sub, req.content, req.base, acting_user)

    result = _submodule_write(scope_dir, req.path, act)
    return {"ok": True, **result}


class SubmoduleEntryRequest(BaseModel):
    path: str  # full path: submodule folder + path inside the repo
    kind: Literal["note", "folder"] = "note"
    content: str = ""
    to: str | None = None  # move/rename: the full new path


def _create_submodule_entry(scope_dir: Path, req: SubmoduleEntryRequest, acting_user: str) -> dict:
    def act(checkout, repo_name, sub):
        if req.kind == "folder":
            submodules.create_folder(checkout, repo_name, sub, acting_user)
        else:
            if submodules.file_kind(sub) != "md":
                raise HTTPException(400, "A note's name must end in .md.")
            submodules.create_note(checkout, repo_name, sub, req.content, acting_user)
        return {"path": sub}

    return _submodule_write(scope_dir, req.path, act)


def _delete_submodule_entry(scope_dir: Path, raw_path: str, acting_user: str) -> dict:
    _submodule_write(scope_dir, raw_path, lambda checkout, repo_name, sub: submodules.delete_entry(checkout, repo_name, sub, acting_user))
    return {"ok": True}


def _move_submodule_entry(scope_dir: Path, req: SubmoduleEntryRequest, acting_user: str) -> dict:
    if not req.to:
        raise HTTPException(400, "Missing destination.")
    sm_path, _co, dst_sub, _reg = _resolve_submodule_path(scope_dir, req.to)
    if not dst_sub:
        raise HTTPException(400, "Invalid destination.")
    _submodule_write(scope_dir, req.path, lambda checkout, repo_name, sub: submodules.move_entry(checkout, repo_name, sub, dst_sub, acting_user))
    return {"ok": True}


def _submodule_note_history(scope_dir: Path, raw_path: str) -> list[dict]:
    """A note of a submodule folder's History panel — the repo's own commits
    touching it, same shape as an item's (git_store.file_history)."""
    _sm, checkout, sub, _reg = _resolve_submodule_path(scope_dir, raw_path)
    if submodules.file_kind(sub) != "md" or not (checkout / sub).is_file():
        raise HTTPException(404, "File not found.")
    with git_store.LOCK:
        return git_store.file_history(checkout, sub)


class SubmoduleRestoreRequest(BaseModel):
    path: str  # submodule folder + path inside the repo
    sha: str


def _restore_submodule_note(scope_dir: Path, req: SubmoduleRestoreRequest, acting_user: str) -> dict:
    """Puts a repo note back to how it was at an earlier commit — an ordinary
    save (a new commit, pushed) like _restore_item, never a history rewrite."""
    if not re.fullmatch(r"[0-9a-f]{7,40}", req.sha):
        raise HTTPException(400, "Invalid version.")

    def act(checkout, repo_name, sub):
        target = checkout / sub
        if submodules.file_kind(sub) != "md" or target.is_symlink() or not target.is_file():
            raise HTTPException(404, "File not found.")
        try:
            old = git_store.blob_at_commit(checkout, req.sha, sub)
        except Exception:
            raise HTTPException(404, "That version could not be found.")
        return submodules.save_note(checkout, repo_name, sub, old, submodules.blob_version(target.read_bytes()), acting_user)

    return {"ok": True, **_submodule_write(scope_dir, req.path, act)}


async def _upload_submodule_file(scope_dir: Path, folder: str, file: UploadFile, acting_user: str) -> dict:
    name = re.sub(r"[^\w.\- ]", "-", Path(file.filename or "").name).strip(" .")
    if not name or not submodules.file_kind(name):
        raise HTTPException(400, "Only notes, PDFs and images can be added here.")
    data = await file.read(config.MAX_UPLOAD_BYTES + 1)
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(413, f"That file is larger than {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB.")
    _sm, checkout, sub, _reg = _resolve_submodule_path(scope_dir, folder)

    def act(checkout, repo_name, sub_dir):
        stem, ext = Path(name).stem, Path(name).suffix
        candidate, n = name, 1
        while (checkout / sub_dir / candidate).exists():
            candidate, n = f"{stem}-{n}{ext}", n + 1
        submodules.store_file(checkout, repo_name, f"{sub_dir}/{candidate}" if sub_dir else candidate, data, acting_user)
        return {"name": candidate}

    return _submodule_write(scope_dir, folder, act, need_sub=False)


async def _save_attachment(scope_dir: Path, raw_path: str, file: UploadFile, acting_user: str) -> dict:
    safe_path = _sanitize_relpath(raw_path)
    ext = Path(file.filename or "").suffix.lower()
    if ext not in config.ALLOWED_ATTACHMENT_EXTENSIONS:
        raise HTTPException(400, f"Unsupported file type: {ext or '(none)'}. Allowed: PDF and images only.")

    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        _refuse_inside_submodule(_notes_root(content_dir), safe_path)
        folder_dir = _notes_root(content_dir) / safe_path
        folder_meta = config.read_folder_config(folder_dir)
        decision = check_folder_write(folder_meta, _role_for_scope(scope_dir, acting_user), acting_user)
        if not decision.allowed:
            raise HTTPException(403, decision.reason)

        folder_dir.mkdir(parents=True, exist_ok=True)
        data = await file.read()
        if len(data) > config.MAX_UPLOAD_BYTES:
            raise HTTPException(413, f"File too large (max {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB).")

        filename = _unique_attachment_name(folder_dir, _sanitize_filename(file.filename or "upload"))
        (folder_dir / filename).write_bytes(data)

        index_entries = config.read_attachments_index(folder_dir)
        index_entries[filename] = {"owner": acting_user, "uploaded": datetime.date.today().isoformat()}
        config.write_attachments_index(folder_dir, index_entries)

        if git_store.commit_all(git_root, f"Upload {filename} to {safe_path or '(root)'}", acting_user):
            _publish_item_changed(scope_dir, None, acting_user)
    return {"folder": safe_path, "filename": filename}


def _attachment_disk_path(scope_dir: Path, raw_path: str, filename: str) -> Path:
    safe_path = _sanitize_relpath(raw_path)
    content_dir = config.resolve_content_dir(scope_dir)
    path = _notes_root(content_dir) / safe_path / filename
    entries = config.read_attachments_index(_notes_root(content_dir) / safe_path)
    if filename not in entries or not path.is_file():
        raise HTTPException(404, "Attachment not found.")
    return path


def _delete_attachment(scope_dir: Path, raw_path: str, filename: str, acting_user: str) -> dict:
    safe_path = _sanitize_relpath(raw_path)
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        folder_dir = _notes_root(content_dir) / safe_path
        entries = config.read_attachments_index(folder_dir)
        meta = entries.get(filename)
        if meta is None or not (folder_dir / filename).is_file():
            raise HTTPException(404, "Attachment not found.")
        if meta.get("owner") != acting_user:
            raise HTTPException(403, "Only whoever uploaded this file can delete it.")

        (folder_dir / filename).unlink()
        del entries[filename]
        config.write_attachments_index(folder_dir, entries)
        marks = highlights.read(folder_dir)
        if marks.pop(filename, None) is not None:
            highlights.write(folder_dir, marks)
        if git_store.commit_all(git_root, f"Delete {filename} from {safe_path or '(root)'}", acting_user):
            _publish_item_changed(scope_dir, None, acting_user)
    return {"folder": safe_path, "filename": filename}


_ATTACHMENT_FILE_LINK = re.compile(r"(/attachments/)([^/?\s)\"']+)(\?folder=)([^)\s\"'&#]*)")


def _rename_attachment(scope_dir: Path, raw_path: str, filename: str, req: RenameRequest, acting_user: str) -> dict:
    """Renames an attachment in place, keeping its extension. A note embeds
    it by URL (see _rewrite_attachment_links) and a PDF's reading note
    points at it by `pdf:`, so both follow the new name. Same write gate as
    uploading into the folder — nothing is lost, unlike _delete_attachment."""
    safe_path = _sanitize_relpath(raw_path)
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        root = _notes_root(content_dir)
        _refuse_inside_submodule(root, safe_path)
        folder_dir = root / safe_path
        entries = config.read_attachments_index(folder_dir)
        if filename not in entries or not (folder_dir / filename).is_file():
            raise HTTPException(404, "Attachment not found.")
        decision = check_folder_write(config.read_folder_config(folder_dir), _role_for_scope(scope_dir, acting_user), acting_user)
        if not decision.allowed:
            raise HTTPException(403, decision.reason)

        ext = Path(filename).suffix.lower()
        stem = req.filename.strip()
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
        new_name = _sanitize_filename(f"{stem.strip() or 'file'}{ext}")
        if new_name == filename:
            return {"folder": safe_path, "filename": filename}
        if new_name in entries or (folder_dir / new_name).exists():
            raise HTTPException(409, f"A file named {new_name} already exists here.")

        (folder_dir / filename).rename(folder_dir / new_name)
        entries = {(new_name if k == filename else k): v for k, v in entries.items()}
        config.write_attachments_index(folder_dir, entries)
        marks = highlights.read(folder_dir)
        if filename in marks:
            highlights.write(folder_dir, {(new_name if k == filename else k): v for k, v in marks.items()})

        def fix(match: re.Match) -> str:
            if unquote(match.group(2)) == filename and unquote(match.group(4)) == safe_path:
                return match.group(1) + quote(new_name, safe="") + match.group(3) + match.group(4)
            return match.group(0)

        for path in storage.all_files(content_dir):
            text = path.read_text(encoding="utf-8")
            updated = _ATTACHMENT_FILE_LINK.sub(fix, text)
            if updated != text:
                path.write_text(updated, encoding="utf-8")
        note = _reading_note(content_dir, safe_path, filename)
        if note:
            path = index.find_path_by_id(content_dir, note["id"])
            post = storage.load(path)
            post.metadata["pdf"] = new_name
            path.write_bytes(frontmatter.dumps(post).encode("utf-8"))
        index.rebuild_scope(content_dir)
        if git_store.commit_all(git_root, f"Rename {filename} to {new_name} in {safe_path or '(root)'}", acting_user):
            _publish_item_changed(scope_dir, note["id"] if note else None, acting_user)
    return {"folder": safe_path, "filename": new_name}


# --- reading a PDF: its reference and the reading note ---
#
# Each PDF attachment can have one reading note: an ordinary note in the
# same folder, whose header holds `pdf:` (the attachment's file name) and,
# once found or typed, `bibtex:` — the reference in Google Scholar's layout.
# The note's body is the fichamento. The reference is a fact about the PDF,
# not the note owner's opinion, so anyone who may write in the folder can
# set it — that's why it has its own routes instead of the owner-only
# header save.

class BibLookupRequest(BaseModel):
    query: str | None = None  # a DOI, an arXiv id or a title; empty = what the PDF says


class BibtexRequest(BaseModel):
    bibtex: str  # empty clears the reference


class BibAuthor(BaseModel):
    family: str
    given: str = ""


class ReferenceRequest(BaseModel):
    """The reference's fields, as typed in the reader — written as BibTeX exactly as given."""
    type: Literal["inproceedings", "article", "preprint"] = "article"
    title: str
    authors: list[BibAuthor] = []
    venue: str = ""
    volume: str = ""
    number: str = ""
    pages: str = ""
    year: str = ""
    publisher: str = ""
    doi: str = ""
    arxiv: str = ""


def _reading_note(content_dir: Path, safe_path: str, filename: str) -> dict | None:
    return next(
        (i for i in index.list_items(content_dir)
         if i.get("type") == "knowledge" and i.get("pdf") == filename and (i.get("folder") or "") == safe_path),
        None,
    )


def _pdf_path(scope_dir: Path, raw_path: str, filename: str) -> Path:
    path = _attachment_disk_path(scope_dir, raw_path, filename)
    if path.suffix.lower() != ".pdf":
        raise HTTPException(400, "Only a PDF has a reference and reading notes.")
    return path


def _note_version(scope_dir: Path, item_id: str) -> str | None:
    content_dir, git_root = config.resolve_scope(scope_dir)
    path = index.find_path_by_id(content_dir, item_id)
    return git_store.current_blob_sha(git_root, str(path.relative_to(git_root))) if path else None


def _reading_view(scope_dir: Path, raw_path: str, filename: str) -> dict:
    path = _pdf_path(scope_dir, raw_path, filename)
    safe_path = _sanitize_relpath(raw_path)
    note = _reading_note(config.resolve_content_dir(scope_dir), safe_path, filename)
    bibtex = ((note or {}).get("bibtex") or "").strip()
    record = bib.parse_bibtex(bibtex) if bibtex else None
    return {
        "folder": safe_path,
        "filename": filename,
        "note_id": note["id"] if note else None,
        "note_version": _note_version(scope_dir, note["id"]) if note else None,
        "bibtex": bibtex,
        "bib_source": (note or {}).get("bib_source"),
        "record": record,
        "citation": bib.citation(record, exact=True) if record else None,
        "hints": bib.extract_hints(path),
    }


def _write_reading_note(scope_dir: Path, raw_path: str, filename: str, acting_user: str, *,
                        title: str | None = None, bibtex: str | None = None, bib_source: str | None = None) -> None:
    """Creates the PDF's reading note if it doesn't exist yet, and sets its
    reference when `bibtex` is given ("" clears it). Same write gate as
    uploading into that folder."""
    safe_path = _sanitize_relpath(raw_path)
    _pdf_path(scope_dir, raw_path, filename)
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        root = _notes_root(content_dir)
        _refuse_inside_submodule(root, safe_path)
        folder_dir = root / safe_path
        decision = check_folder_write(config.read_folder_config(folder_dir), _role_for_scope(scope_dir, acting_user), acting_user)
        if not decision.allowed:
            raise HTTPException(403, decision.reason)

        note = _reading_note(content_dir, safe_path, filename)
        today = datetime.date.today().isoformat()
        if note:
            path = index.find_path_by_id(content_dir, note["id"])
            post = storage.load(path)
            message = f"Update the reference of {filename}"
        else:
            item_id = index.next_id(content_dir, "knowledge")
            template = config.TEMPLATES_DIR / "knowledge" / "reading.md"
            body = template.read_text(encoding="utf-8") if template.exists() else config.DEFAULT_ITEM_BODY
            body = _apply_title(body, title or Path(filename).stem)
            post = frontmatter.Post(body, id=item_id, type="knowledge", parent=None, owner=acting_user,
                                    assigned_to=[], tags=[], created=today, updated=today, pdf=filename)
            path = folder_dir / f"{item_id}.md"
            message = f"Start reading notes for {filename}"
        if bibtex is not None:
            if bibtex.strip():
                post.metadata["bibtex"] = bibtex.strip()
                post.metadata["bib_source"] = bib_source or "manual"
            else:
                post.metadata.pop("bibtex", None)
                post.metadata.pop("bib_source", None)
        post.metadata["updated"] = today
        path.write_bytes(frontmatter.dumps(post).encode("utf-8"))
        index.reindex_item(content_dir, path)
        if git_store.commit_all(git_root, message, acting_user):
            _publish_item_changed(scope_dir, post.metadata["id"], acting_user)


def _start_reading(scope_dir: Path, raw_path: str, filename: str, acting_user: str) -> dict:
    _write_reading_note(scope_dir, raw_path, filename, acting_user)
    return _reading_view(scope_dir, raw_path, filename)


def _lookup_reference(scope_dir: Path, raw_path: str, filename: str, req: BibLookupRequest, acting_user: str) -> dict:
    # the network lookup runs outside the git lock — it can take seconds
    hints = bib.extract_hints(_pdf_path(scope_dir, raw_path, filename))
    record = bib.lookup(hints, req.query)
    if record is None:
        raise HTTPException(404, "No match found. Try the DOI, the arXiv id or the exact title.")
    _write_reading_note(scope_dir, raw_path, filename, acting_user, title=bib.sentence_case(record["title"]),
                        bibtex=bib.format_bibtex(record), bib_source=record["source"])
    return _reading_view(scope_dir, raw_path, filename)


def _set_reference(scope_dir: Path, raw_path: str, filename: str, req: BibtexRequest, acting_user: str) -> dict:
    if req.bibtex.strip() and bib.parse_bibtex(req.bibtex) is None:
        raise HTTPException(400, "Couldn't read that BibTeX — it needs at least @type{key, title={…}}.")
    record = bib.parse_bibtex(req.bibtex) if req.bibtex.strip() else None
    _write_reading_note(scope_dir, raw_path, filename, acting_user, title=record["title"] if record else None, bibtex=req.bibtex)
    return _reading_view(scope_dir, raw_path, filename)


def _set_reference_fields(scope_dir: Path, raw_path: str, filename: str, req: ReferenceRequest, acting_user: str) -> dict:
    record = req.model_dump()
    if not record["title"].strip():
        raise HTTPException(400, "A reference needs a title.")
    record["authors"] = [a for a in record["authors"] if a["family"].strip()]
    year = record["year"].strip()
    record["year"] = int(year) if year.isdigit() else year
    _write_reading_note(scope_dir, raw_path, filename, acting_user, title=record["title"].strip(),
                        bibtex=bib.format_bibtex(record, exact=True))
    return _reading_view(scope_dir, raw_path, filename)


# --- a PDF's highlights: passages marked in the reader, each with an
# optional comment — see app/highlights.py for where they're kept. Anyone
# who may write in the folder can highlight; only whoever made a highlight
# can change or remove it, like an attachment and whoever uploaded it. ---

class HighlightRequest(BaseModel):
    page: int
    rects: list[list[float]]
    text: str = ""
    comment: str = ""
    color: str = "yellow"


class HighlightUpdate(BaseModel):
    comment: str | None = None
    color: str | None = None


def _highlights_view(scope_dir: Path, raw_path: str, filename: str, acting_user: str) -> list[dict]:
    _pdf_path(scope_dir, raw_path, filename)
    folder_dir = _notes_root(config.resolve_content_dir(scope_dir)) / _sanitize_relpath(raw_path)
    return [{**mark, "mine": mark.get("author") == acting_user}
            for mark in highlights.read(folder_dir).get(filename, [])]


def _check_highlight_color(color: str | None) -> None:
    if color is not None and color not in highlights.COLORS:
        raise HTTPException(400, f"Unknown color: {color}.")


def _change_highlights(scope_dir: Path, raw_path: str, filename: str, acting_user: str, change, message: str) -> list[dict]:
    """Runs change(marks) on the PDF's highlights under the folder's write
    gate, then saves and commits them."""
    safe_path = _sanitize_relpath(raw_path)
    _pdf_path(scope_dir, raw_path, filename)
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        root = _notes_root(content_dir)
        _refuse_inside_submodule(root, safe_path)
        folder_dir = root / safe_path
        decision = check_folder_write(config.read_folder_config(folder_dir), _role_for_scope(scope_dir, acting_user), acting_user)
        if not decision.allowed:
            raise HTTPException(403, decision.reason)
        entries = highlights.read(folder_dir)
        marks = entries.get(filename, [])
        change(marks)
        entries[filename] = marks
        highlights.write(folder_dir, entries)
        git_store.commit_all(git_root, message, acting_user)
    return _highlights_view(scope_dir, raw_path, filename, acting_user)


def _own_highlight(marks: list[dict], highlight_id: str, acting_user: str) -> dict:
    mark = next((m for m in marks if m.get("id") == highlight_id), None)
    if mark is None:
        raise HTTPException(404, "Highlight not found.")
    if mark.get("author") != acting_user:
        raise HTTPException(403, "Only whoever made this highlight can change it.")
    return mark


def _add_highlight(scope_dir: Path, raw_path: str, filename: str, req: HighlightRequest, acting_user: str) -> list[dict]:
    _check_highlight_color(req.color)
    if req.page < 1 or not 0 < len(req.rects) <= 500 or any(len(r) != 4 for r in req.rects):
        raise HTTPException(400, "A highlight needs a page and the rectangles it covers.")
    mark = {
        "id": secrets.token_hex(4),
        "page": req.page,
        "rects": [[round(v, 2) for v in r] for r in req.rects],
        "text": req.text.strip()[:2000],
        "comment": req.comment.strip(),
        "color": req.color,
        "author": acting_user,
        "created": datetime.date.today().isoformat(),
    }
    return _change_highlights(scope_dir, raw_path, filename, acting_user, lambda marks: marks.append(mark),
                              f"Highlight page {req.page} of {filename}")


def _update_highlight(scope_dir: Path, raw_path: str, filename: str, highlight_id: str, req: HighlightUpdate, acting_user: str) -> list[dict]:
    _check_highlight_color(req.color)

    def change(marks: list[dict]) -> None:
        mark = _own_highlight(marks, highlight_id, acting_user)
        if req.comment is not None:
            mark["comment"] = req.comment.strip()
        if req.color is not None:
            mark["color"] = req.color

    return _change_highlights(scope_dir, raw_path, filename, acting_user, change, f"Comment on a highlight in {filename}")


def _delete_highlight(scope_dir: Path, raw_path: str, filename: str, highlight_id: str, acting_user: str) -> list[dict]:
    def change(marks: list[dict]) -> None:
        marks.remove(_own_highlight(marks, highlight_id, acting_user))

    return _change_highlights(scope_dir, raw_path, filename, acting_user, change, f"Remove a highlight from {filename}")


def _annotated_pdf(scope_dir: Path, raw_path: str, filename: str) -> Response:
    path = _pdf_path(scope_dir, raw_path, filename)
    folder_dir = _notes_root(config.resolve_content_dir(scope_dir)) / _sanitize_relpath(raw_path)
    data = highlights.annotated_pdf(path, highlights.read(folder_dir).get(filename, []))
    name = f"{path.stem}-annotated.pdf"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename=\"{name}\"; filename*=UTF-8''{quote(name)}"})


def _list_tags(scope_dir: Path) -> list[str]:
    """Every tag currently in use — powers the "pick an existing tag"
    autocomplete instead of letting tags be typed as free text."""
    return index.list_tags(config.resolve_content_dir(scope_dir))


def _get_item(scope_dir: Path, item_id: str, acting_user: str, can_edit_scope: bool) -> dict:
    content_dir, git_root = config.resolve_scope(scope_dir)
    path = index.find_path_by_id(content_dir, item_id)
    if path is None:
        raise HTTPException(404, "Item not found")
    post = storage.load(path)
    relpath = str(path.relative_to(git_root))
    item_type = post.metadata.get("type", "knowledge")
    is_owner = post.metadata.get("owner") == acting_user
    return {
        "id": item_id,
        "metadata": dict(post.metadata),
        "body": post.content,
        "filename": path.stem,
        # the client echoes this back as base_version on save, so a
        # concurrent edit can be detected and merged — see _save_item
        "version": git_store.current_blob_sha(git_root, relpath),
        # what the *server* will actually let this user do to this specific
        # item — combines the scope-wide editor-or-above check every
        # mutating route already enforces with the item-level owner/
        # assigned_to rules in permissions.py, so the frontend can hide or
        # disable a button instead of re-deriving the same rule and having
        # it drift from what the API actually allows
        "permissions": {
            "can_edit_body": can_edit_scope and check_body_save(post.metadata, item_type, acting_user).allowed,
            "can_edit_header": can_edit_scope and check_header_save(post.metadata, acting_user).allowed,
            "can_rename": can_edit_scope and is_owner,
            "can_transfer_owner": can_edit_scope and is_owner,
            "can_move": can_edit_scope and is_owner and item_type == "knowledge",
            "can_delete": can_edit_scope and is_owner,
        },
    }


def _check_parent_is_task(scope_dir: Path, parent_id: str) -> None:
    """Main task: always a task, whether the item pointing at it is a task
    or a note — checked here (create and header-save both go through this)
    so the API can't be used to set something else as a "main task",
    not just the picker in the UI."""
    content_dir = config.resolve_content_dir(scope_dir)
    parent_path = index.find_path_by_id(content_dir, parent_id)
    if parent_path is None:
        raise HTTPException(400, f"Main task '{parent_id}' not found.")
    if storage.load(parent_path).metadata.get("type") != "task":
        raise HTTPException(400, "Main task must be a task, not a knowledge item.")


def _project_slug_of(scope_dir: Path) -> str | None:
    return scope_dir.name if _is_project_scope(scope_dir) else None


def _research_slug(scope_dir: Path) -> str | None:
    """The project's slug when it runs the research workflow, else None."""
    slug = _project_slug_of(scope_dir)
    return slug if slug and config.is_research_project(slug) else None


def _check_task_parent(scope_dir: Path, kind: str, parent_id: str | None) -> None:
    """The protocol's one hard rule: no orphan tasks — a `kind: task` in a
    research project must hang off an investigation."""
    if kind != "task":
        return
    if not parent_id:
        raise HTTPException(400, "A task must belong to an investigation — pick one.")
    item = index.get_item(config.resolve_content_dir(scope_dir), parent_id)
    if item is None or item.get("type") != "task" or config.item_kind(item) != "investigation":
        raise HTTPException(400, "A task's parent must be an investigation.")


def _apply_research_fields(scope_dir: Path, meta: dict, req) -> None:
    """Copies the research-workflow fields the request carries onto a task's
    metadata — None leaves a field as it is. Text fields are dropped from the
    file when emptied, the way priority is."""
    if req.kind is not None:
        meta["kind"] = req.kind
    for field in ("hypothesis", "proof_criterion"):
        value = getattr(req, field)
        if value is not None:
            if value.strip():
                meta[field] = value.strip()
            else:
                meta.pop(field, None)
    if req.artifact_type is not None:
        value = req.artifact_type.strip().lower()
        if value and value not in config.ARTIFACT_TYPES:
            raise HTTPException(400, f"Invalid artifact type: {value!r} (one of {', '.join(config.ARTIFACT_TYPES)}).")
        if value:
            meta["artifact_type"] = value
        else:
            meta.pop("artifact_type", None)
    if req.evidence is not None:
        evidence = list(dict.fromkeys(e for e in req.evidence if e))
        for item_id in evidence:
            item = index.get_item(config.resolve_content_dir(scope_dir), item_id)
            if item is None or item.get("type") != "task" or config.item_kind(item) != "investigation":
                raise HTTPException(400, f"Evidence must be an investigation: {item_id!r}.")
        meta["evidence"] = evidence


def _apply_title(body: str, title: str) -> str:
    """Makes `title` the item's H1 (storage.title_from_body reads the body's
    first non-empty line as the title) — replacing a template's own
    placeholder heading when it starts with one, or adding a new line above
    the body otherwise."""
    lines = body.split("\n")
    if lines and lines[0].strip().startswith("#"):
        lines[0] = f"# {title}"
        return "\n".join(lines)
    return f"# {title}\n\n{body}" if body.strip() else f"# {title}\n"


def _create_item(scope_dir: Path, req: CreateRequest, project_slug: str | None, owner: str) -> dict:
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        if req.parent:
            _check_parent_is_task(scope_dir, req.parent)
        research = req.type == "task" and project_slug is not None and config.is_research_project(project_slug)
        kind = (req.kind or "task") if research else None
        if research:
            _check_task_parent(scope_dir, kind, req.parent)

        item_id = index.next_id(content_dir, req.type)
        today = datetime.date.today().isoformat()

        if req.template:
            tpl_dir = config.template_dir_for(req.type, kind)
            tpl_path = config.TEMPLATES_DIR / tpl_dir / req.template
            if not tpl_path.exists():
                raise HTTPException(404, f"Template not found: {tpl_dir}/{req.template}")
            body = tpl_path.read_text(encoding="utf-8")
        else:
            body = config.DEFAULT_ITEM_BODY

        # Always an explicit H1, even with no title from the client (a raw
        # API call, not the "Title" field in the UI, which is required) —
        # falls back to the item id, the same title storage.title_from_body
        # would otherwise derive from a heading-less body on its own.
        body = _apply_title(body, req.title.strip() or item_id)

        assigned_to = req.assigned_to
        if req.type == "task" and not assigned_to and project_slug and scopes.members(scopes.project(project_slug)) == [owner]:
            # a solo project (personal tasks — see config.ensure_personal_project)
            # has nobody else to leave a task unassigned "for" — defaulting to
            # yourself is what makes it show up in Home's "my tasks"
            # (main.py's my_tasks filters on assigned_to, not just ownership),
            # with no effect on who's allowed to edit it (the owner always is).
            assigned_to = [owner]

        meta = {
            "id": item_id,
            "type": req.type,
            "parent": req.parent,
            "owner": owner,
            "tags": req.tags,
            # "Assigned to" on a task, "Users" on a note (who besides the owner
            # can edit the body) — same field either way, see check_body_save
            "assigned_to": assigned_to,
            "created": today,
            "updated": today,
        }
        if research:
            _apply_research_fields(scope_dir, meta, req.model_copy(update={"kind": kind}))
        if req.type == "task":
            statuses = config.get_statuses(project_slug, kind or "task") if project_slug else config.DEFAULT_STATUSES
            meta["status"] = req.status or statuses[0]
            meta["due_date"] = req.due_date
            priority = _check_priority(req.priority)
            if priority:
                meta["priority"] = priority

        post = frontmatter.Post(body, **meta)
        if req.type == "task":
            dest_dir = content_dir / "tasks"
        else:
            dest_dir = _notes_root(content_dir)
            if req.folder:
                safe_folder = _sanitize_relpath(req.folder)
                _refuse_inside_submodule(dest_dir, safe_folder)
                folder_meta = config.read_folder_config(dest_dir / safe_folder)
                decision = check_folder_write(folder_meta, _role_for_scope(scope_dir, owner), owner)
                if not decision.allowed:
                    raise HTTPException(403, decision.reason)
                dest_dir = dest_dir / safe_folder
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / f"{item_id}.md"
        dest_path.write_bytes(frontmatter.dumps(post).encode("utf-8"))

        index.reindex_item(content_dir, dest_path)
        if git_store.commit_all(git_root, f"Create {req.type} {item_id}", owner):
            _publish_item_changed(scope_dir, item_id, owner)

    return {"id": item_id, "path": str(dest_path.relative_to(content_dir))}


def _save_item(scope_dir: Path, item_id: str, req: SaveRequest, acting_user: str) -> dict:
    """Body-only save. The request carries no header at all — assigned_to
    (or anyone, for knowledge) can hit this freely; there's no header to
    smuggle in and nothing here to reject on that account.

    Concurrency: if req.base_version is stale (someone else saved this note
    since the client loaded it), the two bodies are merged with git's own
    three-way text merge rather than one silently clobbering the other. A
    clean merge is committed like any other save; a real conflict raises
    409 with the conflict markers instead of writing anything — see
    docs/design/schema.md#versioning."""
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        path = index.find_path_by_id(content_dir, item_id)
        if path is None:
            raise HTTPException(404, "Item not found")

        post = storage.load(path)
        item_type = post.metadata.get("type", "knowledge")
        decision = check_body_save(post.metadata, item_type, acting_user)
        if not decision.allowed:
            raise HTTPException(409, decision.reason)

        relpath = str(path.relative_to(git_root))
        current_version = git_store.current_blob_sha(git_root, relpath)

        new_body = req.body
        merged = False
        if req.base_version and current_version and req.base_version != current_version:
            try:
                base_body = frontmatter.loads(git_store.blob_content(git_root, req.base_version)).content
                ours_body = frontmatter.loads(git_store.blob_content(git_root, current_version)).content
            except Exception:
                base_body = None
            if base_body is None:
                raise HTTPException(409, {
                    "conflict": True,
                    "reason": "Someone else saved this note and the version you started from is gone — reload to see the latest.",
                    "current_body": post.content,
                    "version": current_version,
                })
            merged_body, had_conflicts = git_store.merge_body(base_body, ours_body, new_body)
            if had_conflicts:
                raise HTTPException(409, {
                    "conflict": True,
                    "reason": "Someone else edited this note at the same time. Resolve the conflict markers below and save again.",
                    "merged_body": merged_body,
                    "version": current_version,
                })
            new_body = merged_body
            merged = True

        post.content = new_body
        post.metadata["updated"] = datetime.date.today().isoformat()
        path.write_bytes(frontmatter.dumps(post).encode("utf-8"))
        index.reindex_item(content_dir, path)
        message = f"Merge concurrent edits to {item_id}" if merged else f"Edit {item_id}"
        commit_sha = git_store.commit_all(git_root, message, acting_user)
        # NOT commit_sha itself — that's a *commit* sha, but every version
        # token elsewhere (current_version above, _get_item's response) is a
        # *blob* sha (git_store.current_blob_sha). Returning the commit sha
        # here fed a bogus base_version into every save after the first,
        # which forced the merge path every time and handed a commit object
        # to blob_content() as if it were the file's blob — see the fixed
        # bug's writeup in docs/design/schema.md#versioning.
        new_version = git_store.current_blob_sha(git_root, relpath) if commit_sha else current_version
        if commit_sha:
            _publish_item_changed(scope_dir, item_id, acting_user)

    return {"ok": True, "merged": merged, "body": new_body if merged else None, "version": new_version}


def _save_header(scope_dir: Path, item_id: str, req: HeaderUpdateRequest, acting_user: str) -> dict:
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        path = index.find_path_by_id(content_dir, item_id)
        if path is None:
            raise HTTPException(404, "Item not found")

        post = storage.load(path)
        decision = check_header_save(post.metadata, acting_user)
        if not decision.allowed:
            raise HTTPException(403, decision.reason)

        if req.parent:
            _check_parent_is_task(scope_dir, req.parent)
        if post.metadata.get("type") == "task" and _research_slug(scope_dir):
            old_kind = config.item_kind(post.metadata)
            new_kind = req.kind or old_kind
            # checked only when kind or parent actually change, so a task
            # from before the workflow was turned on can still move along
            # its board until someone gives it an investigation
            if new_kind != old_kind or req.parent != post.metadata.get("parent"):
                _check_task_parent(scope_dir, new_kind, req.parent)
            if old_kind == "investigation" and new_kind != "investigation":
                tasks = [i for i in index.list_items(content_dir)
                         if i.get("parent") == item_id and i.get("type") == "task" and config.item_kind(i) == "task"]
                if tasks:
                    raise HTTPException(409, f"{len(tasks)} task(s) belong to this investigation — move them first.")
            _apply_research_fields(scope_dir, post.metadata, req)

        post.metadata["tags"] = req.tags
        post.metadata["parent"] = req.parent
        post.metadata["assigned_to"] = req.assigned_to
        if post.metadata.get("type") == "task":
            post.metadata["status"] = req.status
            post.metadata["due_date"] = req.due_date
            priority = _check_priority(req.priority)
            if priority:
                post.metadata["priority"] = priority
            else:
                post.metadata.pop("priority", None)

        post.metadata["updated"] = datetime.date.today().isoformat()
        path.write_bytes(frontmatter.dumps(post).encode("utf-8"))
        index.reindex_item(content_dir, path)
        if git_store.commit_all(git_root, f"Update {item_id} header", acting_user):
            _publish_item_changed(scope_dir, item_id, acting_user)
    return {"ok": True}


def _rename_item_file(scope_dir: Path, item_id: str, req: RenameRequest, acting_user: str) -> dict:
    """Renaming the file is safe independent of `id` — find_path_by_id looks
    items up by the `id:` frontmatter field, never by filename, so the file
    can be called anything without breaking any link that points at the id
    (parent:, [[refs]], the API routes themselves)."""
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        path = index.find_path_by_id(content_dir, item_id)
        if path is None:
            raise HTTPException(404, "Item not found")
        post = storage.load(path)
        if post.metadata.get("owner") != acting_user:
            raise HTTPException(403, "Only the owner can rename this file.")

        safe_name = re.sub(r"[^\w-]", "-", req.filename.strip()).strip("-")
        if not safe_name:
            raise HTTPException(400, "Invalid filename.")
        new_path = path.parent / f"{safe_name}.md"
        if new_path != path and new_path.exists():
            raise HTTPException(409, f"A file named {new_path.name} already exists.")

        path.rename(new_path)
        index.reindex_item(content_dir, new_path)
        if git_store.commit_all(git_root, f"Rename {item_id} to {safe_name}", acting_user):
            _publish_item_changed(scope_dir, item_id, acting_user)
    return {"filename": new_path.stem}


def _transfer_owner(scope_dir: Path, item_id: str, req: TransferOwnerRequest, acting_user: str) -> dict:
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        path = index.find_path_by_id(content_dir, item_id)
        if path is None:
            raise HTTPException(404, "Item not found")
        post = storage.load(path)
        if post.metadata.get("owner") != acting_user:
            raise HTTPException(403, "Only the current owner can transfer ownership.")
        post.metadata["owner"] = req.new_owner
        post.metadata["updated"] = datetime.date.today().isoformat()
        path.write_bytes(frontmatter.dumps(post).encode("utf-8"))
        index.reindex_item(content_dir, path)
        if git_store.commit_all(git_root, f"Transfer {item_id} to {req.new_owner}", acting_user):
            _publish_item_changed(scope_dir, item_id, acting_user)
    return {"ok": True}


def _delete_item(scope_dir: Path, item_id: str, acting_user: str) -> dict:
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        path = index.find_path_by_id(content_dir, item_id)
        if path is None:
            raise HTTPException(404, "Item not found")
        post = storage.load(path)
        if post.metadata.get("owner") != acting_user:
            raise HTTPException(403, "Only the owner can delete this item.")
        # a dangling `parent:` would otherwise point at nothing — same
        # "main task must exist" invariant _check_parent_is_task enforces
        # on the way in, just checked on the way out instead
        children = [item["id"] for item in index.list_items(content_dir) if item.get("parent") == item_id]
        if children:
            raise HTTPException(409, f"Can't delete: {len(children)} item(s) still have this as their main task.")
        path.unlink()
        index.remove_item(content_dir, item_id)
        if git_store.commit_all(git_root, f"Delete {item_id}", acting_user):
            _publish_item_changed(scope_dir, item_id, acting_user)
    return {"ok": True}


def _item_history(scope_dir: Path, item_id: str) -> list[dict]:
    content_dir, git_root = config.resolve_scope(scope_dir)
    path = index.find_path_by_id(content_dir, item_id)
    if path is None:
        raise HTTPException(404, "Item not found")
    relpath = str(path.relative_to(git_root))
    return git_store.file_history(git_root, relpath)


def _restore_item(scope_dir: Path, item_id: str, sha: str, acting_user: str) -> dict:
    """Restore an item's body to what it was at an earlier commit — done as
    an ordinary save (old body, current version as base_version) rather
    than rewriting history, so it goes through the exact same permission
    check and concurrent-edit safety net as any other save."""
    content_dir, git_root = config.resolve_scope(scope_dir)
    path = index.find_path_by_id(content_dir, item_id)
    if path is None:
        raise HTTPException(404, "Item not found")
    relpath = str(path.relative_to(git_root))
    try:
        old_body = frontmatter.loads(git_store.blob_at_commit(git_root, sha, relpath)).content
    except Exception:
        raise HTTPException(404, "That version could not be found.")
    current_version = git_store.current_blob_sha(git_root, relpath)
    return _save_item(scope_dir, item_id, SaveRequest(body=old_body, base_version=current_version), acting_user)


# --- auth: two modes, picked with PRAXIS_AUTH_MODE ---
#
# "dev" (the default — everything this app had before, unchanged): a
# dropdown of every known username, no password, session set on trust
# alone. Meant for local development/testing only — see
# docs/design/schema.md#permissions for what it doesn't guarantee.
#
# "oidc": real OAuth2/OIDC against whatever issuer PRAXIS_OIDC_DISCOVERY_URL
# points at (any standard OIDC provider — in agorae's deployment, that's
# metroon, see its README's "Real login (OIDC)" section) — logging in
# actually proves who you are to that provider, and get_current_user's
# session is set to a username that identity is linked to
# (config.find_username_by_email), auto-provisioning a bare one on first
# login if none exists yet (config.provision_user_from_email) — anyone
# metroon already lets through is trusted here too, same as archeion/stoa.
# Membership (config.py's members: lists) still decides what that account
# can actually *see* — a fresh one starts in zero projects/note bases.

AUTH_MODE = settings.AUTH_MODE

oauth = None
if AUTH_MODE == "oidc":
    from authlib.integrations.starlette_client import OAuth

    oauth = OAuth()
    oauth.register(
        name="oidc",
        server_metadata_url=settings.required("PRAXIS_OIDC_DISCOVERY_URL"),
        client_id=settings.required("PRAXIS_OIDC_CLIENT_ID"),
        client_secret=settings.required("PRAXIS_OIDC_CLIENT_SECRET"),
        client_kwargs={"scope": "openid email profile", "code_challenge_method": "S256"},
    )


@app.get("/api/users")
def list_users(request: Request):
    # email deliberately excluded — this endpoint is unauthenticated (powers
    # the login picker before anyone's signed in), and email is only ever
    # meant to be readable by the account it belongs to and admins managing
    # membership, not broadcast to anyone who can reach the site. Signed in,
    # a missing name or photo is filled in from metroon (see _people).
    if request.session.get("user"):
        return [{"username": p["username"], "full_name": p["name"], "photo": p["photo"]}
                for p in _people() if p["username"]]
    result = []
    for u in config.list_known_users():
        profile = {k: v for k, v in config.get_user_profile(u).items() if k != "email"}
        result.append({"username": u, **profile})
    return result


DIRECTORY_TTL = 60  # seconds
_directory_cache: dict = {"at": 0.0, "people": []}


def _metroon_directory() -> list[dict]:
    """Everyone allowed through metroon, as [{email, name, picture}] — the
    names and photos people set there, which praxis only otherwise learns
    when someone saves their metroon profile (profile-sync). Cached for a
    minute; when metroon can't be reached, the last good answer is kept
    (empty if there never was one). Empty, not an error, if metroon isn't
    configured (dev mode, or PRAXIS_METROON_URL/PRAXIS_INTERNAL_SYNC_SECRET
    unset)."""
    metroon_url = settings.METROON_URL
    secret = settings.INTERNAL_SYNC_SECRET
    if not metroon_url or not secret:
        return []
    now = time.monotonic()
    if _directory_cache["people"] and now - _directory_cache["at"] < DIRECTORY_TTL:
        return _directory_cache["people"]
    try:
        res = httpx.get(f"{metroon_url}/internal/directory", headers={"X-Internal-Secret": secret}, timeout=5)
        res.raise_for_status()
        people = res.json()
        if not isinstance(people, list):
            raise ValueError("expected a list")
        _directory_cache.update(at=now, people=people)
    except (httpx.HTTPError, ValueError) as exc:
        logging.getLogger("praxis").warning("GET %s/internal/directory failed: %r", metroon_url, exc)
    return _directory_cache["people"]


def _people() -> list[dict]:
    """Everyone praxis can show or add, merged by email: each known account
    ({username, name, photo, email}), with a missing name or photo taken
    from metroon, then everyone metroon allows who has no account here yet
    (username None — they get one when added as a member or on first login)."""
    people = []
    by_email = {}
    for username in config.list_known_users():
        profile = config.get_user_profile(username)
        email = (profile.get("email") or "").strip().lower() or None
        person = {"username": username, "name": profile.get("full_name") or None,
                  "photo": profile.get("photo") or None, "email": email}
        people.append(person)
        if email:
            by_email.setdefault(email, person)
    for entry in _metroon_directory():
        email = (entry.get("email") or "").strip().lower()
        if not email:
            continue
        person = by_email.get(email)
        if person:
            person["name"] = person["name"] or entry.get("name") or None
            person["photo"] = person["photo"] or entry.get("picture") or None
        else:
            by_email[email] = {"username": None, "name": entry.get("name") or None,
                               "photo": entry.get("picture") or None, "email": email}
            people.append(by_email[email])
    return people


@app.get("/api/people")
def people(user: str = Depends(get_current_user)):
    """The add-member picker's list (see _people) — emails included, the
    same ones GET /api/directory already shows any signed-in user."""
    return _people()


@app.get("/api/directory")
def directory(user: str = Depends(get_current_user)):
    """Everyone allowed through metroon (name + email + photo) — kept for
    older clients; the add-member picker now uses GET /api/people."""
    return _metroon_directory()


@app.get("/api/auth/config")
def auth_config():
    # In oidc mode, name/photo are only editable in metroon (see
    # docs/METROON.md and update_my_profile below) — this tells the
    # frontend where to send someone instead of showing its own fields.
    # PRAXIS_METROON_PUBLIC_URL is the browser-reachable one (unlike
    # PRAXIS_METROON_URL, used server-to-server by /api/directory above).
    metroon_url = settings.METROON_PUBLIC_URL
    return {
        "mode": AUTH_MODE,
        "metroon_profile_url": f"{metroon_url}/profile" if AUTH_MODE == "oidc" and metroon_url else None,
    }


@app.get("/api/session")
def get_session(request: Request):
    return {"user": request.session.get("user")}


@app.post("/api/login")
def login(req: LoginRequest, request: Request):
    if AUTH_MODE != "dev":
        raise HTTPException(404)
    request.session["user"] = req.username
    return {"user": req.username}


@app.post("/api/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


@app.get("/auth/oidc/login")
async def oidc_login(request: Request):
    if AUTH_MODE != "oidc":
        raise HTTPException(404)
    redirect_uri = str(request.url_for("oidc_callback"))
    return await oauth.oidc.authorize_redirect(request, redirect_uri)


def _fill_profile(username: str, name: str | None, photo: str | None) -> None:
    """Sets a profile's name/photo only where it has none yet — a name or
    photo someone set on purpose is never overwritten from here."""
    profile = config.get_user_profile(username)
    full_name = profile.get("full_name") or (name or "").strip() or None
    picture = profile.get("photo") or photo or None
    if full_name != profile.get("full_name") or picture != profile.get("photo"):
        config.set_user_profile(username, full_name, picture)


@app.get("/auth/oidc/callback")
async def oidc_callback(request: Request):
    if AUTH_MODE != "oidc":
        raise HTTPException(404)
    token = await oauth.oidc.authorize_access_token(request)
    # Not token.get("userinfo") — authlib only populates that from the ID
    # token's own claims, and (per plain OIDC spec conformance, which
    # metroon's oidc-provider library follows) an authorization_code flow's
    # ID token omits scope-derived claims like email/email_verified; they're
    # only guaranteed via the userinfo *endpoint*. Fetching it explicitly
    # works regardless of what the provider puts in the ID token.
    userinfo = await oauth.oidc.userinfo(token=token)
    email = userinfo.get("email")
    if not email or not userinfo.get("email_verified"):
        return RedirectResponse(f"/?auth_error={quote('That account has no verified email.')}")
    username = config.find_username_by_email(email)
    with git_store.LOCK:
        if not username:
            # Anyone who gets this far is already allowed through metroon, which
            # gates every other agorae service the same way — so being allowed
            # in is enough on its own, same as archeion/stoa auto-provisioning
            # on first login. This account starts in zero projects/note bases;
            # a project/kb admin adding them as a member is what gives it
            # somewhere to actually work, not what gates login itself.
            username = config.provision_user_from_email(email)
            message = f"Provision {username}"
        else:
            message = f"Update {username} profile (from sign-in)"
        # metroon's name and photo fill whatever this profile is still missing
        # (profile-sync only reaches accounts that already existed when the
        # person last saved their metroon profile)
        _fill_profile(username, userinfo.get("name"), userinfo.get("picture"))
        git_store.commit_all(config.WORKSPACE_DIR, message, username)
    request.session["user"] = username
    return RedirectResponse("/")


@app.put("/api/users/me/profile")
def update_my_profile(req: UserProfileRequest, user: str = Depends(get_current_user)):
    # In oidc mode, metroon is the only place name/photo can be edited —
    # its own profile-sync push (below) is what updates them here. Same
    # dev-only shape as /api/login above.
    if AUTH_MODE == "oidc":
        raise HTTPException(404)
    with git_store.LOCK:
        profile = config.set_user_profile(user, req.full_name, req.photo)
        git_store.commit_all(config.WORKSPACE_DIR, f"Update {user} profile", user)
    return {"username": user, **profile}


class ProfileSyncRequest(BaseModel):
    email: str
    full_name: str | None = None
    photo: str | None = None  # a data: URI, same shape as UserProfileRequest.photo


# metroon's single profile-editing terminal (see docs/METROON.md) pushes name/
# photo edits here so they land in praxis.md too, the same way it already
# pushes them into Matrix and Forgejo. Keyed by email (not username) because
# that's all metroon knows about a person; find_username_by_email maps it to
# an existing account the same way OIDC login itself does — this never
# creates one, only updates an account that's already a project/kb member.
@app.post("/api/internal/profile-sync")
def sync_profile_from_metroon(req: ProfileSyncRequest, request: Request):
    secret = settings.INTERNAL_SYNC_SECRET
    if not secret or request.headers.get("x-internal-secret") != secret:
        raise HTTPException(401)
    username = config.find_username_by_email(req.email)
    if not username:
        return {"synced": False}
    with git_store.LOCK:
        config.set_user_profile(username, req.full_name, req.photo)
        git_store.commit_all(config.WORKSPACE_DIR, f"Update {username} profile (via metroon)", username)
    return {"synced": True, "username": username}


# --- global routes ---


@app.get("/api/templates")
def list_templates():
    return {item_type: config.list_template_names(item_type) for item_type in config.VALID_TEMPLATE_TYPES}


@app.get("/api/templates/{item_type}/{name}")
def get_template(item_type: str, name: str, user: str = Depends(get_current_user)):
    if item_type not in config.VALID_TEMPLATE_TYPES:
        raise HTTPException(404, f"No such template type: {item_type!r}")
    try:
        body = config.get_template(item_type, name)
    except FileNotFoundError:
        raise HTTPException(404, "Template not found")
    return {"type": item_type, "name": name, "body": body}


class TemplateRequest(BaseModel):
    body: str


# Global, not scoped to a project/kb — same trust level the rest of this
# app already gives any logged-in member (e.g. GET /api/directory, the
# unauthenticated GET /api/templates above): templates are a shared,
# collaborative resource, not anyone's private content, and there's no
# site-admin concept anywhere else in this app to gate it behind instead.
@app.put("/api/templates/{item_type}/{name}")
def save_template(item_type: str, name: str, req: TemplateRequest, user: str = Depends(get_current_user)):
    if item_type not in config.VALID_TEMPLATE_TYPES:
        raise HTTPException(404, f"No such template type: {item_type!r}")
    with git_store.LOCK:
        saved_name = config.set_template(item_type, name, req.body)
        git_store.commit_all(config.WORKSPACE_DIR, f"Save template {item_type}/{saved_name}", user)
    return {"type": item_type, "name": saved_name}


@app.get("/api/me/tasks")
def my_tasks(user: str = Depends(get_current_user)):
    """Tasks assigned to the current user, grouped by project — the Home
    view. A locked project is silently skipped rather than turning the
    whole dashboard into a password prompt for a project nobody asked to
    open — its tasks reappear here on their own once someone unlocks it.
    A personal project (GET /api/me/personal-project) that's never had a
    task created in it yet just doesn't show up here — nothing to lose,
    it's created lazily on first use, not eagerly on every Home load."""
    result = []
    for slug in config.list_projects():
        if scopes.is_archived(scopes.project(slug)):
            continue
        members = scopes.members(scopes.project(slug))
        if members and user not in members:
            continue
        try:
            items = _list_items(config.project_dir(slug))
        except vault.ProjectLocked:
            continue
        assigned = [
            item for item in items
            if item.get("type") == "task" and user in (item.get("assigned_to") or [])
            and not _task_archived(slug, item)
        ]
        if assigned:
            result.append({"project": slug, "name": scopes.name(scopes.project(slug)), "tasks": assigned})
    return result


@app.get("/api/me/to-close")
def my_investigations_to_close(user: str = Depends(get_current_user)):
    """Investigations this person owns, in research projects, whose tasks
    are all done (each in its board's last status) while the investigation
    itself isn't — time to write the outcome report. Grouped like
    /api/me/tasks."""
    result = []
    for slug in config.list_projects():
        if scopes.is_archived(scopes.project(slug)) or not config.is_research_project(slug):
            continue
        members = scopes.members(scopes.project(slug))
        if members and user not in members:
            continue
        try:
            items = _list_items(config.project_dir(slug))
        except vault.ProjectLocked:
            continue
        task_done = config.get_statuses(slug, "task")[-1]
        investigation_done = config.get_statuses(slug, "investigation")[-1]
        ready = []
        for inv in items:
            if inv.get("type") != "task" or config.item_kind(inv) != "investigation":
                continue
            if inv.get("owner") != user or inv.get("status") == investigation_done:
                continue
            tasks = [i for i in items if i.get("parent") == inv["id"] and i.get("type") == "task" and config.item_kind(i) == "task"]
            if tasks and all(t.get("status") == task_done for t in tasks):
                ready.append({**inv, "tasks_done": len(tasks)})
        if ready:
            result.append({"project": slug, "name": scopes.name(scopes.project(slug)), "tasks": ready})
    return result


@app.get("/api/me/personal-project")
def my_personal_project(user: str = Depends(get_current_user)):
    """The slug of the current user's own personal project (created on
    first use if it doesn't exist yet) — lets the frontend post new
    personal tasks straight from Home without that project ever showing up
    in the regular project list (see list_projects/is_personal_project)."""
    with git_store.LOCK:
        slug = config.ensure_personal_project(user)
        git_store.commit_all(config.WORKSPACE_DIR, f"Ensure personal project for {user}", user)
    return {"slug": slug, "name": scopes.name(scopes.project(slug))}



# --- Now (private focus list) and status-change requests -------------------
# Both live in state_db (a real database, not a cache — see its docstring):
# they're interface state about tasks, never task state. The task header,
# status included, is still only ever written by its owner.


class NowAddRequest(BaseModel):
    project: str
    task_id: str


class NowOrderEntry(BaseModel):
    project: str
    task_id: str


class NowOrderRequest(BaseModel):
    items: list[NowOrderEntry]


class StatusChangeRequest(BaseModel):
    to_status: str
    note: str = ""


class RequestDecision(BaseModel):
    note: str = ""


def _project_visible(slug: str, user: str) -> bool:
    """A project this person may see and that state_db is allowed to name —
    encrypted ones never are (see state_db.drop_project)."""
    if slug not in config.list_projects() or vault.has_vault(slug):
        return False
    members = scopes.members(scopes.project(slug))
    return not members or user in members


def _task_or_none(slug: str, task_id: str) -> dict | None:
    item = index.get_item(config.project_dir(slug), task_id)
    return item if item and item.get("type") == "task" else None


def _status_color_or_none(slug: str, status: str | None) -> str | None:
    return config.status_color(slug, status) if status in config.all_statuses(slug) else None


def _task_statuses(slug: str, task: dict) -> list[str]:
    return config.get_statuses(slug, config.kind_in_project(slug, task))


def _task_archived(slug: str, task: dict) -> bool:
    return task.get("status") in config.get_archived_statuses(slug, config.kind_in_project(slug, task))


def _now_view(row: dict, user: str) -> dict | None:
    slug = row["project"]
    if slug not in config.list_projects():
        state_db.now_remove(user, slug, row["task_id"])
        return None
    if not _project_visible(slug, user):
        return None  # hidden, not deleted: it comes back if access does
    task = _task_or_none(slug, row["task_id"])
    if task is None:
        state_db.now_remove(user, slug, row["task_id"])
        return None
    return {
        "project": slug,
        "project_name": scopes.name(scopes.project(slug)),
        "task": task,
        "status_color": _status_color_or_none(slug, task.get("status")),
        "archived": _task_archived(slug, task),
        "started_at": row["started_at"],
    }


@app.get("/api/me/now")
def now_get(user: str = Depends(get_current_user)):
    items = [v for v in (_now_view(r, user) for r in state_db.now_list(user)) if v]
    return {"items": items, "soft_limit": state_db.NOW_SOFT_LIMIT, "hard_limit": state_db.NOW_HARD_LIMIT}


@app.post("/api/me/now")
def now_add(req: NowAddRequest, user: str = Depends(get_current_user)):
    if vault.has_vault(req.project):
        raise HTTPException(400, "Encrypted projects can't be used in Now.")
    if not _project_visible(req.project, user):
        raise HTTPException(404, "Project not found")
    if _task_or_none(req.project, req.task_id) is None:
        raise HTTPException(404, "Task not found")
    try:
        state_db.now_add(user, req.project, req.task_id)
    except ValueError as err:
        raise HTTPException(409, str(err))
    return now_get(user)


@app.put("/api/me/now/order")
def now_order(req: NowOrderRequest, user: str = Depends(get_current_user)):
    state_db.now_reorder(user, [(e.project, e.task_id) for e in req.items])
    return now_get(user)


@app.delete("/api/me/now/{project}/{task_id}")
def now_remove(project: str, task_id: str, user: str = Depends(get_current_user)):
    state_db.now_remove(user, project, task_id)
    return now_get(user)


def _request_view(row: dict, user: str) -> tuple[dict | None, bool]:
    """(view, stale). `stale` means the row no longer makes sense and should
    be deleted — the task is gone, the status it asks for is gone or already
    reached, or the requester stopped being assigned. A view of None without
    `stale` is just hidden from this person."""
    slug = row["project"]
    if slug not in config.list_projects():
        return None, True
    if vault.has_vault(slug):
        return None, False
    task = _task_or_none(slug, row["task_id"])
    if task is None or row["to_status"] not in _task_statuses(slug, task):
        return None, True
    if row["state"] == "pending":
        if task.get("status") == row["to_status"]:
            return None, True
        if row["requester"] not in (task.get("assigned_to") or []) or row["requester"] == task.get("owner"):
            return None, True
    if not _project_visible(slug, user):
        return None, False
    return {
        "id": row["id"],
        "project": slug,
        "project_name": scopes.name(scopes.project(slug)),
        "task": task,
        "requester": row["requester"],
        "owner": task.get("owner"),
        "from_status": row["from_status"],
        "to_status": row["to_status"],
        "to_status_color": _status_color_or_none(slug, row["to_status"]),
        "status_color": _status_color_or_none(slug, task.get("status")),
        "note": row["note"],
        "state": row["state"],
        "decision_note": row["decision_note"],
        "created_at": row["created_at"],
    }, False


def _requests_for(user: str) -> dict:
    """Received = pending requests on tasks this person currently owns (the
    owner is read off the task each time, so a transferred task takes its
    requests with it). Sent = this person's own requests, pending or
    rejected. Nobody else ever sees a request — not even a project admin."""
    received, sent = [], []
    seen = set()
    for row in state_db.requests_pending() + state_db.requests_by_requester(user):
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        view, stale = _request_view(row, user)
        if stale:
            state_db.request_delete(row["id"])
            continue
        if view is None:
            continue
        if row["requester"] == user:
            sent.append(view)
        elif row["state"] == "pending" and view["owner"] == user:
            received.append(view)
    attention = len(received) + sum(1 for v in sent if v["state"] == "rejected")
    return {"received": received, "sent": sent, "attention": attention}


@app.get("/api/me/requests")
def requests_get(user: str = Depends(get_current_user)):
    return _requests_for(user)


@app.post("/api/projects/{slug}/items/{item_id}/status-requests")
def request_status_change(slug: str, item_id: str, req: StatusChangeRequest, user: str = Depends(require_project_access)):
    if vault.has_vault(slug):
        raise HTTPException(400, "Status requests aren't available in encrypted projects.")
    task = _task_or_none(slug, item_id)
    if task is None:
        raise HTTPException(404, "Task not found")
    if user == task.get("owner"):
        raise HTTPException(400, "You own this task — change its status directly.")
    if user not in (task.get("assigned_to") or []):
        raise HTTPException(403, "Only people assigned to this task can ask for a status change.")
    if req.to_status not in _task_statuses(slug, task):
        raise HTTPException(400, f"Unknown status: {req.to_status!r}")
    if req.to_status == task.get("status"):
        raise HTTPException(400, "The task is already in that status.")
    state_db.request_create(slug, item_id, user, task.get("status") or "", req.to_status, req.note)
    return _requests_for(user)


def _own_request_or_404(request_id: int, user: str, *, as_owner: bool) -> tuple[dict, dict]:
    row = state_db.request_get(request_id)
    if row is None:
        raise HTTPException(404, "Request not found")
    if as_owner:
        task = _task_or_none(row["project"], row["task_id"])
        if task is None or task.get("owner") != user or not _project_visible(row["project"], user):
            raise HTTPException(404, "Request not found")  # not yours to see — same answer as a missing one
        return row, task
    if row["requester"] != user:
        raise HTTPException(404, "Request not found")
    return row, {}


@app.post("/api/me/requests/{request_id}/accept")
def request_accept(request_id: int, user: str = Depends(get_current_user)):
    row, task = _own_request_or_404(request_id, user, as_owner=True)
    if row["state"] != "pending":
        raise HTTPException(409, "This request was already answered.")
    if row["to_status"] not in _task_statuses(row["project"], task):
        state_db.request_delete(request_id)
        raise HTTPException(409, "That status no longer exists.")
    slug = row["project"]
    _save_header(
        config.project_dir(slug),
        row["task_id"],
        HeaderUpdateRequest(
            tags=task.get("tags") or [],
            parent=task.get("parent"),
            status=row["to_status"],
            due_date=str(task["due_date"]) if task.get("due_date") else None,
            priority=task.get("priority"),
            assigned_to=task.get("assigned_to") or [],
        ),
        acting_user=user,
    )
    _mirror_project_to_archeion(slug, user, f"Update {row['task_id']} header")
    state_db.request_delete(request_id)
    return _requests_for(user)


@app.post("/api/me/requests/{request_id}/reject")
def request_reject(request_id: int, req: RequestDecision, user: str = Depends(get_current_user)):
    row, _task = _own_request_or_404(request_id, user, as_owner=True)
    if row["state"] != "pending":
        raise HTTPException(409, "This request was already answered.")
    state_db.request_reject(request_id, req.note)
    return _requests_for(user)


@app.delete("/api/me/requests/{request_id}")
def request_cancel(request_id: int, user: str = Depends(get_current_user)):
    """Cancel your own pending request, or dismiss one that was rejected."""
    _own_request_or_404(request_id, user, as_owner=False)
    state_db.request_delete(request_id)
    return _requests_for(user)


@app.post("/api/projects")
def create_project(req: NewScopeRequest, user: str = Depends(get_current_user)):
    if not req.name.strip():
        raise HTTPException(400, "Name can't be empty.")
    with git_store.LOCK:
        slug = config.create_project(req.name.strip(), owner=user, icon=req.icon)
        git_store.commit_all(config.WORKSPACE_DIR, f"Create project {slug}", user)
    _mirror_project_to_archeion(slug, user, f"Create project {slug}")
    _sync_project_collaborators_to_archeion(slug)
    return {"slug": slug, "name": scopes.name(scopes.project(slug)), "icon": scopes.icon(scopes.project(slug))}


@app.get("/api/projects")
def list_projects(user: str = Depends(get_current_user)):
    result = []
    for slug in config.list_projects():
        if config.is_personal_project(slug):
            continue
        members = scopes.members(scopes.project(slug))
        if members and user not in members:
            continue
        result.append({
            "slug": slug,
            "name": scopes.name(scopes.project(slug)),
            "icon": scopes.icon(scopes.project(slug)),
            "members": members,
            "archived": scopes.is_archived(scopes.project(slug)),
            "research": config.is_research_project(slug),
        })
    return result


@app.post("/api/knowledge-bases")
def create_kb(req: NewScopeRequest, user: str = Depends(get_current_user)):
    if not req.name.strip():
        raise HTTPException(400, "Name can't be empty.")
    with git_store.LOCK:
        slug = config.create_kb(req.name.strip(), owner=user, icon=req.icon)
        git_store.commit_all(config.WORKSPACE_DIR, f"Create note base {slug}", user)
    _mirror_kb_to_archeion(slug, user, f"Create note base {slug}")
    _sync_kb_collaborators_to_archeion(slug)
    return {"slug": slug, "name": scopes.name(scopes.kb(slug)), "icon": scopes.icon(scopes.kb(slug))}


@app.get("/api/knowledge-bases")
def list_knowledge_bases(user: str = Depends(get_current_user)):
    result = []
    for slug in config.list_knowledge_bases():
        members = scopes.members(scopes.kb(slug))
        if members and user not in members:
            continue
        result.append({
            "slug": slug,
            "name": scopes.name(scopes.kb(slug)),
            "icon": scopes.icon(scopes.kb(slug)),
            "members": members,
            "archived": scopes.is_archived(scopes.kb(slug)),
        })
    return result


# --- project-scoped routes ---


@app.get("/api/projects/{slug}/config")
def project_config(slug: str, user: str = Depends(require_project_access)):
    research = config.is_research_project(slug)
    return {
        "name": scopes.name(scopes.project(slug)),
        "icon": scopes.icon(scopes.project(slug)),
        # the plain task list, as before; a research project also gets one
        # list per kind under `kinds`
        "statuses": config.get_statuses(slug),
        # fully resolved (explicit override or the default palette's
        # cycled fallback) so the frontend never has to reimplement that
        # logic — see config.status_color
        "status_colors": {s: config.status_color(slug, s) for s in config.all_statuses(slug)},
        "archived_statuses": config.get_archived_statuses(slug),
        "research": research,
        "kinds": {
            kind: {"statuses": config.get_statuses(slug, kind), "archived_statuses": config.get_archived_statuses(slug, kind)}
            for kind in config.TASK_KINDS
        } if research else None,
        "personal": config.is_personal_project(slug),
        "members": scopes.member_roles(scopes.project(slug)),
        "role": scopes.role(scopes.project(slug), user),
        "archived": scopes.is_archived(scopes.project(slug)),
    }


class StatusColorRequest(BaseModel):
    color: str  # "#rrggbb"


@app.put("/api/projects/{slug}/statuses/{status}/color")
def project_set_status_color(slug: str, status: str, req: StatusColorRequest, user: str = Depends(require_project_admin)):
    with git_store.LOCK:
        try:
            colors = config.set_status_color(slug, status, req.color)
        except ValueError as e:
            raise HTTPException(400, str(e))
        git_store.commit_all(config.WORKSPACE_DIR, f"Set {slug}'s {status} color", user)
    return {"status_colors": {s: config.status_color(slug, s) for s in config.all_statuses(slug)}}


def _apply_statuses(slug: str, entries: list[StatusEntry], acting_user: str, remap_removed: dict[str, str] | None = None, kind: str = "task") -> None:
    """Saves a new status list and moves existing tasks along with it:
    renamed statuses carry their tasks over; a removed status with tasks
    still in it is refused (409) — unless `remap_removed` says where those
    tasks go (only the personal-project migration uses that)."""
    scope_dir = config.project_dir(slug)
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        try:
            config.normalize_statuses(slug, [e.model_dump() for e in entries], kind)
        except ValueError as err:
            raise HTTPException(400, str(err))
        old = config.get_statuses(slug, kind)
        mapping: dict[str, str] = {}
        for e in entries:
            original = (e.original or e.name).strip()
            if original in old:
                mapping[original] = e.name.strip()
        tasks = [i for i in _list_items(scope_dir) if i.get("type") == "task" and config.kind_in_project(slug, i) == kind]
        first_visible = next((e.name.strip() for e in entries if not e.archived), entries[0].name.strip())
        moves: list[tuple[dict, str]] = []
        for task in tasks:
            status = task.get("status")
            if status in mapping:
                new = mapping[status]
            elif remap_removed is not None:
                new = remap_removed.get(status, first_visible)
            else:
                count = sum(1 for t in tasks if t.get("status") == status)
                raise HTTPException(409, f"{count} task(s) are still in '{status}' — move them to another status before removing it.")
            if new != status:
                moves.append((task, new))
        config.set_statuses(slug, [e.model_dump() for e in entries], kind)
        state_db.requests_remap_statuses(slug, mapping)
        for task, new in moves:
            path = index.find_path_by_id(content_dir, task["id"])
            if path is None:
                continue
            post = storage.load(path)
            post.metadata["status"] = new
            path.write_bytes(frontmatter.dumps(post).encode("utf-8"))
            index.reindex_item(content_dir, path)
        git_store.commit_all(config.WORKSPACE_DIR, f"Update {slug} statuses", acting_user)
        if git_root != config.WORKSPACE_DIR:
            git_store.commit_all(git_root, f"Update {slug} statuses", acting_user)
        _publish_item_changed(scope_dir, None, acting_user)


@app.put("/api/projects/{slug}/statuses")
def project_set_statuses(slug: str, req: StatusesRequest, user: str = Depends(require_project_admin)):
    if req.kind != "task" and not config.is_research_project(slug):
        raise HTTPException(400, "Only a project with the research workflow has investigation/artifact statuses.")
    _apply_statuses(slug, req.statuses, user, kind=req.kind)
    _mirror_project_to_archeion(slug, user, "Update statuses")
    return project_config(slug, user)


@app.put("/api/projects/{slug}/workflow")
def project_set_workflow(slug: str, req: WorkflowRequest, user: str = Depends(require_project_admin)):
    if config.is_personal_project(slug):
        raise HTTPException(400, "Personal projects don't use the research workflow.")
    with git_store.LOCK:
        in_use = {i.get("status") for i in _list_items(config.project_dir(slug)) if i.get("type") == "task"}
        config.set_research_workflow(slug, req.research, in_use)
        git_store.commit_all(config.WORKSPACE_DIR, f"{'Enable' if req.research else 'Disable'} research workflow in {slug}", user)
    _publish_item_changed(config.project_dir(slug), None, user)
    return project_config(slug, user)


def _migrate_personal_project_statuses() -> None:
    """Personal projects created before their own todo/done default existed
    still carry the six project-wide statuses implicitly — give each an
    explicit todo/done list once, and move its tasks along ("done" stays,
    everything else becomes "todo")."""
    for slug in config.list_projects():
        if not config.is_personal_project(slug) or config.read_project_config(slug).get("statuses"):
            continue
        entries = [StatusEntry(name=n) for n in config.DEFAULT_PERSONAL_STATUSES]
        try:
            _apply_statuses(slug, entries, "praxis", remap_removed={"done": "done"})
        except (HTTPException, vault.ProjectLocked) as err:
            print(f"personal status migration skipped for {slug}: {err}")


def _migrate_project_to_research_locked(slug: str) -> bool:
    """One-time move of a project from before the research workflow into it
    (see config.needs_research_migration): every task it has becomes an
    investigation, so none ends up an orphan task. Caller holds
    git_store.LOCK; an encrypted project that's still sealed is left for
    its next unlock (project_unlock calls this again)."""
    if not config.needs_research_migration(slug):
        return False
    scope_dir = config.project_dir(slug)
    try:
        content_dir, git_root = config.resolve_scope(scope_dir)
    except vault.ProjectLocked:
        return False
    for item in index.list_items(content_dir):
        if item.get("type") != "task" or item.get("kind"):
            continue
        path = index.find_path_by_id(content_dir, item["id"])
        if path is None:
            continue
        post = storage.load(path)
        post.metadata["kind"] = "investigation"
        path.write_bytes(frontmatter.dumps(post).encode("utf-8"))
        index.reindex_item(content_dir, path)
    config.adopt_research_workflow(slug)
    message = f"Move {slug} to the research workflow: existing tasks become investigations"
    git_store.commit_all(config.WORKSPACE_DIR, message, "praxis")
    if git_root != config.WORKSPACE_DIR:
        git_store.commit_all(git_root, message, "praxis")
    return True


def _migrate_projects_to_research() -> list[str]:
    migrated = []
    for slug in config.list_projects():
        with git_store.LOCK:
            if _migrate_project_to_research_locked(slug):
                migrated.append(slug)
    return migrated


@app.put("/api/projects/{slug}/config")
def project_update_config(slug: str, req: ProjectConfigRequest, user: str = Depends(require_project_admin)):
    if not req.name.strip():
        raise HTTPException(400, "Name can't be empty.")
    with git_store.LOCK:
        result = {"name": scopes.set_name(scopes.project(slug), req.name.strip()), "icon": scopes.set_icon(scopes.project(slug), req.icon)}
        git_store.commit_all(config.WORKSPACE_DIR, f"Update {slug} settings", user)
    return result


# --- deleting a whole project or note base ---
#
# Admin-only and confirmed by typing the scope's name. The directory leaves
# the workspace (and with it every task, note, attachment, folder setting
# and, for an encrypted project, its vault.enc) in one commit — so, like any
# deleted note, an unencrypted scope can still be recovered from the git
# history by someone with server access; an encrypted one can't. Submodule
# folders are unlinked first (their Forgejo repos are kept, as always). Now
# entries and status requests about it go too. Its archeion mirror repo is
# kept but loses every collaborator, so nobody keeps reading it.

def _check_delete_confirmation(name: str, req: DeleteScopeRequest) -> None:
    if req.confirm.strip() != name.strip():
        raise HTTPException(400, f"Type the name exactly ({name}) to confirm.")


def _delete_scope_dir(scope_dir: Path, message: str, acting_user: str) -> None:
    """Removes a scope's directory and everything the workspace tracks for
    it — under the caller's git lock."""
    notes_root = _notes_root(scope_dir)
    for path in config.read_submodules_registry(notes_root):
        git_store.remove_submodule(config.WORKSPACE_DIR, str((notes_root / path).relative_to(config.WORKSPACE_DIR)))
    index.remove_scope(scope_dir)
    shutil.rmtree(scope_dir)
    git_store.commit_all(config.WORKSPACE_DIR, message, acting_user)


def _delete_project(slug: str, req: DeleteScopeRequest, acting_user: str) -> dict:
    if config.is_personal_project(slug):
        raise HTTPException(400, "This is a personal project — it can't be deleted.")
    name = scopes.name(scopes.project(slug))
    _check_delete_confirmation(name, req)
    encrypted = vault.has_vault(slug)
    with git_store.LOCK:
        open_dir = vault.active_dir(slug)
        if open_dir:
            index.remove_scope(open_dir)
        vault.discard_project(slug, on_before_wipe=git_store.forget_repo)
        _delete_scope_dir(config.project_dir(slug), f"Delete project {slug}", acting_user)
        state_db.drop_project(slug)
    events.bus.publish(f"project:{slug}", {"type": "scope_deleted", "by": acting_user})
    if not encrypted:
        archeion_mirror.sync_collaborators(slug, name, [], lambda u: None)
    return {"slug": slug}


def _delete_kb(slug: str, req: DeleteScopeRequest, acting_user: str) -> dict:
    name = scopes.name(scopes.kb(slug))
    _check_delete_confirmation(name, req)
    with git_store.LOCK:
        _delete_scope_dir(config.kb_dir(slug), f"Delete note base {slug}", acting_user)
    events.bus.publish(f"kb:{slug}", {"type": "scope_deleted", "by": acting_user})
    archeion_mirror.sync_collaborators(archeion_mirror.kb_repo_name(slug), name, [], lambda u: None)
    return {"slug": slug}


@app.post("/api/projects/{slug}/archive")
def project_set_archived(slug: str, req: ArchiveRequest, user: str = Depends(require_project_admin)):
    if config.is_personal_project(slug):
        raise HTTPException(400, "This is a personal project — it can't be archived.")
    with git_store.LOCK:
        scopes.set_archived(scopes.project(slug), req.archived)
        verb = "Archive" if req.archived else "Unarchive"
        git_store.commit_all(config.WORKSPACE_DIR, f"{verb} {slug}", user)
    return project_config(slug, user)


@app.delete("/api/projects/{slug}")
def project_delete(slug: str, req: DeleteScopeRequest, user: str = Depends(require_project_admin)):
    return _delete_project(slug, req, user)


USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def _member_username(req: MemberRequest) -> str:
    """Who a member add is about, under the caller's git lock. An email
    resolves to the account already linked to it, or provisions one (named
    from metroon, the same way a first sign-in would) — never re-linking an
    existing account's email. A username must be an existing account or,
    for someone who has never signed in (dev mode), a well-formed new one."""
    if req.email:
        email = req.email.strip().lower()
        if "@" not in email:
            raise HTTPException(400, f"Invalid email: {req.email!r}")
        username = config.find_username_by_email(email)
        if not username:
            username = config.provision_user_from_email(email)
            entry = next((e for e in _metroon_directory() if (e.get("email") or "").lower() == email), {})
            _fill_profile(username, entry.get("name"), entry.get("picture"))
        return username
    username = (req.username or "").strip()
    if not username:
        raise HTTPException(400, "Pick someone to add.")
    if username not in config.list_known_users() and not USERNAME_RE.match(username):
        raise HTTPException(400, f"Invalid username: {username!r} (lowercase letters, digits, '.', '_' or '-').")
    return username


@app.post("/api/projects/{slug}/members")
def add_project_member(slug: str, req: MemberRequest, user: str = Depends(require_project_admin)):
    if config.is_personal_project(slug):
        raise HTTPException(400, "This is a personal project — nobody else can be added to it.")
    if req.role not in config.VALID_ROLES:
        raise HTTPException(400, f"Invalid role: {req.role!r} (must be one of {config.VALID_ROLES})")
    with git_store.LOCK:
        # a project with no members configured is open to anyone (everyone acts
        # as admin — see get_role); adding the *first* real member flips that to
        # "only these people", which would otherwise lock out the admin doing it
        # if they added someone else without also adding themselves
        was_open = not scopes.members(scopes.project(slug))
        username = _member_username(req)
        roles = scopes.set_member_role(scopes.project(slug), username, req.role)
        if was_open and user not in roles:
            roles = scopes.set_member_role(scopes.project(slug), user, "admin")
        git_store.commit_all(config.WORKSPACE_DIR, f"Add {username} to {slug}", user)
    _sync_project_collaborators_to_archeion(slug)
    _sync_submodule_collaborators(config.project_dir(slug))
    return {"members": roles, "username": username}


@app.delete("/api/projects/{slug}/members/{username}")
def remove_project_member(slug: str, username: str, user: str = Depends(require_project_admin)):
    if config.is_personal_project(slug):
        raise HTTPException(400, "This is a personal project — its only member can't be removed.")
    with git_store.LOCK:
        roles = scopes.remove_member(scopes.project(slug), username)
        git_store.commit_all(config.WORKSPACE_DIR, f"Remove {username} from {slug}", user)
    _sync_project_collaborators_to_archeion(slug)
    _sync_submodule_collaborators(config.project_dir(slug))
    return {"members": roles}


class UnlockRequest(BaseModel):
    secret: str


@app.get("/api/projects/{slug}/lock-status")
def project_lock_status(slug: str, user: str = Depends(require_project_access)):
    return {"encrypted": vault.has_vault(slug), "open": vault.is_open(slug)}


@app.post("/api/projects/{slug}/encrypt")
def project_encrypt(slug: str, user: str = Depends(require_project_admin)):
    """First-time setup: seal an existing plaintext project into a vault
    and hand back the generated secret — shown to the admin exactly once
    (see vault.py's module docstring for why there's no second chance)."""
    if vault.has_vault(slug):
        raise HTTPException(409, "This project is already encrypted.")
    with git_store.LOCK:
        scope_dir = config.project_dir(slug)
        secret = vault.encrypt_project(
            slug,
            git_init=lambda d: git_store.init_standalone_repo(d, exclude=("project.yml", "vault.enc", ".seal-staging-*")),
        )
        git_store.forget_repo(scope_dir)  # its tasks/knowledge no longer live here — see vault.encrypt_project
        index.rebuild_scope(scope_dir)  # now empty until someone unlocks it again
        state_db.drop_project(slug)  # Now entries / requests name its tasks — nothing about them may outlive the seal
        git_store.commit_all(config.WORKSPACE_DIR, f"Encrypt project {slug}", user)
    return {"secret": secret}


@app.post("/api/projects/{slug}/unlock")
def project_unlock(slug: str, req: UnlockRequest, user: str = Depends(require_project_access)):
    if not vault.has_vault(slug):
        raise HTTPException(400, "This project isn't encrypted.")
    with git_store.LOCK:
        try:
            content_dir = vault.unlock_project(slug, req.secret)
        except vault.WrongSecret:
            raise HTTPException(401, "Wrong project password.")
        git_store.repo(content_dir)  # open (and cache) its own inner repo
        index.rebuild_scope(content_dir)  # the index had nothing for this project while it was sealed
        _migrate_project_to_research_locked(slug)  # a sealed project couldn't be migrated at startup
    return {"ok": True}


@app.post("/api/projects/{slug}/lock")
def project_lock(slug: str, user: str = Depends(require_project_admin)):
    with git_store.LOCK:
        _close_project(slug)
    return {"ok": True}


@app.get("/api/projects/{slug}/tags")
def project_tags(slug: str, user: str = Depends(require_project_access)):
    return _list_tags(config.project_dir(slug))


@app.get("/api/projects/{slug}/folders")
def project_folders(slug: str, user: str = Depends(require_project_access)):
    return _list_folders(config.project_dir(slug))


@app.post("/api/projects/{slug}/folders")
def project_create_folder(slug: str, req: FolderRequest, user: str = Depends(require_project_editor)):
    result = _create_folder(config.project_dir(slug), req, acting_user=user)
    _mirror_project_to_archeion(slug, user, f"Create folder {req.path}")
    return result


@app.delete("/api/projects/{slug}/folders/{folder_path:path}")
def project_delete_folder(slug: str, folder_path: str, user: str = Depends(require_project_editor)):
    result = _delete_folder_or_unlink(config.project_dir(slug), folder_path, acting_user=user)
    _mirror_project_to_archeion(slug, user, f"Delete folder {folder_path}")
    return result


@app.put("/api/projects/{slug}/folders/{folder_path:path}/settings")
def project_folder_settings(
    slug: str, folder_path: str, req: FolderSettingsRequest, user: str = Depends(require_project_editor)
):
    result = _update_folder_settings(config.project_dir(slug), folder_path, req, acting_user=user)
    _mirror_project_to_archeion(slug, user, f"Update settings for folder {folder_path}")
    return result


@app.put("/api/projects/{slug}/folders/{folder_path:path}/name")
def project_rename_folder(slug: str, folder_path: str, req: FolderRenameRequest, user: str = Depends(require_project_editor)):
    result = _rename_folder(config.project_dir(slug), folder_path, req, acting_user=user)
    _mirror_project_to_archeion(slug, user, f"Rename folder {folder_path}")
    return result


@app.post("/api/projects/{slug}/folders/{folder_path:path}/submodule")
def project_convert_folder_submodule(slug: str, folder_path: str, user: str = Depends(require_project_editor)):
    return _convert_folder_to_submodule(config.project_dir(slug), folder_path, acting_user=user)


@app.get("/api/projects/{slug}/attachments")
def project_list_attachments(slug: str, folder: str = "", user: str = Depends(require_project_access)):
    # folder is a query param, not a path segment — a {folder_path:path}
    # segment can't unambiguously address the notes root (empty path), which
    # attachments (unlike folders themselves) need to: an upload with no
    # folder selected lands directly in knowledge/, see _save_attachment.
    return _list_attachments(config.project_dir(slug), folder)


@app.get("/api/projects/{slug}/submodule-files")
def project_submodule_files(slug: str, folder: str = "", user: str = Depends(require_project_access)):
    return _list_submodule_files(config.project_dir(slug), folder)


@app.get("/api/projects/{slug}/submodule-file")
def project_submodule_file(slug: str, path: str, user: str = Depends(require_project_access)):
    return _submodule_file_response(config.project_dir(slug), path)


@app.put("/api/projects/{slug}/submodule-file")
def project_save_submodule_file(slug: str, req: SubmoduleFileSave, user: str = Depends(require_project_editor)):
    return _save_submodule_file(config.project_dir(slug), req, acting_user=user)


@app.post("/api/projects/{slug}/submodule-entries")
def project_create_submodule_entry(slug: str, req: SubmoduleEntryRequest, user: str = Depends(require_project_editor)):
    return _create_submodule_entry(config.project_dir(slug), req, acting_user=user)


@app.delete("/api/projects/{slug}/submodule-entries")
def project_delete_submodule_entry(slug: str, path: str, user: str = Depends(require_project_editor)):
    return _delete_submodule_entry(config.project_dir(slug), path, acting_user=user)


@app.post("/api/projects/{slug}/submodule-entries/move")
def project_move_submodule_entry(slug: str, req: SubmoduleEntryRequest, user: str = Depends(require_project_editor)):
    return _move_submodule_entry(config.project_dir(slug), req, acting_user=user)


@app.get("/api/projects/{slug}/submodule-history")
def project_submodule_history(slug: str, path: str, user: str = Depends(require_project_access)):
    return _submodule_note_history(config.project_dir(slug), path)


@app.post("/api/projects/{slug}/submodule-history/restore")
def project_submodule_restore(slug: str, req: SubmoduleRestoreRequest, user: str = Depends(require_project_editor)):
    return _restore_submodule_note(config.project_dir(slug), req, acting_user=user)


@app.post("/api/projects/{slug}/submodule-upload")
async def project_upload_submodule_file(slug: str, folder: str = Form(""), file: UploadFile = File(...), user: str = Depends(require_project_editor)):
    return await _upload_submodule_file(config.project_dir(slug), folder, file, acting_user=user)


@app.post("/api/projects/{slug}/attachments")
async def project_upload_attachment(
    slug: str, folder: str = Form(""), file: UploadFile = File(...), user: str = Depends(require_project_editor)
):
    result = await _save_attachment(config.project_dir(slug), folder, file, acting_user=user)
    _mirror_project_to_archeion(slug, user, f"Upload {result['filename']}")
    return result


@app.get("/api/projects/{slug}/attachments/{filename}")
def project_get_attachment(slug: str, filename: str, folder: str = "", user: str = Depends(require_project_access)):
    path = _attachment_disk_path(config.project_dir(slug), folder, filename)
    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media_type, content_disposition_type="inline")


@app.get("/api/projects/{slug}/attachments/{filename}/reading")
def project_reading(slug: str, filename: str, folder: str = "", user: str = Depends(require_project_access)):
    return _reading_view(config.project_dir(slug), folder, filename)


@app.post("/api/projects/{slug}/attachments/{filename}/reading")
def project_start_reading(slug: str, filename: str, folder: str = "", user: str = Depends(require_project_editor)):
    result = _start_reading(config.project_dir(slug), folder, filename, user)
    _mirror_project_to_archeion(slug, user, f"Start reading notes for {filename}")
    return result


@app.post("/api/projects/{slug}/attachments/{filename}/reading/lookup")
def project_lookup_reference(slug: str, filename: str, req: BibLookupRequest, folder: str = "", user: str = Depends(require_project_editor)):
    result = _lookup_reference(config.project_dir(slug), folder, filename, req, user)
    _mirror_project_to_archeion(slug, user, f"Update the reference of {filename}")
    return result


@app.put("/api/projects/{slug}/attachments/{filename}/reading/bibtex")
def project_set_reference(slug: str, filename: str, req: BibtexRequest, folder: str = "", user: str = Depends(require_project_editor)):
    result = _set_reference(config.project_dir(slug), folder, filename, req, user)
    _mirror_project_to_archeion(slug, user, f"Update the reference of {filename}")
    return result


@app.put("/api/projects/{slug}/attachments/{filename}/reading/reference")
def project_set_reference_fields(slug: str, filename: str, req: ReferenceRequest, folder: str = "", user: str = Depends(require_project_editor)):
    result = _set_reference_fields(config.project_dir(slug), folder, filename, req, user)
    _mirror_project_to_archeion(slug, user, f"Update the reference of {filename}")
    return result


@app.get("/api/projects/{slug}/attachments/{filename}/highlights")
def project_highlights(slug: str, filename: str, folder: str = "", user: str = Depends(require_project_access)):
    return _highlights_view(config.project_dir(slug), folder, filename, user)


@app.post("/api/projects/{slug}/attachments/{filename}/highlights")
def project_add_highlight(slug: str, filename: str, req: HighlightRequest, folder: str = "", user: str = Depends(require_project_editor)):
    result = _add_highlight(config.project_dir(slug), folder, filename, req, user)
    _mirror_project_to_archeion(slug, user, f"Highlight {filename}")
    return result


@app.put("/api/projects/{slug}/attachments/{filename}/highlights/{highlight_id}")
def project_update_highlight(slug: str, filename: str, highlight_id: str, req: HighlightUpdate, folder: str = "", user: str = Depends(require_project_editor)):
    result = _update_highlight(config.project_dir(slug), folder, filename, highlight_id, req, user)
    _mirror_project_to_archeion(slug, user, f"Comment on a highlight in {filename}")
    return result


@app.delete("/api/projects/{slug}/attachments/{filename}/highlights/{highlight_id}")
def project_delete_highlight(slug: str, filename: str, highlight_id: str, folder: str = "", user: str = Depends(require_project_editor)):
    result = _delete_highlight(config.project_dir(slug), folder, filename, highlight_id, user)
    _mirror_project_to_archeion(slug, user, f"Remove a highlight from {filename}")
    return result


@app.get("/api/projects/{slug}/attachments/{filename}/annotated")
def project_annotated_pdf(slug: str, filename: str, folder: str = "", user: str = Depends(require_project_access)):
    return _annotated_pdf(config.project_dir(slug), folder, filename)


@app.put("/api/projects/{slug}/attachments/{filename}/filename")
def project_rename_attachment(slug: str, filename: str, req: RenameRequest, folder: str = "", user: str = Depends(require_project_editor)):
    result = _rename_attachment(config.project_dir(slug), folder, filename, req, acting_user=user)
    _mirror_project_to_archeion(slug, user, f"Rename {filename} to {result['filename']}")
    return result


@app.delete("/api/projects/{slug}/attachments/{filename}")
def project_delete_attachment(slug: str, filename: str, folder: str = "", user: str = Depends(require_project_editor)):
    result = _delete_attachment(config.project_dir(slug), folder, filename, acting_user=user)
    _mirror_project_to_archeion(slug, user, f"Delete {filename}")
    return result


@app.put("/api/projects/{slug}/items/{item_id}/folder")
def project_move_item(slug: str, item_id: str, req: MoveRequest, user: str = Depends(require_project_editor)):
    result = _move_item(config.project_dir(slug), item_id, req, acting_user=user)
    _mirror_project_to_archeion(slug, user, f"Move {item_id}")
    return result


@app.get("/api/projects/{slug}/items")
def project_items(slug: str, user: str = Depends(require_project_access)):
    return _list_items(config.project_dir(slug))


@app.get("/api/projects/{slug}/items/{item_id}")
def project_get_item(slug: str, item_id: str, user: str = Depends(require_project_access)):
    return _get_item(config.project_dir(slug), item_id, acting_user=user, can_edit_scope=scopes.can_edit(scopes.project(slug), user))


@app.post("/api/projects/{slug}/items")
def project_create_item(slug: str, req: CreateRequest, user: str = Depends(require_project_editor)):
    result = _create_item(config.project_dir(slug), req, project_slug=slug, owner=user)
    _mirror_project_to_archeion(slug, user, f"Create {result['id']}")
    return result


@app.put("/api/projects/{slug}/items/{item_id}")
def project_save_item(slug: str, item_id: str, req: SaveRequest, user: str = Depends(require_project_editor)):
    result = _save_item(config.project_dir(slug), item_id, req, acting_user=user)
    _mirror_project_to_archeion(slug, user, f"Save {item_id}")
    return result


@app.put("/api/projects/{slug}/items/{item_id}/header")
def project_save_header(slug: str, item_id: str, req: HeaderUpdateRequest, user: str = Depends(require_project_editor)):
    result = _save_header(config.project_dir(slug), item_id, req, acting_user=user)
    _mirror_project_to_archeion(slug, user, f"Update {item_id} header")
    return result


@app.put("/api/projects/{slug}/items/{item_id}/owner")
def project_transfer_owner(slug: str, item_id: str, req: TransferOwnerRequest, user: str = Depends(require_project_editor)):
    result = _transfer_owner(config.project_dir(slug), item_id, req, acting_user=user)
    _mirror_project_to_archeion(slug, user, f"Transfer {item_id} to {req.new_owner}")
    return result


@app.put("/api/projects/{slug}/items/{item_id}/filename")
def project_rename_item(slug: str, item_id: str, req: RenameRequest, user: str = Depends(require_project_editor)):
    result = _rename_item_file(config.project_dir(slug), item_id, req, acting_user=user)
    _mirror_project_to_archeion(slug, user, f"Rename {item_id} to {req.filename}")
    return result


@app.delete("/api/projects/{slug}/items/{item_id}")
def project_delete_item(slug: str, item_id: str, user: str = Depends(require_project_editor)):
    result = _delete_item(config.project_dir(slug), item_id, acting_user=user)
    _mirror_project_to_archeion(slug, user, f"Delete {item_id}")
    return result


@app.get("/api/projects/{slug}/items/{item_id}/history")
def project_item_history(slug: str, item_id: str, user: str = Depends(require_project_access)):
    return _item_history(config.project_dir(slug), item_id)


@app.post("/api/projects/{slug}/items/{item_id}/history/{sha}/restore")
def project_item_restore(slug: str, item_id: str, sha: str, user: str = Depends(require_project_editor)):
    result = _restore_item(config.project_dir(slug), item_id, sha, acting_user=user)
    _mirror_project_to_archeion(slug, user, f"Restore {item_id} to {sha[:8]}")
    return result


@app.post("/api/projects/{slug}/items/{item_id}/presence")
def project_item_presence(slug: str, item_id: str, user: str = Depends(require_project_access)):
    return {"users": events.touch_presence(f"project:{slug}", item_id, user)}


@app.get("/api/projects/{slug}/events")
async def project_events(slug: str, request: Request, user: str = Depends(require_project_access)):
    return StreamingResponse(_sse_stream(request, f"project:{slug}"), media_type="text/event-stream")


# --- standalone knowledge base ("Note base") routes — same permissive-
# when-no-members-configured policy as a project (require_kb_access), now
# that a note base has real settings instead of being open to anyone
# logged in unconditionally ---


@app.get("/api/knowledge-bases/{slug}/config")
def kb_config(slug: str, user: str = Depends(require_kb_access)):
    return {
        "name": scopes.name(scopes.kb(slug)),
        "icon": scopes.icon(scopes.kb(slug)),
        "members": scopes.member_roles(scopes.kb(slug)),
        "role": scopes.role(scopes.kb(slug), user),
        "archived": scopes.is_archived(scopes.kb(slug)),
    }


@app.put("/api/knowledge-bases/{slug}/config")
def kb_update_config(slug: str, req: KbConfigRequest, user: str = Depends(require_kb_admin)):
    if not req.name.strip():
        raise HTTPException(400, "Name can't be empty.")
    with git_store.LOCK:
        result = {"name": scopes.set_name(scopes.kb(slug), req.name.strip()), "icon": scopes.set_icon(scopes.kb(slug), req.icon)}
        git_store.commit_all(config.WORKSPACE_DIR, f"Update {slug} settings", user)
    return result


@app.post("/api/knowledge-bases/{slug}/archive")
def kb_set_archived(slug: str, req: ArchiveRequest, user: str = Depends(require_kb_admin)):
    with git_store.LOCK:
        scopes.set_archived(scopes.kb(slug), req.archived)
        verb = "Archive" if req.archived else "Unarchive"
        git_store.commit_all(config.WORKSPACE_DIR, f"{verb} {slug}", user)
    return kb_config(slug, user)


@app.delete("/api/knowledge-bases/{slug}")
def kb_delete(slug: str, req: DeleteScopeRequest, user: str = Depends(require_kb_admin)):
    return _delete_kb(slug, req, user)


@app.post("/api/knowledge-bases/{slug}/members")
def add_kb_member(slug: str, req: MemberRequest, user: str = Depends(require_kb_admin)):
    if req.role not in config.VALID_ROLES:
        raise HTTPException(400, f"Invalid role: {req.role!r} (must be one of {config.VALID_ROLES})")
    with git_store.LOCK:
        # same safeguard as add_project_member: don't let enabling membership on
        # a previously-open note base lock out the admin who just turned it on
        was_open = not scopes.members(scopes.kb(slug))
        username = _member_username(req)
        roles = scopes.set_member_role(scopes.kb(slug), username, req.role)
        if was_open and user not in roles:
            roles = scopes.set_member_role(scopes.kb(slug), user, "admin")
        git_store.commit_all(config.WORKSPACE_DIR, f"Add {username} to {slug}", user)
    _sync_kb_collaborators_to_archeion(slug)
    _sync_submodule_collaborators(config.kb_dir(slug))
    return {"members": roles, "username": username}


@app.delete("/api/knowledge-bases/{slug}/members/{username}")
def remove_kb_member(slug: str, username: str, user: str = Depends(require_kb_admin)):
    with git_store.LOCK:
        roles = scopes.remove_member(scopes.kb(slug), username)
        git_store.commit_all(config.WORKSPACE_DIR, f"Remove {username} from {slug}", user)
    _sync_kb_collaborators_to_archeion(slug)
    _sync_submodule_collaborators(config.kb_dir(slug))
    return {"members": roles}


@app.get("/api/knowledge-bases/{slug}/tags")
def kb_tags(slug: str, user: str = Depends(require_kb_access)):
    return _list_tags(config.kb_dir(slug))


@app.get("/api/knowledge-bases/{slug}/folders")
def kb_folders(slug: str, user: str = Depends(require_kb_access)):
    return _list_folders(config.kb_dir(slug))


@app.post("/api/knowledge-bases/{slug}/folders")
def kb_create_folder(slug: str, req: FolderRequest, user: str = Depends(require_kb_editor)):
    result = _create_folder(config.kb_dir(slug), req, acting_user=user)
    _mirror_kb_to_archeion(slug, user, f"Create folder {req.path}")
    return result


@app.put("/api/knowledge-bases/{slug}/items/{item_id}/folder")
def kb_move_item(slug: str, item_id: str, req: MoveRequest, user: str = Depends(require_kb_editor)):
    result = _move_item(config.kb_dir(slug), item_id, req, acting_user=user)
    _mirror_kb_to_archeion(slug, user, f"Move {item_id}")
    return result


@app.delete("/api/knowledge-bases/{slug}/folders/{folder_path:path}")
def kb_delete_folder(slug: str, folder_path: str, user: str = Depends(require_kb_editor)):
    result = _delete_folder_or_unlink(config.kb_dir(slug), folder_path, acting_user=user)
    _mirror_kb_to_archeion(slug, user, f"Delete folder {folder_path}")
    return result


@app.put("/api/knowledge-bases/{slug}/folders/{folder_path:path}/settings")
def kb_folder_settings(slug: str, folder_path: str, req: FolderSettingsRequest, user: str = Depends(require_kb_editor)):
    result = _update_folder_settings(config.kb_dir(slug), folder_path, req, acting_user=user)
    _mirror_kb_to_archeion(slug, user, f"Update settings for folder {folder_path}")
    return result


@app.put("/api/knowledge-bases/{slug}/folders/{folder_path:path}/name")
def kb_rename_folder(slug: str, folder_path: str, req: FolderRenameRequest, user: str = Depends(require_kb_editor)):
    result = _rename_folder(config.kb_dir(slug), folder_path, req, acting_user=user)
    _mirror_kb_to_archeion(slug, user, f"Rename folder {folder_path}")
    return result


@app.post("/api/knowledge-bases/{slug}/folders/{folder_path:path}/submodule")
def kb_convert_folder_submodule(slug: str, folder_path: str, user: str = Depends(require_kb_editor)):
    result = _convert_folder_to_submodule(config.kb_dir(slug), folder_path, acting_user=user)
    _mirror_kb_to_archeion(slug, user, f"Convert folder {folder_path} to submodule")
    return result


@app.get("/api/knowledge-bases/{slug}/attachments")
def kb_list_attachments(slug: str, folder: str = "", user: str = Depends(require_kb_access)):
    return _list_attachments(config.kb_dir(slug), folder)


@app.get("/api/knowledge-bases/{slug}/submodule-files")
def kb_submodule_files(slug: str, folder: str = "", user: str = Depends(require_kb_access)):
    return _list_submodule_files(config.kb_dir(slug), folder)


@app.get("/api/knowledge-bases/{slug}/submodule-file")
def kb_submodule_file(slug: str, path: str, user: str = Depends(require_kb_access)):
    return _submodule_file_response(config.kb_dir(slug), path)


@app.put("/api/knowledge-bases/{slug}/submodule-file")
def kb_save_submodule_file(slug: str, req: SubmoduleFileSave, user: str = Depends(require_kb_editor)):
    return _save_submodule_file(config.kb_dir(slug), req, acting_user=user)


@app.post("/api/knowledge-bases/{slug}/submodule-entries")
def kb_create_submodule_entry(slug: str, req: SubmoduleEntryRequest, user: str = Depends(require_kb_editor)):
    return _create_submodule_entry(config.kb_dir(slug), req, acting_user=user)


@app.delete("/api/knowledge-bases/{slug}/submodule-entries")
def kb_delete_submodule_entry(slug: str, path: str, user: str = Depends(require_kb_editor)):
    return _delete_submodule_entry(config.kb_dir(slug), path, acting_user=user)


@app.post("/api/knowledge-bases/{slug}/submodule-entries/move")
def kb_move_submodule_entry(slug: str, req: SubmoduleEntryRequest, user: str = Depends(require_kb_editor)):
    return _move_submodule_entry(config.kb_dir(slug), req, acting_user=user)


@app.get("/api/knowledge-bases/{slug}/submodule-history")
def kb_submodule_history(slug: str, path: str, user: str = Depends(require_kb_access)):
    return _submodule_note_history(config.kb_dir(slug), path)


@app.post("/api/knowledge-bases/{slug}/submodule-history/restore")
def kb_submodule_restore(slug: str, req: SubmoduleRestoreRequest, user: str = Depends(require_kb_editor)):
    return _restore_submodule_note(config.kb_dir(slug), req, acting_user=user)


@app.post("/api/knowledge-bases/{slug}/submodule-upload")
async def kb_upload_submodule_file(slug: str, folder: str = Form(""), file: UploadFile = File(...), user: str = Depends(require_kb_editor)):
    return await _upload_submodule_file(config.kb_dir(slug), folder, file, acting_user=user)


@app.post("/api/knowledge-bases/{slug}/attachments")
async def kb_upload_attachment(
    slug: str, folder: str = Form(""), file: UploadFile = File(...), user: str = Depends(require_kb_editor)
):
    result = await _save_attachment(config.kb_dir(slug), folder, file, acting_user=user)
    _mirror_kb_to_archeion(slug, user, f"Upload {result['filename']}")
    return result


@app.get("/api/knowledge-bases/{slug}/attachments/{filename}")
def kb_get_attachment(slug: str, filename: str, folder: str = "", user: str = Depends(require_kb_access)):
    path = _attachment_disk_path(config.kb_dir(slug), folder, filename)
    media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    return FileResponse(path, media_type=media_type, content_disposition_type="inline")


@app.get("/api/knowledge-bases/{slug}/attachments/{filename}/reading")
def kb_reading(slug: str, filename: str, folder: str = "", user: str = Depends(require_kb_access)):
    return _reading_view(config.kb_dir(slug), folder, filename)


@app.post("/api/knowledge-bases/{slug}/attachments/{filename}/reading")
def kb_start_reading(slug: str, filename: str, folder: str = "", user: str = Depends(require_kb_editor)):
    result = _start_reading(config.kb_dir(slug), folder, filename, user)
    _mirror_kb_to_archeion(slug, user, f"Start reading notes for {filename}")
    return result


@app.post("/api/knowledge-bases/{slug}/attachments/{filename}/reading/lookup")
def kb_lookup_reference(slug: str, filename: str, req: BibLookupRequest, folder: str = "", user: str = Depends(require_kb_editor)):
    result = _lookup_reference(config.kb_dir(slug), folder, filename, req, user)
    _mirror_kb_to_archeion(slug, user, f"Update the reference of {filename}")
    return result


@app.put("/api/knowledge-bases/{slug}/attachments/{filename}/reading/bibtex")
def kb_set_reference(slug: str, filename: str, req: BibtexRequest, folder: str = "", user: str = Depends(require_kb_editor)):
    result = _set_reference(config.kb_dir(slug), folder, filename, req, user)
    _mirror_kb_to_archeion(slug, user, f"Update the reference of {filename}")
    return result


@app.put("/api/knowledge-bases/{slug}/attachments/{filename}/reading/reference")
def kb_set_reference_fields(slug: str, filename: str, req: ReferenceRequest, folder: str = "", user: str = Depends(require_kb_editor)):
    result = _set_reference_fields(config.kb_dir(slug), folder, filename, req, user)
    _mirror_kb_to_archeion(slug, user, f"Update the reference of {filename}")
    return result


@app.get("/api/knowledge-bases/{slug}/attachments/{filename}/highlights")
def kb_highlights(slug: str, filename: str, folder: str = "", user: str = Depends(require_kb_access)):
    return _highlights_view(config.kb_dir(slug), folder, filename, user)


@app.post("/api/knowledge-bases/{slug}/attachments/{filename}/highlights")
def kb_add_highlight(slug: str, filename: str, req: HighlightRequest, folder: str = "", user: str = Depends(require_kb_editor)):
    result = _add_highlight(config.kb_dir(slug), folder, filename, req, user)
    _mirror_kb_to_archeion(slug, user, f"Highlight {filename}")
    return result


@app.put("/api/knowledge-bases/{slug}/attachments/{filename}/highlights/{highlight_id}")
def kb_update_highlight(slug: str, filename: str, highlight_id: str, req: HighlightUpdate, folder: str = "", user: str = Depends(require_kb_editor)):
    result = _update_highlight(config.kb_dir(slug), folder, filename, highlight_id, req, user)
    _mirror_kb_to_archeion(slug, user, f"Comment on a highlight in {filename}")
    return result


@app.delete("/api/knowledge-bases/{slug}/attachments/{filename}/highlights/{highlight_id}")
def kb_delete_highlight(slug: str, filename: str, highlight_id: str, folder: str = "", user: str = Depends(require_kb_editor)):
    result = _delete_highlight(config.kb_dir(slug), folder, filename, highlight_id, user)
    _mirror_kb_to_archeion(slug, user, f"Remove a highlight from {filename}")
    return result


@app.get("/api/knowledge-bases/{slug}/attachments/{filename}/annotated")
def kb_annotated_pdf(slug: str, filename: str, folder: str = "", user: str = Depends(require_kb_access)):
    return _annotated_pdf(config.kb_dir(slug), folder, filename)


@app.put("/api/knowledge-bases/{slug}/attachments/{filename}/filename")
def kb_rename_attachment(slug: str, filename: str, req: RenameRequest, folder: str = "", user: str = Depends(require_kb_editor)):
    result = _rename_attachment(config.kb_dir(slug), folder, filename, req, acting_user=user)
    _mirror_kb_to_archeion(slug, user, f"Rename {filename} to {result['filename']}")
    return result


@app.delete("/api/knowledge-bases/{slug}/attachments/{filename}")
def kb_delete_attachment(slug: str, filename: str, folder: str = "", user: str = Depends(require_kb_editor)):
    result = _delete_attachment(config.kb_dir(slug), folder, filename, acting_user=user)
    _mirror_kb_to_archeion(slug, user, f"Delete {filename}")
    return result


@app.get("/api/knowledge-bases/{slug}/items")
def kb_items(slug: str, user: str = Depends(require_kb_access)):
    return _list_items(config.kb_dir(slug))


@app.get("/api/knowledge-bases/{slug}/items/{item_id}")
def kb_get_item(slug: str, item_id: str, user: str = Depends(require_kb_access)):
    return _get_item(config.kb_dir(slug), item_id, acting_user=user, can_edit_scope=scopes.can_edit(scopes.kb(slug), user))


@app.post("/api/knowledge-bases/{slug}/items")
def kb_create_item(slug: str, req: CreateRequest, user: str = Depends(require_kb_editor)):
    if req.type != "knowledge":
        raise HTTPException(400, "Standalone knowledge bases only hold knowledge items, not tasks")
    result = _create_item(config.kb_dir(slug), req, project_slug=None, owner=user)
    _mirror_kb_to_archeion(slug, user, f"Create {result['id']}")
    return result


@app.put("/api/knowledge-bases/{slug}/items/{item_id}")
def kb_save_item(slug: str, item_id: str, req: SaveRequest, user: str = Depends(require_kb_editor)):
    result = _save_item(config.kb_dir(slug), item_id, req, acting_user=user)
    _mirror_kb_to_archeion(slug, user, f"Save {item_id}")
    return result


@app.put("/api/knowledge-bases/{slug}/items/{item_id}/header")
def kb_save_header(slug: str, item_id: str, req: HeaderUpdateRequest, user: str = Depends(require_kb_editor)):
    result = _save_header(config.kb_dir(slug), item_id, req, acting_user=user)
    _mirror_kb_to_archeion(slug, user, f"Update {item_id} header")
    return result


@app.put("/api/knowledge-bases/{slug}/items/{item_id}/owner")
def kb_transfer_owner(slug: str, item_id: str, req: TransferOwnerRequest, user: str = Depends(require_kb_editor)):
    result = _transfer_owner(config.kb_dir(slug), item_id, req, acting_user=user)
    _mirror_kb_to_archeion(slug, user, f"Transfer {item_id} to {req.new_owner}")
    return result


@app.put("/api/knowledge-bases/{slug}/items/{item_id}/filename")
def kb_rename_item(slug: str, item_id: str, req: RenameRequest, user: str = Depends(require_kb_editor)):
    result = _rename_item_file(config.kb_dir(slug), item_id, req, acting_user=user)
    _mirror_kb_to_archeion(slug, user, f"Rename {item_id} to {req.filename}")
    return result


@app.delete("/api/knowledge-bases/{slug}/items/{item_id}")
def kb_delete_item(slug: str, item_id: str, user: str = Depends(require_kb_editor)):
    result = _delete_item(config.kb_dir(slug), item_id, acting_user=user)
    _mirror_kb_to_archeion(slug, user, f"Delete {item_id}")
    return result


@app.get("/api/knowledge-bases/{slug}/items/{item_id}/history")
def kb_item_history(slug: str, item_id: str, user: str = Depends(require_kb_access)):
    return _item_history(config.kb_dir(slug), item_id)


@app.post("/api/knowledge-bases/{slug}/items/{item_id}/history/{sha}/restore")
def kb_item_restore(slug: str, item_id: str, sha: str, user: str = Depends(require_kb_editor)):
    return _restore_item(config.kb_dir(slug), item_id, sha, acting_user=user)


@app.post("/api/knowledge-bases/{slug}/items/{item_id}/presence")
def kb_item_presence(slug: str, item_id: str, user: str = Depends(require_kb_access)):
    return {"users": events.touch_presence(f"kb:{slug}", item_id, user)}


@app.get("/api/knowledge-bases/{slug}/events")
async def kb_events(slug: str, request: Request, user: str = Depends(require_kb_access)):
    return StreamingResponse(_sse_stream(request, f"kb:{slug}"), media_type="text/event-stream")


class _RevalidatedStaticFiles(StaticFiles):
    """No Cache-Control at all lets a browser reuse app.js/style.css on its
    own guess after a deploy, while index.html comes down fresh — the page
    then runs new markup against old code. `no-cache` still caches, but
    checks the ETag first (a 304 when nothing changed)."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


app.mount("/", _RevalidatedStaticFiles(directory=config.APP_DIR / "static", html=True), name="static")
