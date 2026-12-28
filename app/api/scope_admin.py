"""Creating, listing and administering projects and note bases: settings, statuses, workflow, archive, delete, members, encryption."""


from fastapi import APIRouter, Depends, HTTPException

from .. import config, scopes, git_store, index, state_db, vault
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
from .people import _member_username


router = APIRouter()


def _view_fields(scope: scopes.Scope, view: dict[str, set[str]]) -> dict:
    """The scope's shared group plus the person's own pin/hide (Phase 3)."""
    key = config._scope_key(scope.kind, scope.slug)
    return {"group": scopes.group(scope), "pinned": key in view["pinned"], "hidden": key in view["hidden"]}


@router.post("/api/projects")
def create_project(req: NewScopeRequest, user: str = Depends(get_current_user)):
    if not req.name.strip():
        raise HTTPException(400, "Name can't be empty.")
    with git_store.LOCK:
        slug = config.create_project(req.name.strip(), owner=user, icon=req.icon)
        git_store.commit_all(config.WORKSPACE_DIR, f"Create project {slug}", user)
    _mirror_project_to_archeion(slug, user, f"Create project {slug}")
    _sync_project_collaborators_to_archeion(slug)
    return {"slug": slug, "name": scopes.name(scopes.project(slug)), "icon": scopes.icon(scopes.project(slug))}


@router.get("/api/projects")
def list_projects(user: str = Depends(get_current_user)):
    result = []
    view = config.get_scope_view(user)
    for slug in config.list_projects():
        if config.is_personal_project(slug):
            continue
        members = scopes.members(scopes.project(slug))
        if not scopes.can_access(scopes.project(slug), user):
            continue
        result.append({
            "slug": slug,
            "name": scopes.name(scopes.project(slug)),
            "icon": scopes.icon(scopes.project(slug)),
            "members": members,
            "archived": scopes.is_archived(scopes.project(slug)),
            "research": config.is_research_project(slug),
            **_view_fields(scopes.project(slug), view),
        })
    return result


@router.post("/api/knowledge-bases")
def create_kb(req: NewScopeRequest, user: str = Depends(get_current_user)):
    if not req.name.strip():
        raise HTTPException(400, "Name can't be empty.")
    with git_store.LOCK:
        slug = config.create_kb(req.name.strip(), owner=user, icon=req.icon)
        git_store.commit_all(config.WORKSPACE_DIR, f"Create note base {slug}", user)
    _mirror_kb_to_archeion(slug, user, f"Create note base {slug}")
    _sync_kb_collaborators_to_archeion(slug)
    return {"slug": slug, "name": scopes.name(scopes.kb(slug)), "icon": scopes.icon(scopes.kb(slug))}


@router.get("/api/knowledge-bases")
def list_knowledge_bases(user: str = Depends(get_current_user)):
    result = []
    view = config.get_scope_view(user)
    for slug in config.list_knowledge_bases():
        members = scopes.members(scopes.kb(slug))
        if not scopes.can_access(scopes.kb(slug), user):
            continue
        result.append({
            "slug": slug,
            "name": scopes.name(scopes.kb(slug)),
            "icon": scopes.icon(scopes.kb(slug)),
            "members": members,
            "archived": scopes.is_archived(scopes.kb(slug)),
            **_view_fields(scopes.kb(slug), view),
        })
    return result


@router.get("/api/projects/{slug}/config")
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
        "open": scopes.is_open(scopes.project(slug)),
        "role": scopes.role(scopes.project(slug), user),
        "archived": scopes.is_archived(scopes.project(slug)),
        **_view_fields(scopes.project(slug), config.get_scope_view(user)),
    }


@router.put("/api/projects/{slug}/statuses/{status}/color")
def project_set_status_color(slug: str, status: str, req: StatusColorRequest, user: str = Depends(require_project_admin)):
    with git_store.LOCK:
        try:
            colors = config.set_status_color(slug, status, req.color)
        except ValueError as e:
            raise HTTPException(400, str(e))
        git_store.commit_all(config.WORKSPACE_DIR, f"Set {slug}'s {status} color", user)
    return {"status_colors": {s: config.status_color(slug, s) for s in config.all_statuses(slug)}}


