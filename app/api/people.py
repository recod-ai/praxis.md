"""People: accounts, the metroon directory, profiles, and turning an email or username into a member."""

import logging
import re
import time

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request

from .. import config, settings, git_store
from ..api.deps import (  # noqa: F401 - moved from main.py
    get_current_user,
    require_kb_access,
    require_kb_admin,
    require_kb_editor,
    require_project_access,
    require_project_admin,
    require_project_editor,
)
from ..models import (  # noqa: F401 - moved from main.py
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
from ..domain.common import (  # noqa: F401 - moved from main.py
    _notes_root,
    _is_project_scope,
    _scope_channel,
    _role_for_scope,
    _publish_item_changed,
    _sanitize_relpath,
    _refuse_inside_submodule,
)
from ..domain.mirror import (  # noqa: F401 - moved from main.py
    _mirror_project_to_archeion,
    _sync_project_collaborators_to_archeion,
    _mirror_kb_to_archeion,
    _sync_kb_collaborators_to_archeion,
    _backfill_archeion_mirrors,
)
from ..domain.folders import (  # noqa: F401 - moved from main.py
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
from ..domain.submodule_folders import (  # noqa: F401 - moved from main.py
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
from ..domain.attachments import (  # noqa: F401 - moved from main.py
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
from ..domain.reading import (  # noqa: F401 - moved from main.py
    _pdf_path,
    _note_version,
    _reading_view,
    _write_reading_note,
    _start_reading,
    _lookup_reference,
    _set_reference,
    _set_reference_fields,
)
from ..domain.pdf_highlights import (  # noqa: F401 - moved from main.py
    _highlights_view,
    _check_highlight_color,
    _change_highlights,
    _own_highlight,
    _add_highlight,
    _update_highlight,
    _delete_highlight,
    _annotated_pdf,
)
from ..domain.items import (  # noqa: F401 - moved from main.py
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
from ..domain.focus import (  # noqa: F401 - moved from main.py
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
from ..domain.scope_admin import (  # noqa: F401 - moved from main.py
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
from .auth import AUTH_MODE, _fill_profile


router = APIRouter()


@router.get("/api/users")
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


@router.get("/api/people")
def people(user: str = Depends(get_current_user)):
    """The add-member picker's list (see _people) — emails included, the
    same ones GET /api/directory already shows any signed-in user."""
    return _people()


@router.get("/api/directory")
def directory(user: str = Depends(get_current_user)):
    """Everyone allowed through metroon (name + email + photo) — kept for
    older clients; the add-member picker now uses GET /api/people."""
    return _metroon_directory()


@router.put("/api/users/me/profile")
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
@router.post("/api/internal/profile-sync")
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
