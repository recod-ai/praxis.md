"""Login and sessions, in one of two modes (PRAXIS_AUTH_MODE): "dev" takes any typed username, "oidc" signs in through metroon."""

from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse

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

router = APIRouter()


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


@router.get("/api/auth/config")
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


@router.get("/api/session")
def get_session(request: Request):
    return {"user": request.session.get("user")}


@router.post("/api/login")
def login(req: LoginRequest, request: Request):
    if AUTH_MODE != "dev":
        raise HTTPException(404)
    if not config.is_valid_username(req.username):
        raise HTTPException(400, "Invalid username: lowercase letters, digits, '.', '_' or '-', starting with a letter or digit.")
    request.session["user"] = req.username
    return {"user": req.username}


@router.post("/api/logout")
def logout(request: Request):
    request.session.clear()
    return {"ok": True}


@router.get("/auth/oidc/login")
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


@router.get("/auth/oidc/callback")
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