@router.put("/api/projects/{slug}/statuses")
def project_set_statuses(slug: str, req: StatusesRequest, user: str = Depends(require_project_admin)):
    if req.kind != "task" and not config.is_research_project(slug):
        raise HTTPException(400, "Only a project with the research workflow has investigation/artifact statuses.")
    _apply_statuses(slug, req.statuses, user, kind=req.kind)
    _mirror_project_to_archeion(slug, user, "Update statuses")
    return project_config(slug, user)


@router.put("/api/projects/{slug}/workflow")
def project_set_workflow(slug: str, req: WorkflowRequest, user: str = Depends(require_project_admin)):
    if config.is_personal_project(slug):
        raise HTTPException(400, "Personal projects don't use the research workflow.")
    with git_store.LOCK:
        in_use = {i.get("status") for i in _list_items(config.project_dir(slug)) if i.get("type") == "task"}
        config.set_research_workflow(slug, req.research, in_use)
        git_store.commit_all(config.WORKSPACE_DIR, f"{'Enable' if req.research else 'Disable'} research workflow in {slug}", user)
    _publish_item_changed(config.project_dir(slug), None, user)
    return project_config(slug, user)


@router.put("/api/projects/{slug}/config")
def project_update_config(slug: str, req: ProjectConfigRequest, user: str = Depends(require_project_admin)):
    if not req.name.strip():
        raise HTTPException(400, "Name can't be empty.")
    with git_store.LOCK:
        result = {"name": scopes.set_name(scopes.project(slug), req.name.strip()), "icon": scopes.set_icon(scopes.project(slug), req.icon)}
        if "group" in req.model_fields_set:
            scopes.set_group(scopes.project(slug), req.group)
        result["group"] = scopes.group(scopes.project(slug))
        git_store.commit_all(config.WORKSPACE_DIR, f"Update {slug} settings", user)
    return result


@router.post("/api/projects/{slug}/archive")
def project_set_archived(slug: str, req: ArchiveRequest, user: str = Depends(require_project_admin)):
    if config.is_personal_project(slug):
        raise HTTPException(400, "This is a personal project — it can't be archived.")
    with git_store.LOCK:
        scopes.set_archived(scopes.project(slug), req.archived)
        verb = "Archive" if req.archived else "Unarchive"
        git_store.commit_all(config.WORKSPACE_DIR, f"{verb} {slug}", user)
    return project_config(slug, user)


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


@router.delete("/api/projects/{slug}")
def project_delete(slug: str, req: DeleteScopeRequest, user: str = Depends(require_project_admin)):
    return _delete_project(slug, req, user)


def _set_role_or_409(scope: scopes.Scope, username: str, role: str, acting_user: str) -> dict[str, str]:
    try:
        return scopes.set_member_role(scope, username, role, acting_user)
    except scopes.LastAdminError as e:
        raise HTTPException(409, str(e)) from None


def _remove_or_409(scope: scopes.Scope, username: str) -> dict[str, str]:
    try:
        return scopes.remove_member(scope, username)
    except scopes.LastAdminError as e:
        raise HTTPException(409, str(e)) from None


@router.post("/api/projects/{slug}/members")
def add_project_member(slug: str, req: MemberRequest, user: str = Depends(require_project_admin)):
    if config.is_personal_project(slug):
        raise HTTPException(400, "This is a personal project — nobody else can be added to it.")
    if req.role not in config.VALID_ROLES:
        raise HTTPException(400, f"Invalid role: {req.role!r} (must be one of {config.VALID_ROLES})")
    with git_store.LOCK:
        # adding the first member closes an open project; the admin doing it
        # joins as admin (see scopes.set_member_role)
        username = _member_username(req)
        roles = _set_role_or_409(scopes.project(slug), username, req.role, user)
        git_store.commit_all(config.WORKSPACE_DIR, f"Add {username} to {slug}", user)
    _sync_project_collaborators_to_archeion(slug)
    _sync_submodule_collaborators(config.project_dir(slug))
    return {"members": roles, "username": username}


