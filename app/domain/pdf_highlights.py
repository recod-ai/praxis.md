"""A PDF's highlights: passages marked in the reader, each with an optional comment."""

import datetime
import secrets
from pathlib import Path
from urllib.parse import quote

from fastapi import HTTPException
from fastapi.responses import Response

from .. import config, git_store, highlights
from ..permissions import check_folder_write
from .common import _notes_root, _refuse_inside_submodule, _role_for_scope, _sanitize_relpath
from .reading import _pdf_path
from ..models import HighlightRequest, HighlightUpdate


# --- a PDF's highlights: passages marked in the reader, each with an
# optional comment — see app/highlights.py for where they're kept. Anyone
# who may write in the folder can highlight; only whoever made a highlight
# can change or remove it, like an attachment and whoever uploaded it. ---


def _highlights_view(scope_dir: Path, raw_path: str, filename: str, acting_user: str) -> list[dict]:
    _pdf_path(scope_dir, raw_path, filename)
    folder_dir = _notes_root(config.resolve_content_dir(scope_dir)) / _sanitize_relpath(raw_path)
    return [{**mark, "mine": mark.get("author") == acting_user}
            for mark in highlights.read(folder_dir).get(filename, [])]


def _check_highlight_color(color: str | None) -> None:
    if color is not None and color not in highlights.COLORS:
        raise HTTPException(400, f"Unknown color: {color}.")


def _change_highlights(scope_dir: Path, raw_path: str, filename: str, acting_user: str, change, message: str) -> list[dict]:
    """Runs change(marks) on the PDF's highlights under the folder's write
    gate, then saves and commits them."""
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
        entries = highlights.read(folder_dir)
        marks = entries.get(filename, [])
        change(marks)
        entries[filename] = marks
        highlights.write(folder_dir, entries)
        git_store.commit_all(git_root, message, acting_user)
    return _highlights_view(scope_dir, raw_path, filename, acting_user)


def _own_highlight(marks: list[dict], highlight_id: str, acting_user: str) -> dict:
    mark = next((m for m in marks if m.get("id") == highlight_id), None)
    if mark is None:
        raise HTTPException(404, "Highlight not found.")
    if mark.get("author") != acting_user:
        raise HTTPException(403, "Only whoever made this highlight can change it.")
    return mark


def _add_highlight(scope_dir: Path, raw_path: str, filename: str, req: HighlightRequest, acting_user: str) -> list[dict]:
    _check_highlight_color(req.color)
    if req.page < 1 or not 0 < len(req.rects) <= 500 or any(len(r) != 4 for r in req.rects):
        raise HTTPException(400, "A highlight needs a page and the rectangles it covers.")
    mark = {
        "id": secrets.token_hex(4),
        "page": req.page,
        "rects": [[round(v, 2) for v in r] for r in req.rects],
        "text": req.text.strip()[:2000],
        "comment": req.comment.strip(),
        "color": req.color,
        "author": acting_user,
        "created": datetime.date.today().isoformat(),
    }
    return _change_highlights(scope_dir, raw_path, filename, acting_user, lambda marks: marks.append(mark),
                              f"Highlight page {req.page} of {filename}")


def _update_highlight(scope_dir: Path, raw_path: str, filename: str, highlight_id: str, req: HighlightUpdate, acting_user: str) -> list[dict]:
    _check_highlight_color(req.color)

    def change(marks: list[dict]) -> None:
        mark = _own_highlight(marks, highlight_id, acting_user)
        if req.comment is not None:
            mark["comment"] = req.comment.strip()
        if req.color is not None:
            mark["color"] = req.color

    return _change_highlights(scope_dir, raw_path, filename, acting_user, change, f"Comment on a highlight in {filename}")


def _delete_highlight(scope_dir: Path, raw_path: str, filename: str, highlight_id: str, acting_user: str) -> list[dict]:
    def change(marks: list[dict]) -> None:
        marks.remove(_own_highlight(marks, highlight_id, acting_user))

    return _change_highlights(scope_dir, raw_path, filename, acting_user, change, f"Remove a highlight from {filename}")


def _annotated_pdf(scope_dir: Path, raw_path: str, filename: str) -> Response:
    path = _pdf_path(scope_dir, raw_path, filename)
    folder_dir = _notes_root(config.resolve_content_dir(scope_dir)) / _sanitize_relpath(raw_path)
    data = highlights.annotated_pdf(path, highlights.read(folder_dir).get(filename, []))
    name = f"{path.stem}-annotated.pdf"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename=\"{name}\"; filename*=UTF-8''{quote(name)}"})
