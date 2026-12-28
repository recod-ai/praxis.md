import asyncio
import json
import logging
import mimetypes
import re
import time
from contextlib import asynccontextmanager
from urllib.parse import quote

import httpx
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import config, events, scopes, settings, git_store, index, state_db, vault
from .models import (  # noqa: F401 - moved from main.py
    _check_priority,
    LoginRequest,
    MemberRequest,
    TransferOwnerRequest,
    RenameRequest,
    SubmoduleFileSave,
    FolderRequest,
    FolderSettingsRequest,
    FolderRenameRequest,
    MoveRequest,
    UserProfileRequest,
    KbConfigRequest,
    StatusEntry,
    StatusesRequest,
    WorkflowRequest,
    ProjectConfigRequest,
    ArchiveRequest,
    DeleteScopeRequest,
    NewScopeRequest,
    CreateRequest,
    SaveRequest,
    HeaderUpdateRequest,
    SubmoduleEntryRequest,
    SubmoduleRestoreRequest,
    BibLookupRequest,
    BibtexRequest,
    BibAuthor,
    ReferenceRequest,
    HighlightRequest,
    HighlightUpdate,
    ProfileSyncRequest,
    TemplateRequest,
    NowAddRequest,
    NowOrderEntry,
    NowOrderRequest,
    StatusChangeRequest,
    RequestDecision,
    StatusColorRequest,
    UnlockRequest,
)
from .domain.common import (  # noqa: F401 - moved from main.py
    _notes_root,
    _is_project_scope,
    _scope_channel,
    _role_for_scope,
    _publish_item_changed,
    _sanitize_relpath,
    _refuse_inside_submodule,
)
from .domain.mirror import (  # noqa: F401 - moved from main.py
    _mirror_project_to_archeion,
    _sync_project_collaborators_to_archeion,
    _mirror_kb_to_archeion,
    _sync_kb_collaborators_to_archeion,
    _backfill_archeion_mirrors,
)
from .domain.folders import (  # noqa: F401 - moved from main.py
    _folder_info,
    _list_folders,
    _create_folder,
    _move_item,
    _folder_owned_entirely_by,
    _delete_folder,
    _ATTACHMENT_FOLDER_PARAM,
    _rewrite_attachment_links,
    _rename_folder,
    _update_folder_settings,
)
from .domain.submodule_folders import (  # noqa: F401 - moved from main.py
    _submodule_repo_name,
    _member_roles_for_scope,
    _sync_submodule_collaborators,
    _convert_folder_to_submodule,
    _delete_folder_or_unlink,
    _unlink_submodule_folder,
    _resolve_submodule_path,
    _recorded_repo_name,
    _last_change,
    _list_submodule_files,
    _submodule_file_response,
    _submodule_write,
    _save_submodule_file,
    _create_submodule_entry,
    _delete_submodule_entry,
    _move_submodule_entry,
    _submodule_note_history,
    _restore_submodule_note,
    _upload_submodule_file,
)
from .domain.attachments import (  # noqa: F401 - moved from main.py
    _reading_note,
    _sanitize_filename,
    _unique_attachment_name,
    _list_attachments,
    _save_attachment,
    _attachment_disk_path,
    _delete_attachment,
    _ATTACHMENT_FILE_LINK,
    _rename_attachment,
)
from .domain.reading import (  # noqa: F401 - moved from main.py
    _pdf_path,
    _note_version,
    _reading_view,
    _write_reading_note,
    _start_reading,
    _lookup_reference,
    _set_reference,
    _set_reference_fields,
)
from .domain.pdf_highlights import (  # noqa: F401 - moved from main.py
    _highlights_view,
    _check_highlight_color,
    _change_highlights,
    _own_highlight,
    _add_highlight,
    _update_highlight,
    _delete_highlight,
    _annotated_pdf,
)
from .domain.items import (  # noqa: F401 - moved from main.py
    _list_items,
    _list_tags,
    _get_item,
    _check_parent_is_task,
    _project_slug_of,
    _research_slug,
    _check_task_parent,
    _apply_research_fields,
    _apply_title,
    _create_item,
    _save_item,
    _save_header,
    _rename_item_file,
    _transfer_owner,
    _delete_item,
    _item_history,
    _restore_item,
)
from .domain.focus import (  # noqa: F401 - moved from main.py
    _project_visible,
    _task_or_none,
    _status_color_or_none,
    _task_statuses,
    _task_archived,
    _now_view,
    _request_view,
    _requests_for,
    _own_request_or_404,
)
from .domain.scope_admin import (  # noqa: F401 - moved from main.py
    _close_project,
    _apply_statuses,
    _migrate_personal_project_statuses,
    _migrate_project_to_research_locked,
    _migrate_projects_to_research,
    _check_delete_confirmation,
    _delete_scope_dir,
    _delete_project,
    _delete_kb,
)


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


@app.put("/api/projects/{slug}/statuses/{status}/color")
def project_set_status_color(slug: str, status: str, req: StatusColorRequest, user: str = Depends(require_project_admin)):
    with git_store.LOCK:
        try:
            colors = config.set_status_color(slug, status, req.color)
        except ValueError as e:
            raise HTTPException(400, str(e))
        git_store.commit_all(config.WORKSPACE_DIR, f"Set {slug}'s {status} color", user)
    return {"status_colors": {s: config.status_color(slug, s) for s in config.all_statuses(slug)}}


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
