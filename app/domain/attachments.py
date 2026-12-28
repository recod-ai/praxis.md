"""Attachments (PDFs and images) in note folders: upload, listing, serving paths, renaming and deleting."""

import datetime
import re
from pathlib import Path
from urllib.parse import quote, unquote

import frontmatter
from fastapi import HTTPException, UploadFile

from .. import config, git_store, highlights, index, storage
from ..permissions import check_folder_write
from .common import _notes_root, _publish_item_changed, _refuse_inside_submodule, _role_for_scope, _sanitize_relpath
from ..models import RenameRequest


def _reading_note(content_dir: Path, safe_path: str, filename: str) -> dict | None:
    return next(
        (i for i in index.list_items(content_dir)
         if i.get("type") == "knowledge" and i.get("pdf") == filename and (i.get("folder") or "") == safe_path),
        None,
    )


def _sanitize_filename(raw: str) -> str:
    """Basename-only sanitizing for an uploaded file — keeps the extension
    (needed for content-type/allowlist checks and for the browser to know
    how to render it), sanitizes everything before it the same way
    _sanitize_relpath sanitizes a folder segment."""
    stem, _, ext = raw.rpartition(".")
    stem = re.sub(r"[^\w-]", "-", (stem or raw).strip()) or "file"
    return f"{stem}.{ext.lower()}" if ext else stem


def _unique_attachment_name(folder_dir: Path, name: str) -> str:
    if not (folder_dir / name).exists():
        return name
    stem, _, ext = name.rpartition(".")
    n = 2
    while (folder_dir / f"{stem}-{n}.{ext}").exists():
        n += 1
    return f"{stem}-{n}.{ext}"


def _list_attachments(scope_dir: Path, raw_path: str) -> list[dict]:
    """Every attachment directly in this folder (not recursive, same as
    notesInCurrentFolder client-side) — cross-referenced against what's
    actually still on disk, in case one was removed outside the app (same
    ground-truth-is-the-filesystem spirit as storage.py)."""
    safe_path = _sanitize_relpath(raw_path)
    content_dir = config.resolve_content_dir(scope_dir)
    folder_dir = _notes_root(content_dir) / safe_path
    entries = config.read_attachments_index(folder_dir)
    return [
        {"folder": safe_path, "filename": name, "owner": meta.get("owner"), "uploaded": meta.get("uploaded")}
        for name, meta in entries.items()
        if (folder_dir / name).is_file()
    ]


async def _save_attachment(scope_dir: Path, raw_path: str, file: UploadFile, acting_user: str) -> dict:
    safe_path = _sanitize_relpath(raw_path)
    ext = Path(file.filename or "").suffix.lower()
    if ext not in config.ALLOWED_ATTACHMENT_EXTENSIONS:
        raise HTTPException(400, f"Unsupported file type: {ext or '(none)'}. Allowed: PDF and images only.")

    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        _refuse_inside_submodule(_notes_root(content_dir), safe_path)
        folder_dir = _notes_root(content_dir) / safe_path
        folder_meta = config.read_folder_config(folder_dir)
        decision = check_folder_write(folder_meta, _role_for_scope(scope_dir, acting_user), acting_user)
        if not decision.allowed:
            raise HTTPException(403, decision.reason)

        folder_dir.mkdir(parents=True, exist_ok=True)
        data = await file.read()
        if len(data) > config.MAX_UPLOAD_BYTES:
            raise HTTPException(413, f"File too large (max {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB).")

        filename = _unique_attachment_name(folder_dir, _sanitize_filename(file.filename or "upload"))
        (folder_dir / filename).write_bytes(data)

        index_entries = config.read_attachments_index(folder_dir)
        index_entries[filename] = {"owner": acting_user, "uploaded": datetime.date.today().isoformat()}
        config.write_attachments_index(folder_dir, index_entries)

        if git_store.commit_all(git_root, f"Upload {filename} to {safe_path or '(root)'}", acting_user):
            _publish_item_changed(scope_dir, None, acting_user)
    return {"folder": safe_path, "filename": filename}


