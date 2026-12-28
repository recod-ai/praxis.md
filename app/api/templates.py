"""Item templates: global, not per scope."""


from fastapi import APIRouter, Depends, HTTPException

from .. import config, git_store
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


router = APIRouter()


@router.get("/api/templates")
def list_templates():
    return {item_type: config.list_template_names(item_type) for item_type in config.VALID_TEMPLATE_TYPES}


@router.get("/api/templates/{item_type}/{name}")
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
@router.put("/api/templates/{item_type}/{name}")
def save_template(item_type: str, name: str, req: TemplateRequest, user: str = Depends(get_current_user)):
    if item_type not in config.VALID_TEMPLATE_TYPES:
        raise HTTPException(404, f"No such template type: {item_type!r}")
    with git_store.LOCK:
        saved_name = config.set_template(item_type, name, req.body)
        git_store.commit_all(config.WORKSPACE_DIR, f"Save template {item_type}/{saved_name}", user)
    return {"type": item_type, "name": saved_name}
