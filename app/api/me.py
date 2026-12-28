"""What concerns the signed-in person across scopes: my tasks, investigations to close, the personal project, Now, and status-change requests."""


from fastapi import APIRouter, Depends, HTTPException

from .. import config, scopes, git_store, settings, state_db, vault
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
    ScopeViewRequest,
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


# --- Now (private focus list) and status-change requests -------------------
# Both live in state_db (a real database, not a cache — see its docstring):
# they're interface state about tasks, never task state. The task header,
# status included, is still only ever written by its owner.

router = APIRouter()


@router.get("/api/me/tasks")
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
        if not scopes.can_access(scopes.project(slug), user):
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


@router.get("/api/me/to-close")
def my_investigations_to_close(user: str = Depends(get_current_user)):
    """Investigations this person owns, in research projects, whose tasks
    are all done (each in its board's last status) while the investigation
    itself isn't — time to write the outcome report. Grouped like
    /api/me/tasks."""
    result = []
    for slug in config.list_projects():
        if scopes.is_archived(scopes.project(slug)) or not config.is_research_project(slug):
            continue
        if not scopes.can_access(scopes.project(slug), user):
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


@router.get("/api/me/personal-project")
def my_personal_project(user: str = Depends(get_current_user)):
    """The slug of the current user's own personal project (created on
    first use if it doesn't exist yet) — lets the frontend post new
    personal tasks straight from Home without that project ever showing up
    in the regular project list (see list_projects/is_personal_project)."""
    with git_store.LOCK:
        slug = config.ensure_personal_project(user)
        git_store.commit_all(config.WORKSPACE_DIR, f"Ensure personal project for {user}", user)
    return {"slug": slug, "name": scopes.name(scopes.project(slug))}


@router.get("/api/me")
def me(user: str = Depends(get_current_user)):
    """Who is signed in and what the site lets them do beyond their scopes."""
    return {"user": user, "site_admin": user in settings.SITE_ADMINS}


@router.put("/api/me/scope-view/{kind}/{slug}")
def scope_view_set(kind: str, slug: str, req: ScopeViewRequest, user: str = Depends(get_current_user)):
    """Pin or hide a project/note base in the signed-in person's own sidebar
    and Home. Nobody else's view changes, and access doesn't either."""
    if kind == "project":
        exists = slug in config.list_projects() and not config.is_personal_project(slug)
    elif kind == "kb":
        exists = slug in config.list_knowledge_bases()
    else:
        raise HTTPException(404)
    scope = scopes.project(slug) if kind == "project" else scopes.kb(slug)
    if not exists or not scopes.can_access(scope, user):
        raise HTTPException(404)
    with git_store.LOCK:
        view = config.set_scope_view(user, kind, slug, req.pinned, req.hidden)
        git_store.commit_all(config.WORKSPACE_DIR, f"Update {user}'s view of {slug}", user)
    key = config._scope_key(kind, slug)
    return {"pinned": key in view["pinned"], "hidden": key in view["hidden"]}


@router.get("/api/me/now")
def now_get(user: str = Depends(get_current_user)):
    items = [v for v in (_now_view(r, user) for r in state_db.now_list(user)) if v]
    return {"items": items, "soft_limit": state_db.NOW_SOFT_LIMIT, "hard_limit": state_db.NOW_HARD_LIMIT}


@router.post("/api/me/now")
def now_add(req: NowAddRequest, user: str = Depends(get_current_user)):
    # membership first: an outsider learns nothing, not even that it is encrypted (S14)
    if req.project not in config.list_projects() or not scopes.can_access(scopes.project(req.project), user):
        raise HTTPException(404, "Project not found")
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


@router.put("/api/me/now/order")
def now_order(req: NowOrderRequest, user: str = Depends(get_current_user)):
    state_db.now_reorder(user, [(e.project, e.task_id) for e in req.items])
    return now_get(user)


@router.delete("/api/me/now/{project}/{task_id}")
def now_remove(project: str, task_id: str, user: str = Depends(get_current_user)):
    state_db.now_remove(user, project, task_id)
    return now_get(user)


@router.get("/api/me/requests")
def requests_get(user: str = Depends(get_current_user)):
    return _requests_for(user)


@router.post("/api/projects/{slug}/items/{item_id}/status-requests")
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


@router.post("/api/me/requests/{request_id}/accept")
def request_accept(request_id: int, user: str = Depends(get_current_user)):
    row, task = _own_request_or_404(request_id, user, as_owner=True)
    if row["state"] != "pending":
        raise HTTPException(409, "This request was already answered.")
    if row["to_status"] not in _task_statuses(row["project"], task):
        state_db.request_delete(request_id)
        raise HTTPException(409, "That status no longer exists.")
    slug = row["project"]
    # the same gate as a header save from the editor (S13): the owner must
    # still be an editor of the project, not demoted to guest or removed
    scope = scopes.project(slug)
    if not scopes.can_access(scope, user) or not scopes.can_edit(scope, user):
        raise HTTPException(403, "You no longer have edit access to this project.")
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


@router.post("/api/me/requests/{request_id}/reject")
def request_reject(request_id: int, req: RequestDecision, user: str = Depends(get_current_user)):
    row, _task = _own_request_or_404(request_id, user, as_owner=True)
    if row["state"] != "pending":
        raise HTTPException(409, "This request was already answered.")
    state_db.request_reject(request_id, req.note)
    return _requests_for(user)


@router.delete("/api/me/requests/{request_id}")
def request_cancel(request_id: int, user: str = Depends(get_current_user)):
    """Cancel your own pending request, or dismiss one that was rejected."""
    _own_request_or_404(request_id, user, as_owner=False)
    state_db.request_delete(request_id)
    return _requests_for(user)
