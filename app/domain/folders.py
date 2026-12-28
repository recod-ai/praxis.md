"""Note folders: listing, creating, moving notes between them, renaming, deleting and their settings (folder.yml)."""

import re
import shutil
from pathlib import Path
from urllib.parse import quote, unquote

from fastapi import HTTPException

from .. import config, git_store, index, storage, submodules
from ..permissions import check_folder_write
from .common import _notes_root, _publish_item_changed, _refuse_inside_submodule, _role_for_scope, _sanitize_relpath
from ..models import FolderRenameRequest, FolderRequest, FolderSettingsRequest, MoveRequest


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
