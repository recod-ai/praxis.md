"""Helpers every scope area uses: where a scope's notes live, its role checks, live-update events, and path sanitizing."""

import re
from pathlib import Path

from fastapi import HTTPException

from .. import config, events, scopes


def _notes_root(scope_dir: Path) -> Path:
    return scope_dir / "knowledge"


def _is_project_scope(scope_dir: Path) -> bool:
    return scope_dir.parent == config.PROJECTS_DIR


def _scope_channel(scope_dir: Path) -> str:
    """The events.py channel name for a scope directory — "project:<slug>"
    or "kb:<slug>" — so a single publish reaches every client subscribed to
    that project/note base's SSE stream, see events."""
    return scopes.of_dir(scope_dir).channel


def _role_for_scope(scope_dir: Path, user: str) -> str:
    """A project's or a note base's role for `user`, whichever this
    scope_dir is — used by folder-level checks (check_folder_write) that
    don't otherwise care which kind of scope they're in, same
    parametrized-by-scope_dir spirit as every other helper in this file."""
    return scopes.role(scopes.of_dir(scope_dir), user)


def _publish_item_changed(scope_dir: Path, item_id: str | None, acting_user: str) -> None:
    """Tell every client subscribed to this scope's SSE stream that an item
    changed — the frontend refreshes its list and, if it's the item
    currently open, offers to reload rather than silently overwriting an
    in-progress edit. `by` lets the saving client's own tab recognize and
    ignore its own change instead of notifying itself. Only called when
    commit_all actually made a commit (rewriting identical bytes is a no-op,
    not a real change)."""
    events.bus.publish(_scope_channel(scope_dir), {"type": "item_changed", "id": item_id, "by": acting_user})


def _sanitize_relpath(raw: str) -> str:
    """A folder path made only of sanitized segments, "/"-joined — used for
    both creating a folder and placing/moving a note into one. Empty
    segments (leading/trailing/doubled slashes, ".", "..") are dropped
    rather than rejected, so "a//b/" and "a/b" land the same place. Spaces
    are kept (runs collapsed to one) — a folder is named for people to read
    in the tree, unlike a note's file, which is addressed by its id."""
    parts = [re.sub(r"[^\w\- ]", "-", re.sub(r"\s+", " ", part).strip()) for part in raw.split("/")]
    return "/".join(p for p in parts if p and p != "." and p != "..")


def _refuse_inside_submodule(root: Path, safe_path: str) -> None:
    """The workspace's own notes/folders/attachments are written straight to
    disk and committed to the workspace repo — inside a submodule folder that
    would leave files in its checkout that no repo has. Those folders are
    written through the submodule routes only (commits on their own repo)."""
    for key in config.read_submodules_registry(root):
        if safe_path == key or safe_path.startswith(key + "/"):
            raise HTTPException(400, "That folder is a git repository — add to it from its own folder view.")


# A sandboxed, script-free document for any user-supplied file opened on its
# own URL (S9): an SVG or HTML upload must not run script on praxis.md's
# origin. PDFs are the exception: the browser's PDF viewer refuses a
# sandboxed document, and a PDF cannot script the page that embeds it.
USER_FILE_CSP = "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; sandbox"


def user_file_headers(media_type: str) -> dict[str, str]:
    headers = {"X-Content-Type-Options": "nosniff"}
    if media_type != "application/pdf":
        headers["Content-Security-Policy"] = USER_FILE_CSP
    return headers


def _check_object_id(value: str, what: str) -> None:
    """A git object id from the client (a commit to restore, a blob version to
    merge from) must be hex before it reaches git: `HEAD~1`, `main` or
    `--option` must never be read as a revision (S10)."""
    if not re.fullmatch(r"[0-9a-f]{7,64}", value or ""):
        raise HTTPException(400, f"Invalid {what}.")
