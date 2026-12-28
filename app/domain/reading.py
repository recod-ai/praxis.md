"""Reading a PDF: its bibliographic reference and the reading note kept beside it."""

import datetime
from pathlib import Path

import frontmatter
from fastapi import HTTPException

from .. import bib, config, git_store, index, storage
from ..permissions import check_folder_write
from .attachments import _attachment_disk_path, _reading_note
from .common import _notes_root, _publish_item_changed, _refuse_inside_submodule, _role_for_scope, _sanitize_relpath
from .items import _apply_title
from ..models import BibLookupRequest, BibtexRequest, ReferenceRequest


# --- reading a PDF: its reference and the reading note ---
#
# Each PDF attachment can have one reading note: an ordinary note in the
# same folder, whose header holds `pdf:` (the attachment's file name) and,
# once found or typed, `bibtex:` — the reference in Google Scholar's layout.
# The note's body is the fichamento. The reference is a fact about the PDF,
# not the note owner's opinion, so anyone who may write in the folder can
# set it — that's why it has its own routes instead of the owner-only
# header save.


def _pdf_path(scope_dir: Path, raw_path: str, filename: str) -> Path:
    path = _attachment_disk_path(scope_dir, raw_path, filename)
    if path.suffix.lower() != ".pdf":
        raise HTTPException(400, "Only a PDF has a reference and reading notes.")
    return path


def _note_version(scope_dir: Path, item_id: str) -> str | None:
    content_dir, git_root = config.resolve_scope(scope_dir)
    path = index.find_path_by_id(content_dir, item_id)
    return git_store.current_blob_sha(git_root, str(path.relative_to(git_root))) if path else None


def _reading_view(scope_dir: Path, raw_path: str, filename: str) -> dict:
    path = _pdf_path(scope_dir, raw_path, filename)
    safe_path = _sanitize_relpath(raw_path)
    note = _reading_note(config.resolve_content_dir(scope_dir), safe_path, filename)
    bibtex = ((note or {}).get("bibtex") or "").strip()
    record = bib.parse_bibtex(bibtex) if bibtex else None
    return {
        "folder": safe_path,
        "filename": filename,
        "note_id": note["id"] if note else None,
        "note_version": _note_version(scope_dir, note["id"]) if note else None,
        "bibtex": bibtex,
        "bib_source": (note or {}).get("bib_source"),
        "record": record,
        "citation": bib.citation(record, exact=True) if record else None,
        "hints": bib.extract_hints(path),
    }


def _write_reading_note(scope_dir: Path, raw_path: str, filename: str, acting_user: str, *,
                        title: str | None = None, bibtex: str | None = None, bib_source: str | None = None) -> None:
    """Creates the PDF's reading note if it doesn't exist yet, and sets its
    reference when `bibtex` is given ("" clears it). Same write gate as
    uploading into that folder."""
    safe_path = _sanitize_relpath(raw_path)
    _pdf_path(scope_dir, raw_path, filename)
    content_dir, git_root = config.resolve_scope(scope_dir)
    with git_store.LOCK:
        root = _notes_root(content_dir)
        _refuse_inside_submodule(root, safe_path)
        folder_dir = root / safe_path
        decision = check_folder_write(config.read_folder_config(folder_dir), _role_for_scope(scope_dir, acting_user), acting_user)
        if not decision.allowed:
            raise HTTPException(403, decision.reason)

        note = _reading_note(content_dir, safe_path, filename)
        today = datetime.date.today().isoformat()
        if note:
            path = index.find_path_by_id(content_dir, note["id"])
            post = storage.load(path)
            message = f"Update the reference of {filename}"
        else:
            item_id = index.next_id(content_dir, "knowledge")
            template = config.TEMPLATES_DIR / "knowledge" / "reading.md"
            body = template.read_text(encoding="utf-8") if template.exists() else config.DEFAULT_ITEM_BODY
            body = _apply_title(body, title or Path(filename).stem)
            post = frontmatter.Post(body, id=item_id, type="knowledge", parent=None, owner=acting_user,
                                    assigned_to=[], tags=[], created=today, updated=today, pdf=filename)
            path = folder_dir / f"{item_id}.md"
            message = f"Start reading notes for {filename}"
        if bibtex is not None:
            if bibtex.strip():
                post.metadata["bibtex"] = bibtex.strip()
                post.metadata["bib_source"] = bib_source or "manual"
            else:
                post.metadata.pop("bibtex", None)
                post.metadata.pop("bib_source", None)
        post.metadata["updated"] = today
        path.write_bytes(frontmatter.dumps(post).encode("utf-8"))
        index.reindex_item(content_dir, path)
        if git_store.commit_all(git_root, message, acting_user):
            _publish_item_changed(scope_dir, post.metadata["id"], acting_user)


def _start_reading(scope_dir: Path, raw_path: str, filename: str, acting_user: str) -> dict:
    _write_reading_note(scope_dir, raw_path, filename, acting_user)
    return _reading_view(scope_dir, raw_path, filename)


def _lookup_reference(scope_dir: Path, raw_path: str, filename: str, req: BibLookupRequest, acting_user: str) -> dict:
    # the network lookup runs outside the git lock — it can take seconds
    hints = bib.extract_hints(_pdf_path(scope_dir, raw_path, filename))
    record = bib.lookup(hints, req.query)
    if record is None:
        raise HTTPException(404, "No match found. Try the DOI, the arXiv id or the exact title.")
    _write_reading_note(scope_dir, raw_path, filename, acting_user, title=bib.sentence_case(record["title"]),
                        bibtex=bib.format_bibtex(record), bib_source=record["source"])
    return _reading_view(scope_dir, raw_path, filename)


def _set_reference(scope_dir: Path, raw_path: str, filename: str, req: BibtexRequest, acting_user: str) -> dict:
    if req.bibtex.strip() and bib.parse_bibtex(req.bibtex) is None:
        raise HTTPException(400, "Couldn't read that BibTeX — it needs at least @type{key, title={…}}.")
    record = bib.parse_bibtex(req.bibtex) if req.bibtex.strip() else None
    _write_reading_note(scope_dir, raw_path, filename, acting_user, title=record["title"] if record else None, bibtex=req.bibtex)
    return _reading_view(scope_dir, raw_path, filename)


def _set_reference_fields(scope_dir: Path, raw_path: str, filename: str, req: ReferenceRequest, acting_user: str) -> dict:
    record = req.model_dump()
    if not record["title"].strip():
        raise HTTPException(400, "A reference needs a title.")
    record["authors"] = [a for a in record["authors"] if a["family"].strip()]
    year = record["year"].strip()
    record["year"] = int(year) if year.isdigit() else year
    _write_reading_note(scope_dir, raw_path, filename, acting_user, title=record["title"].strip(),
                        bibtex=bib.format_bibtex(record, exact=True))
    return _reading_view(scope_dir, raw_path, filename)
