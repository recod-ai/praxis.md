"""Scope administration: statuses, research-workflow migrations, closing and deleting projects and note bases."""

import shutil
from pathlib import Path

import frontmatter
from fastapi import HTTPException

from .. import archeion_mirror, config, events, scopes, git_store, index, state_db, storage, vault
from .common import _notes_root, _publish_item_changed
from .items import _list_items
from ..models import DeleteScopeRequest, StatusEntry


def _close_project(slug: str) -> None:
    """Reseal an open project and drop its cached repo handle — the one
    place both of those have to happen together, whether it's an idle
    timeout, an explicit lock, or shutdown (see lifespan/sweep below)."""
    vault.lock_project(slug, on_before_wipe=git_store.forget_repo)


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
