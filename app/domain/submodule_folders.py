"""Folders backed by a git repository on Forgejo (submodules): conversion, unlinking, browsing and editing their files."""

import mimetypes
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import git
from fastapi import HTTPException, UploadFile
from fastapi.responses import FileResponse

from .. import config, scopes, git_store, index, submodules, vault
from .common import _is_project_scope, _notes_root, _publish_item_changed, _sanitize_relpath
from .folders import _delete_folder, _folder_info, _folder_owned_entirely_by
from ..models import SubmoduleEntryRequest, SubmoduleFileSave, SubmoduleRestoreRequest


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