def _attachment_disk_path(scope_dir: Path, raw_path: str, filename: str) -> Path:
    safe_path = _sanitize_relpath(raw_path)
    content_dir = config.resolve_content_dir(scope_dir)
    path = _notes_root(content_dir) / safe_path / filename
    entries = config.read_attachments_index(_notes_root(content_dir) / safe_path)
    if filename not in entries or not path.is_file():
        raise HTTPException(404, "Attachment not found.")
    return path


def _delete_attachment(scope_dir: Path, raw_path: str, filename: str, acting_user: str) -> dict:
    safe_path = _sanitize_relpath(raw_path)
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        folder_dir = _notes_root(content_dir) / safe_path
        entries = config.read_attachments_index(folder_dir)
        meta = entries.get(filename)
        if meta is None or not (folder_dir / filename).is_file():
            raise HTTPException(404, "Attachment not found.")
        if meta.get("owner") != acting_user:
            raise HTTPException(403, "Only whoever uploaded this file can delete it.")

        (folder_dir / filename).unlink()
        del entries[filename]
        config.write_attachments_index(folder_dir, entries)
        marks = highlights.read(folder_dir)
        if marks.pop(filename, None) is not None:
            highlights.write(folder_dir, marks)
        if git_store.commit_all(git_root, f"Delete {filename} from {safe_path or '(root)'}", acting_user):
            _publish_item_changed(scope_dir, None, acting_user)
    return {"folder": safe_path, "filename": filename}


_ATTACHMENT_FILE_LINK = re.compile(r"(/attachments/)([^/?\s)\"']+)(\?folder=)([^)\s\"'&#]*)")


def _rename_attachment(scope_dir: Path, raw_path: str, filename: str, req: RenameRequest, acting_user: str) -> dict:
    """Renames an attachment in place, keeping its extension. A note embeds
    it by URL (see _rewrite_attachment_links) and a PDF's reading note
    points at it by `pdf:`, so both follow the new name. Same write gate as
    uploading into the folder — nothing is lost, unlike _delete_attachment."""
    safe_path = _sanitize_relpath(raw_path)
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        root = _notes_root(content_dir)
        _refuse_inside_submodule(root, safe_path)
        folder_dir = root / safe_path
        entries = config.read_attachments_index(folder_dir)
        if filename not in entries or not (folder_dir / filename).is_file():
            raise HTTPException(404, "Attachment not found.")
        decision = check_folder_write(config.read_folder_config(folder_dir), _role_for_scope(scope_dir, acting_user), acting_user)
        if not decision.allowed:
            raise HTTPException(403, decision.reason)

        ext = Path(filename).suffix.lower()
        stem = req.filename.strip()
        if stem.lower().endswith(ext):
            stem = stem[: -len(ext)]
        new_name = _sanitize_filename(f"{stem.strip() or 'file'}{ext}")
        if new_name == filename:
            return {"folder": safe_path, "filename": filename}
        if new_name in entries or (folder_dir / new_name).exists():
            raise HTTPException(409, f"A file named {new_name} already exists here.")

        (folder_dir / filename).rename(folder_dir / new_name)
        entries = {(new_name if k == filename else k): v for k, v in entries.items()}
        config.write_attachments_index(folder_dir, entries)
        marks = highlights.read(folder_dir)
        if filename in marks:
            highlights.write(folder_dir, {(new_name if k == filename else k): v for k, v in marks.items()})

        def fix(match: re.Match) -> str:
            if unquote(match.group(2)) == filename and unquote(match.group(4)) == safe_path:
                return match.group(1) + quote(new_name, safe="") + match.group(3) + match.group(4)
            return match.group(0)

        for path in storage.all_files(content_dir):
            text = path.read_text(encoding="utf-8")
            updated = _ATTACHMENT_FILE_LINK.sub(fix, text)
            if updated != text:
                path.write_text(updated, encoding="utf-8")
        note = _reading_note(content_dir, safe_path, filename)
        if note:
            path = index.find_path_by_id(content_dir, note["id"])
            post = storage.load(path)
            post.metadata["pdf"] = new_name
            path.write_bytes(frontmatter.dumps(post).encode("utf-8"))
        index.rebuild_scope(content_dir)
        if git_store.commit_all(git_root, f"Rename {filename} to {new_name} in {safe_path or '(root)'}", acting_user):
            _publish_item_changed(scope_dir, note["id"] if note else None, acting_user)
    return {"folder": safe_path, "filename": new_name}