@router.delete("/api/projects/{slug}/members/{username}")
def remove_project_member(slug: str, username: str, user: str = Depends(require_project_admin)):
    if config.is_personal_project(slug):
        raise HTTPException(400, "This is a personal project — its only member can't be removed.")
    with git_store.LOCK:
        roles = _remove_or_409(scopes.project(slug), username)
        git_store.commit_all(config.WORKSPACE_DIR, f"Remove {username} from {slug}", user)
    _sync_project_collaborators_to_archeion(slug)
    _sync_submodule_collaborators(config.project_dir(slug))
    return {"members": roles}


@router.get("/api/projects/{slug}/lock-status")
def project_lock_status(slug: str, user: str = Depends(require_project_access)):
    return {"encrypted": vault.has_vault(slug), "open": vault.is_open(slug)}


@router.post("/api/projects/{slug}/encrypt")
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


@router.post("/api/projects/{slug}/unlock")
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


@router.post("/api/projects/{slug}/lock")
def project_lock(slug: str, user: str = Depends(require_project_admin)):
    with git_store.LOCK:
        _close_project(slug)
    return {"ok": True}


@router.get("/api/knowledge-bases/{slug}/config")
def kb_config(slug: str, user: str = Depends(require_kb_access)):
    return {
        "name": scopes.name(scopes.kb(slug)),
        "icon": scopes.icon(scopes.kb(slug)),
        "members": scopes.member_roles(scopes.kb(slug)),
        "open": scopes.is_open(scopes.kb(slug)),
        "role": scopes.role(scopes.kb(slug), user),
        "archived": scopes.is_archived(scopes.kb(slug)),
        **_view_fields(scopes.kb(slug), config.get_scope_view(user)),
    }


@router.put("/api/knowledge-bases/{slug}/config")
def kb_update_config(slug: str, req: KbConfigRequest, user: str = Depends(require_kb_admin)):
    if not req.name.strip():
        raise HTTPException(400, "Name can't be empty.")
    with git_store.LOCK:
        result = {"name": scopes.set_name(scopes.kb(slug), req.name.strip()), "icon": scopes.set_icon(scopes.kb(slug), req.icon)}
        if "group" in req.model_fields_set:
            scopes.set_group(scopes.kb(slug), req.group)
        result["group"] = scopes.group(scopes.kb(slug))
        git_store.commit_all(config.WORKSPACE_DIR, f"Update {slug} settings", user)
    return result


@router.post("/api/knowledge-bases/{slug}/archive")
def kb_set_archived(slug: str, req: ArchiveRequest, user: str = Depends(require_kb_admin)):
    with git_store.LOCK:
        scopes.set_archived(scopes.kb(slug), req.archived)
        verb = "Archive" if req.archived else "Unarchive"
        git_store.commit_all(config.WORKSPACE_DIR, f"{verb} {slug}", user)
    return kb_config(slug, user)


@router.delete("/api/knowledge-bases/{slug}")
def kb_delete(slug: str, req: DeleteScopeRequest, user: str = Depends(require_kb_admin)):
    return _delete_kb(slug, req, user)


@router.post("/api/knowledge-bases/{slug}/members")
def add_kb_member(slug: str, req: MemberRequest, user: str = Depends(require_kb_admin)):
    if req.role not in config.VALID_ROLES:
        raise HTTPException(400, f"Invalid role: {req.role!r} (must be one of {config.VALID_ROLES})")
    with git_store.LOCK:
        username = _member_username(req)
        roles = _set_role_or_409(scopes.kb(slug), username, req.role, user)
        git_store.commit_all(config.WORKSPACE_DIR, f"Add {username} to {slug}", user)
    _sync_kb_collaborators_to_archeion(slug)
    _sync_submodule_collaborators(config.kb_dir(slug))
    return {"members": roles, "username": username}


@router.delete("/api/knowledge-bases/{slug}/members/{username}")
def remove_kb_member(slug: str, username: str, user: str = Depends(require_kb_admin)):
    with git_store.LOCK:
        roles = _remove_or_409(scopes.kb(slug), username)
        git_store.commit_all(config.WORKSPACE_DIR, f"Remove {username} from {slug}", user)
    _sync_kb_collaborators_to_archeion(slug)
    _sync_submodule_collaborators(config.kb_dir(slug))
    return {"members": roles}
