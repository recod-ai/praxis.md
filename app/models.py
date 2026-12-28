"""Request bodies of the API (pydantic models), shared by the routes and the domain functions that take them."""

from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel

from . import config


def _check_priority(value: str | None) -> str | None:
    value = (value or "").strip().lower() or None
    if value is not None and value not in config.PRIORITIES:
        raise HTTPException(400, f"Invalid priority: {value!r} (one of {', '.join(config.PRIORITIES)}).")
    return value


class LoginRequest(BaseModel):
    username: str


class MemberRequest(BaseModel):
    # who: an existing username, or an email for someone who hasn't signed
    # in yet (see _member_username). Changing a member's role sends the username.
    username: str | None = None
    role: str = config.DEFAULT_ROLE
    email: str | None = None


class TransferOwnerRequest(BaseModel):
    new_owner: str


class RenameRequest(BaseModel):
    filename: str  # basename only, no extension — see _rename_item_file


class SubmoduleFileSave(BaseModel):
    path: str  # submodule folder + path inside the repo, like GET .../submodule-file
    content: str
    base: str  # the version (X-Content-Version) the edit started from


class FolderRequest(BaseModel):
    path: str  # relative to the notes root, e.g. "meetings" or "meetings/2026"


class FolderSettingsRequest(BaseModel):
    """The gear-icon panel on a folder — a full replace of its write-ACL,
    same "always submits everything it currently shows" pattern as a
    project member's role or an item's header (see docs/design/schema.md)."""

    users: list[str] = []


class FolderRenameRequest(BaseModel):
    name: str  # the folder's new last segment only — renaming never moves it to another parent


class MoveRequest(BaseModel):
    folder: str  # relative to the notes root; "" moves it back to the root


class UserProfileRequest(BaseModel):
    full_name: str | None = None
    photo: str | None = None  # a data: URI (see set_user_profile) — full replace, like the header form


class KbConfigRequest(BaseModel):
    name: str
    icon: str
    group: str | None = None  # left out = unchanged; "" = no group


class StatusEntry(BaseModel):
    name: str
    original: str | None = None  # the name it had before this save — how a rename is told apart from remove+add
    color: str | None = None
    archived: bool = False


class StatusesRequest(BaseModel):
    statuses: list[StatusEntry]
    kind: Literal["investigation", "task", "artifact"] = "task"  # which list — see config.get_statuses


class WorkflowRequest(BaseModel):
    research: bool


class ProjectConfigRequest(BaseModel):
    name: str
    icon: str
    group: str | None = None  # left out = unchanged; "" = no group


class ArchiveRequest(BaseModel):
    archived: bool


class DeleteScopeRequest(BaseModel):
    confirm: str  # the scope's current name, typed by the person deleting it


class NewScopeRequest(BaseModel):
    """Creating a project or note base — just a name (icon optional, falls
    back to the type's default). Slug is derived from the name server-side,
    never supplied by the client (see config.create_project/create_kb)."""

    name: str
    icon: str | None = None


class CreateRequest(BaseModel):
    type: Literal["task", "knowledge"]
    title: str = ""  # becomes the body's H1 — see _apply_title
    template: str | None = None
    assigned_to: list[str] = []
    tags: list[str] = []
    due_date: str | None = None
    priority: str | None = None  # tasks only — one of config.PRIORITIES
    status: str | None = None
    parent: str | None = None
    folder: str | None = None  # notes only — which subfolder of knowledge/ to create it in
    # research workflow only (see _apply_research_fields)
    kind: Literal["investigation", "task", "artifact"] | None = None
    hypothesis: str | None = None
    proof_criterion: str | None = None
    artifact_type: str | None = None
    evidence: list[str] | None = None


class SaveRequest(BaseModel):
    body: str
    # the blob version the client started editing from (see GET .../items/{id});
    # omitted (or stale) just falls back to last-write-wins — see _save_item
    base_version: str | None = None


class HeaderUpdateRequest(BaseModel):
    """The owner-editable header fields, sent as a full replace (the client's
    structured form always submits every current value, never a partial
    patch) — see docs/design/schema.md#editor. status/due_date only apply
    to tasks and are ignored for knowledge; assigned_to applies to both
    ("Assigned to" vs "Users" in the UI — see check_body_save)."""

    tags: list[str] = []
    parent: str | None = None
    status: str | None = None
    due_date: str | None = None
    priority: str | None = None  # tasks only; None clears it (full replace, like every other field)
    assigned_to: list[str] = []
    # Research workflow fields — unlike the ones above, None means "leave as
    # is", so callers that rebuild a header from an item (dragging a card,
    # accepting a status request) don't have to know about them.
    kind: Literal["investigation", "task", "artifact"] | None = None
    hypothesis: str | None = None
    proof_criterion: str | None = None
    artifact_type: str | None = None
    evidence: list[str] | None = None


class SubmoduleEntryRequest(BaseModel):
    path: str  # full path: submodule folder + path inside the repo
    kind: Literal["note", "folder"] = "note"
    content: str = ""
    to: str | None = None  # move/rename: the full new path


class SubmoduleRestoreRequest(BaseModel):
    path: str  # submodule folder + path inside the repo
    sha: str


class BibLookupRequest(BaseModel):
    query: str | None = None  # a DOI, an arXiv id or a title; empty = what the PDF says


class BibtexRequest(BaseModel):
    bibtex: str  # empty clears the reference


class BibAuthor(BaseModel):
    family: str
    given: str = ""


class ReferenceRequest(BaseModel):
    """The reference's fields, as typed in the reader — written as BibTeX exactly as given."""
    type: Literal["inproceedings", "article", "preprint"] = "article"
    title: str
    authors: list[BibAuthor] = []
    venue: str = ""
    volume: str = ""
    number: str = ""
    pages: str = ""
    year: str = ""
    publisher: str = ""
    doi: str = ""
    arxiv: str = ""


class HighlightRequest(BaseModel):
    page: int
    rects: list[list[float]]
    text: str = ""
    comment: str = ""
    color: str = "yellow"


class HighlightUpdate(BaseModel):
    comment: str | None = None
    color: str | None = None


class ProfileSyncRequest(BaseModel):
    email: str
    full_name: str | None = None
    photo: str | None = None  # a data: URI, same shape as UserProfileRequest.photo


class TemplateRequest(BaseModel):
    body: str


class NowAddRequest(BaseModel):
    project: str
    task_id: str


class NowOrderEntry(BaseModel):
    project: str
    task_id: str


class NowOrderRequest(BaseModel):
    items: list[NowOrderEntry]


class StatusChangeRequest(BaseModel):
    to_status: str
    note: str = ""


class RequestDecision(BaseModel):
    note: str = ""


class StatusColorRequest(BaseModel):
    color: str  # "#rrggbb"


class UnlockRequest(BaseModel):
    secret: str


class ScopeViewRequest(BaseModel):
    """One person's own view of a scope; a field left out is unchanged."""

    pinned: bool | None = None
    hidden: bool | None = None
