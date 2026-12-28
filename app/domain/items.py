"""Items (tasks and notes): reading, creating, saving body and header, renaming, ownership, deletion and history."""

import datetime
import re
from pathlib import Path

import frontmatter
from fastapi import HTTPException

from .. import config, scopes, git_store, index, storage
from ..permissions import check_body_save, check_folder_write, check_header_save
from .common import _check_object_id, _is_project_scope, _notes_root, _publish_item_changed, _refuse_inside_submodule, _role_for_scope, _sanitize_relpath
from ..models import CreateRequest, HeaderUpdateRequest, RenameRequest, SaveRequest, TransferOwnerRequest, _check_priority


def _list_items(scope_dir: Path) -> list[dict]:
    return index.list_items(config.resolve_content_dir(scope_dir))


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
            try:
                body = config.get_template(tpl_dir, req.template)
            except FileNotFoundError:
                raise HTTPException(404, f"Template not found: {tpl_dir}/{req.template}") from None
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
    if req.base_version:  # empty or missing: last write wins, as before
        _check_object_id(req.base_version, "base version")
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
    _check_object_id(sha, "commit id")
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
