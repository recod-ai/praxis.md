import re
from pathlib import Path

import yaml

from . import settings

APP_DIR = settings.APP_DIR
WORKSPACE_DIR = settings.WORKSPACE_DIR

# Editable/git-versioned like everything else under WORKSPACE_DIR — not the
# app's own source tree, so an edit made through the app (see main.py's
# template routes) survives a redeploy instead of being baked into the
# image and overwritten by the next build. Seeded once from the app's
# shipped starter templates by ensure_default_templates().
TEMPLATES_DIR = WORKSPACE_DIR / "templates"
_SHIPPED_TEMPLATES_DIR = APP_DIR / "templates"

# Used instead of an empty body when a task/knowledge item is created with
# no template picked — a generic starting skeleton, not tied to any
# particular kind of work (unlike the named templates above). The leading
# heading is a placeholder like the named templates' own (see
# templates/task/research_question.md) — _apply_title overwrites it when a
# title was given, and it's what a title-less item falls back to showing
# otherwise (storage.title_from_body has no other fallback for a body that
# already starts with a heading).
DEFAULT_ITEM_BODY = "# {Untitled}\n\n## Summary\n\n## Notes\n"

PROJECTS_DIR = WORKSPACE_DIR / "projects"
KNOWLEDGE_BASES_DIR = WORKSPACE_DIR / "knowledge-bases"
USERS_DIR = WORKSPACE_DIR / "users"

DEFAULT_STATUSES = ["proposal", "backlog", "ready", "in_progress", "review", "done"]
DEFAULT_PERSONAL_STATUSES = ["todo", "done"]
STATUS_NAME_RE = re.compile(r"^\w[\w .\-]{0,29}$")
MAX_STATUSES = 20
# Template folders: one per item type, plus one per research-workflow kind
# (an investigation/artifact is a task on disk, but starts from its own
# templates — see template_dir_for).
VALID_TEMPLATE_TYPES = ("task", "knowledge", "investigation", "artifact")

# Hypothesis-driven workflow (`workflow: research` in project.yml, opt-in per
# project — see docs/design/schema.md#research-workflow). Every kind is a
# `type: task` on disk, told apart by `kind:`; a task without one is a plain
# task. Each kind has its own status list.
RESEARCH_WORKFLOW = "research"
NO_WORKFLOW = "none"  # written instead of dropping the key — see needs_research_migration
TASK_KINDS = ("investigation", "task", "artifact")
ARTIFACT_TYPES = ("paper", "patent", "release")
DEFAULT_KIND_STATUSES = {
    "investigation": ["proposal", "in_progress", "outcome", "done"],
    "task": ["backlog", "in_progress", "done"],
    "artifact": ["drafting", "polishing", "internal_review", "submitted"],
}

# Task priority, most urgent first — that order is the sort order (static/app.js's
# PRIORITY_RANK mirrors it). A task with none set sorts after every one of these.
PRIORITIES = ("urgent", "high", "normal", "low")

# Pastel defaults for the Kanban/status-color feature — reuses this app's
# own container tokens (static/style.css's Material 3 palette) for the
# three hues that already exist here (primary/secondary/tertiary), filling
# in the rest with new tones in the same "light tint, dark-enough text"
# family, so a project that's never touched status_colors still looks
# intentional rather than arbitrary.
DEFAULT_STATUS_COLOR_PALETTE = [
    "#e4e1ff",  # primary container (lavender)
    "#e0e1f9",  # secondary container (slate-blue)
    "#cfe8fb",  # sky
    "#fdedc4",  # amber
    "#ffd9e8",  # tertiary container (pink)
    "#d3efdc",  # mint
]

VALID_ROLES = ["admin", "editor", "guest"]
DEFAULT_ROLE = "editor"

DEFAULT_PROJECT_ICON = "folder"
DEFAULT_KB_ICON = "menu_book"

# Folder metadata/ACL (docs/design/schema.md#notes-folders-and-two-views) —
# `folder.yml` is only written once someone deliberately configures a
# folder (creation, or the first time its settings panel is used); a
# folder with none is "normal", unrestricted (see permissions.check_folder_write)
# — same permissive-when-unset spirit as project members/knowledge
# assigned_to. `.attachments.yml` is separate and lazier still: it has to
# be able to exist even in a folder with no folder.yml at all (including
# the notes root, which is never "created" by anyone) — see main.py's
# attachment routes.
FOLDER_CONFIG_FILENAME = "folder.yml"
ATTACHMENTS_INDEX_FILENAME = ".attachments.yml"
SUBMODULES_REGISTRY_FILENAME = ".submodules.yml"
DEFAULT_FOLDER_TYPE = "normal"
VALID_FOLDER_TYPES = ("normal", "submodule")

MAX_UPLOAD_BYTES = settings.MAX_UPLOAD_MB * 1024 * 1024
# Read-only attachments only (main.py never parses these) — a deliberately
# short allowlist, not a general file-upload feature.
ALLOWED_ATTACHMENT_EXTENSIONS = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}


def project_dir(slug: str) -> Path:
    return PROJECTS_DIR / slug


def kb_dir(slug: str) -> Path:
    return KNOWLEDGE_BASES_DIR / slug


def read_project_config(slug: str) -> dict:
    path = project_dir(slug) / "project.yml"
    if path.exists():
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {}


def is_research_project(slug: str) -> bool:
    return read_project_config(slug).get("workflow") == RESEARCH_WORKFLOW


def item_kind(meta: dict) -> str:
    """A task's research-workflow kind — a task without `kind:` (every task
    that predates the workflow) is a plain task."""
    kind = meta.get("kind")
    return kind if kind in TASK_KINDS else "task"


def kind_in_project(slug: str, meta: dict) -> str:
    """The kind that decides a task's statuses: only a research project
    tells kinds apart — anywhere else every task uses the one `statuses:`
    list, whatever `kind:` it may still carry from a time the workflow was on."""
    return item_kind(meta) if is_research_project(slug) else "task"


def get_statuses(slug: str, kind: str = "task") -> list[str]:
    cfg = read_project_config(slug)
    research = cfg.get("workflow") == RESEARCH_WORKFLOW
    if kind != "task" and research:
        own = (cfg.get("kind_statuses") or {}).get(kind)
        return list(own or DEFAULT_KIND_STATUSES[kind])
    if cfg.get("statuses"):
        return list(cfg["statuses"])
    if cfg.get("personal"):
        return list(DEFAULT_PERSONAL_STATUSES)
    return list(DEFAULT_KIND_STATUSES["task"] if research else DEFAULT_STATUSES)


def all_statuses(slug: str) -> list[str]:
    """Every status name any kind of this project uses, without repeats —
    colors are keyed by name, so `in_progress` looks the same on every board."""
    names = list(get_statuses(slug))
    if is_research_project(slug):
        for kind in TASK_KINDS:
            names += [s for s in get_statuses(slug, kind) if s not in names]
    return names


def get_archived_statuses(slug: str, kind: str = "task") -> list[str]:
    """Statuses hidden from the board/list/Home unless "Show archived" is on
    (a per-viewer toggle — see static/app.js). Kept in `statuses` order."""
    archived = set(read_project_config(slug).get("archived_statuses") or [])
    return [s for s in get_statuses(slug, kind) if s in archived]


def set_research_workflow(slug: str, enabled: bool, task_statuses_in_use: set[str] = frozenset()) -> None:
    """Turning the workflow on changes the *default* task statuses (see
    get_statuses) — a project still on the implicit defaults whose tasks use
    a status the new defaults lack gets the old list written out first, so
    no existing task loses its column."""
    cfg = read_project_config(slug)
    if enabled:
        if not cfg.get("statuses") and not task_statuses_in_use <= set(DEFAULT_KIND_STATUSES["task"]):
            cfg["statuses"] = list(DEFAULT_PERSONAL_STATUSES if cfg.get("personal") else DEFAULT_STATUSES)
        cfg["workflow"] = RESEARCH_WORKFLOW
    else:
        cfg["workflow"] = NO_WORKFLOW
    _write_project_config(slug, cfg)


def needs_research_migration(slug: str) -> bool:
    """A project from before the research workflow existed: no `workflow:`
    key at all. Every project created since gets one (create_project), and
    turning the workflow off writes `none` rather than dropping it, so this
    only ever matches a project once."""
    cfg = read_project_config(slug)
    return "workflow" not in cfg and not cfg.get("personal")


def adopt_research_workflow(slug: str) -> None:
    """The project.yml half of migrating a pre-workflow project (main.py's
    _migrate_project_to_research_locked does the tasks): its existing tasks
    become investigations, so the status list they already use becomes the
    Investigations board's — nothing loses its column — and Tasks starts
    from the default list."""
    cfg = read_project_config(slug)
    current = get_statuses(slug)
    cfg["workflow"] = RESEARCH_WORKFLOW
    cfg["kind_statuses"] = {**(cfg.get("kind_statuses") or {}), "investigation": current}
    cfg["statuses"] = list(DEFAULT_KIND_STATUSES["task"])
    _write_project_config(slug, cfg)


def normalize_statuses(slug: str, entries: list[dict], kind: str = "task") -> tuple[list[str], dict[str, str], list[str]]:
    """Validates a proposed status list — each entry {name, color?,
    archived?}, list order being board order — and returns (names, colors,
    archived). Raises ValueError on anything invalid (callers make it a 400)."""
    if not entries:
        raise ValueError("A status list needs at least one status.")
    if len(entries) > MAX_STATUSES:
        raise ValueError(f"At most {MAX_STATUSES} statuses.")
    names: list[str] = []
    colors: dict[str, str] = {}
    archived: list[str] = []
    previous_colors = get_status_colors(slug)
    for index, entry in enumerate(entries):
        name = str(entry.get("name", "")).strip()
        if not STATUS_NAME_RE.match(name):
            raise ValueError(f"Invalid status name: {name!r} (1-30 letters, digits, spaces, '.', '_' or '-').")
        if name.lower() in {n.lower() for n in names}:
            raise ValueError(f"Duplicate status: {name!r}.")
        names.append(name)
        color = entry.get("color") or previous_colors.get(name) or DEFAULT_STATUS_COLOR_PALETTE[index % len(DEFAULT_STATUS_COLOR_PALETTE)]
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError(f"Invalid color: {color!r} (expected #rrggbb)")
        colors[name] = color.lower()
        if entry.get("archived"):
            archived.append(name)
    if len(archived) == len(names):
        raise ValueError("At least one status must stay visible (not archived).")
    return names, colors, archived


def set_statuses(slug: str, entries: list[dict], kind: str = "task") -> None:
    """Saves one kind's list. Colors and the archived flag are keyed by
    status name and shared by every kind's list, so another kind's entries
    are kept as they were."""
    names, colors, archived = normalize_statuses(slug, entries, kind)
    old_names = set(get_statuses(slug, kind))
    cfg = read_project_config(slug)
    if kind == "task" or not is_research_project(slug):
        cfg["statuses"] = names
    else:
        cfg["kind_statuses"] = {**(cfg.get("kind_statuses") or {}), kind: names}
    cfg["status_colors"] = {**(cfg.get("status_colors") or {}), **colors}
    kept = [s for s in (cfg.get("archived_statuses") or []) if s not in old_names and s not in names]
    if kept or archived:
        cfg["archived_statuses"] = kept + archived
    else:
        cfg.pop("archived_statuses", None)
    _write_project_config(slug, cfg)


def get_status_colors(slug: str) -> dict[str, str]:
    """Explicit per-status overrides only — a status with no entry here
    falls back to DEFAULT_STATUS_COLOR_PALETTE, cycled by its position in
    get_statuses (see status_color, which resolves that fallback)."""
    return dict(read_project_config(slug).get("status_colors") or {})


def status_color(slug: str, status: str) -> str:
    overrides = get_status_colors(slug)
    if status in overrides:
        return overrides[status]
    kind = next((k for k in TASK_KINDS if status in get_statuses(slug, k)), "task")
    statuses = get_statuses(slug, kind)
    index = statuses.index(status) if status in statuses else 0
    return DEFAULT_STATUS_COLOR_PALETTE[index % len(DEFAULT_STATUS_COLOR_PALETTE)]


def set_status_color(slug: str, status: str, color: str) -> dict[str, str]:
    if status not in all_statuses(slug):
        raise ValueError(f"Unknown status: {status!r}")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError(f"Invalid color: {color!r} (expected #rrggbb)")
    cfg = read_project_config(slug)
    colors = dict(cfg.get("status_colors") or {})
    colors[status] = color.lower()
    cfg["status_colors"] = colors
    _write_project_config(slug, cfg)
    return colors


def _write_project_config(slug: str, cfg: dict) -> None:
    path = project_dir(slug) / "project.yml"
    path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def get_project_vault_salt(slug: str) -> str | None:
    """The scrypt salt for an encrypted project's secret (hex-encoded) — not
    itself sensitive (a salt's whole purpose is to be public), so it lives
    in the same plaintext project.yml as the name/icon/members. None means
    the project has never been encrypted."""
    return read_project_config(slug).get("vault_salt")


def set_project_vault_salt(slug: str, salt_hex: str) -> None:
    cfg = read_project_config(slug)
    cfg["vault_salt"] = salt_hex
    _write_project_config(slug, cfg)


def read_folder_config(folder_dir: Path) -> dict:
    """`folder.yml` for one specific folder (a directory under some scope's
    knowledge/) — never present for a folder nobody has configured yet, see
    this module's FOLDER_CONFIG_FILENAME docstring."""
    path = folder_dir / FOLDER_CONFIG_FILENAME
    if path.exists():
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {}


def write_folder_config(folder_dir: Path, cfg: dict) -> None:
    folder_dir.mkdir(parents=True, exist_ok=True)
    (folder_dir / FOLDER_CONFIG_FILENAME).write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def set_folder_users(folder_dir: Path, acting_user: str, users: list[str]) -> dict:
    """Write-ACL for a folder (docs/design/schema.md) — `owner` is set once,
    the first time anyone configures this folder (creation, or the first
    settings-panel edit of a pre-existing one), and never changes here."""
    cfg = read_folder_config(folder_dir)
    cfg.setdefault("owner", acting_user)
    cfg.setdefault("type", DEFAULT_FOLDER_TYPE)
    cfg["users"] = list(users)
    write_folder_config(folder_dir, cfg)
    return cfg


def read_submodules_registry(notes_root: Path) -> dict:
    """path -> {owner, remote} for every submodule folder in one scope's
    knowledge/ — kept OUTSIDE the folder itself (unlike a normal folder's
    folder.yml), because once a path is a real git submodule, everything
    inside it belongs to that submodule's own repo — the parent repo can no
    longer track a plain file living alongside it there. One registry file
    at the notes root instead, `.submodules.yml` (never inside any of the
    folders it describes)."""
    path = notes_root / SUBMODULES_REGISTRY_FILENAME
    if path.exists():
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {}


def write_submodules_registry(notes_root: Path, entries: dict) -> None:
    notes_root.mkdir(parents=True, exist_ok=True)
    (notes_root / SUBMODULES_REGISTRY_FILENAME).write_text(yaml.safe_dump(entries, sort_keys=False), encoding="utf-8")


def register_submodule(notes_root: Path, path: str, owner: str, remote: str) -> None:
    entries = read_submodules_registry(notes_root)
    entries[path] = {"owner": owner, "remote": remote}
    write_submodules_registry(notes_root, entries)


def unregister_submodule(notes_root: Path, path: str) -> None:
    entries = read_submodules_registry(notes_root)
    entries.pop(path, None)
    write_submodules_registry(notes_root, entries)


def read_attachments_index(folder_dir: Path) -> dict:
    """filename -> {owner, uploaded} for every attachment uploaded into this
    exact folder (not recursive) — see main.py's attachment routes. Lazily
    created on first upload; can exist even where read_folder_config can't
    (e.g. the notes root, which nobody ever "creates")."""
    path = folder_dir / ATTACHMENTS_INDEX_FILENAME
    if path.exists():
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {}


def write_attachments_index(folder_dir: Path, entries: dict) -> None:
    folder_dir.mkdir(parents=True, exist_ok=True)
    (folder_dir / ATTACHMENTS_INDEX_FILENAME).write_text(yaml.safe_dump(entries, sort_keys=False), encoding="utf-8")


def resolve_scope(scope_dir: Path) -> tuple[Path, Path]:
    """(content_dir, git_root) for a scope directory.

    content_dir is where its actual files (tasks/knowledge) live right now.
    For a note base, or a project that was never encrypted, that's just
    `scope_dir` itself — this only diverges once a project has been sealed
    (see vault.py): from then on its real content only exists in a live,
    decrypted scratch copy while unlocked, so this looks that up instead,
    raising vault.ProjectLocked if nobody's unlocked it yet (main.py turns
    that into a 423 the frontend reads as "ask for this project's
    password").

    git_root is which repo tracks that content: WORKSPACE_DIR for a note
    base or an unencrypted project, exactly as this app has always worked —
    but an unlocked encrypted project is its own independent repo, rooted
    at that same live scratch copy (its .git came along in the same
    archive), not a subdirectory of the shared workspace repo."""
    if scope_dir.parent != PROJECTS_DIR:
        return scope_dir, WORKSPACE_DIR
    slug = scope_dir.name
    from . import vault  # deferred — vault imports config, avoid the cycle

    if not vault.has_vault(slug):
        return scope_dir, WORKSPACE_DIR
    live = vault.active_dir(slug)
    if live is None:
        raise vault.ProjectLocked(slug)
    return live, live


def resolve_content_dir(scope_dir: Path) -> Path:
    return resolve_scope(scope_dir)[0]


def list_projects() -> list[str]:
    if not PROJECTS_DIR.exists():
        return []
    return sorted(p.name for p in PROJECTS_DIR.iterdir() if p.is_dir())


def list_knowledge_bases() -> list[str]:
    if not KNOWLEDGE_BASES_DIR.exists():
        return []
    return sorted(p.name for p in KNOWLEDGE_BASES_DIR.iterdir() if p.is_dir())


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug or "untitled"


def _unique_slug(base: str, existing: list[str]) -> str:
    if base not in existing:
        return base
    n = 2
    while f"{base}-{n}" in existing:
        n += 1
    return f"{base}-{n}"


def create_project(name: str, owner: str, icon: str | None = None) -> str:
    """A brand-new project — unlike an open (memberless) one, it starts with
    the creator as its sole admin, so making one doesn't accidentally open
    it to everyone; they can add members from its Settings panel afterward."""
    slug = _unique_slug(_slugify(name), list_projects())
    d = project_dir(slug)
    (d / "tasks").mkdir(parents=True, exist_ok=True)
    (d / "knowledge").mkdir(parents=True, exist_ok=True)
    _write_project_config(slug, {
        "name": name,
        "icon": icon or DEFAULT_PROJECT_ICON,
        "members": {owner: "admin"},
        "workflow": RESEARCH_WORKFLOW,  # on by default (off from Settings); also marks it as never needing the migration
    })
    return slug


PERSONAL_PROJECT_ICON = "person"


def personal_project_slug(username: str) -> str:
    return f"personal-{username}"


def is_personal_project(slug: str) -> bool:
    """A project flagged `personal: true` in its own project.yml — nobody
    else is ever added to it (see main.py's add_project_member), and it's
    left out of the regular project list (main.py's list_projects): it
    lives inside Home instead (see ensure_personal_project), not alongside
    real, multi-person projects."""
    return bool(read_project_config(slug).get("personal"))


def ensure_personal_project(username: str) -> str:
    """Every account gets exactly one project nobody else belongs to, for
    personal tasks/notes. Home's "my tasks" (main.py's my_tasks) is already
    just an aggregation over every project a person is in, so this is most
    of the feature: a project like any other, just one whose only member is
    its owner and that's hidden from the regular project list/Members UI
    (is_personal_project) — no separate "personal task" concept anywhere
    else. Slug is derived straight from the username, so this is
    idempotent: calling it again for the same person (e.g. on every
    login/Home load) is a no-op once it exists."""
    slug = personal_project_slug(username)
    if slug not in list_projects():
        d = project_dir(slug)
        (d / "tasks").mkdir(parents=True, exist_ok=True)
        (d / "knowledge").mkdir(parents=True, exist_ok=True)
        _write_project_config(slug, {
            "name": "Personal tasks",
            "icon": PERSONAL_PROJECT_ICON,
            "members": {username: "admin"},
            "personal": True,
            "statuses": list(DEFAULT_PERSONAL_STATUSES),
        })
    return slug


def create_kb(name: str, owner: str, icon: str | None = None) -> str:
    slug = _unique_slug(_slugify(name), list_knowledge_bases())
    d = kb_dir(slug)
    (d / "knowledge").mkdir(parents=True, exist_ok=True)
    _write_kb_config(slug, {
        "name": name,
        "icon": icon or DEFAULT_KB_ICON,
        "members": {owner: "admin"},
    })
    return slug


# --- note base settings file (kb.yml). The settings both kinds share (name, icon,
# archived, members) are read and written through app/scopes.py. ---


def read_kb_config(slug: str) -> dict:
    path = kb_dir(slug) / "kb.yml"
    if path.exists():
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {}


def _write_kb_config(slug: str, cfg: dict) -> None:
    path = kb_dir(slug) / "kb.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def list_known_users() -> list[str]:
    """Every username that's either a member of some project/note base, or
    has its own profile file (workspace/users/<username>.yml) — the latter
    covers a bare account auto-provisioned on first OIDC login (see
    provision_user_from_email) that isn't part of anything yet. A profile
    file is what makes someone "known" now; project.yml/kb.yml membership
    only decides what they can *see*, not whether they can log in or show
    up as a person (assignee, tag-chip, etc.) elsewhere."""
    users: set[str] = set()
    for slug in list_projects():
        users.update((read_project_config(slug).get("members") or {}).keys())
    for slug in list_knowledge_bases():
        users.update((read_kb_config(slug).get("members") or {}).keys())
    if USERS_DIR.exists():
        users.update(p.stem for p in USERS_DIR.iterdir() if p.suffix == ".yml")
    return sorted(users)


def get_user_profile(username: str) -> dict:
    """Optional per-user profile (full_name, photo — a data: URI, kept small
    client-side before upload). Usernames themselves still come only from
    project membership (see list_known_users); this is just display
    metadata, and a missing file means "no profile set yet", not "unknown
    user" — same permissive-when-absent spirit as the rest of config.py."""
    path = USERS_DIR / f"{username}.yml"
    if path.exists():
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {}


def set_user_profile(username: str, full_name: str | None, photo: str | None) -> dict:
    USERS_DIR.mkdir(parents=True, exist_ok=True)
    # keeps every other key (email, pinned, hidden) as it is
    profile = {**get_user_profile(username), "full_name": full_name, "photo": photo}
    (USERS_DIR / f"{username}.yml").write_text(yaml.safe_dump(profile, sort_keys=False), encoding="utf-8")
    return profile


def _scope_key(kind: str, slug: str) -> str:
    return f"{kind}/{slug}"


def get_scope_view(username: str) -> dict[str, set[str]]:
    """The person's own pinned and hidden scopes, as "project/<slug>" and
    "kb/<slug>" keys. Per person: it never changes what others see."""
    profile = get_user_profile(username)
    return {k: set(profile.get(k) or []) for k in ("pinned", "hidden")}


def set_scope_view(username: str, kind: str, slug: str, pinned: bool | None, hidden: bool | None) -> dict[str, set[str]]:
    """Pins/unpins and hides/unhides one scope for one person. Pinning and
    hiding exclude each other: pinning unhides, hiding unpins."""
    key = _scope_key(kind, slug)
    view = get_scope_view(username)
    if pinned is not None:
        (view["pinned"].add if pinned else view["pinned"].discard)(key)
        if pinned:
            view["hidden"].discard(key)
    if hidden is not None:
        (view["hidden"].add if hidden else view["hidden"].discard)(key)
        if hidden:
            view["pinned"].discard(key)
    USERS_DIR.mkdir(parents=True, exist_ok=True)
    profile = get_user_profile(username)
    for k in ("pinned", "hidden"):
        if view[k]:
            profile[k] = sorted(view[k])
        else:
            profile.pop(k, None)
    (USERS_DIR / f"{username}.yml").write_text(yaml.safe_dump(profile, sort_keys=False), encoding="utf-8")
    return view


def link_user_email(username: str, email: str) -> dict:
    """Links a username to the email its owner will log in with via OIDC
    (see find_username_by_email/main.py's oidc_callback) — the missing half
    of adding a project/kb member: membership grants access, this is what
    lets that person's Google/metroon identity actually resolve to it.
    Preserves any full_name/photo already on the profile, same
    read-modify-write shape as set_user_profile."""
    USERS_DIR.mkdir(parents=True, exist_ok=True)
    profile = {**get_user_profile(username), "email": email.strip().lower()}
    (USERS_DIR / f"{username}.yml").write_text(yaml.safe_dump(profile, sort_keys=False), encoding="utf-8")
    return profile


# One grammar for every username (S1): it names files (users/<u>.yml) and
# directories (projects/personal-<u>), so nothing else may get through.
USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")


def is_valid_username(username: str) -> bool:
    return bool(USERNAME_RE.fullmatch(username or ""))


def provision_user_from_email(email: str) -> str:
    """Auto-creates a bare account (no project/kb membership) for a
    verified email logging into praxis.md for the first time — see main.py's
    oidc_callback. Being allowed through metroon (which already gates every
    other agorae service the same way) is enough on its own; a project/kb
    admin adding someone as a member only decides what they can *see* once
    they're in, same as archeion/stoa already auto-provision on first OIDC
    login. Username mirrors Forgejo's own derivation (the email's local
    part) so a person's identity looks the same across services."""
    base = re.sub(r"[^a-z0-9._-]+", "-", email.split("@")[0].strip().lower())[:56].strip("-._") or "user"
    username = _unique_slug(base, list_known_users())
    if not is_valid_username(username):
        raise ValueError(f"cannot derive a username from {email!r}")
    link_user_email(username, email)
    return username


def ensure_default_templates() -> None:
    """Seeds workspace/templates/ from the app's shipped starter templates,
    once, the first time each one is missing — never overwrites a template
    someone already edited or added through the app (see main.py's
    template routes). Same "seed once, then it's just data" pattern as
    git_store.ensure_baseline_commit; called from main.py's lifespan."""
    if not _SHIPPED_TEMPLATES_DIR.exists():
        return
    for item_type in VALID_TEMPLATE_TYPES:
        src_dir = _SHIPPED_TEMPLATES_DIR / item_type
        if not src_dir.exists():
            continue
        dest_dir = TEMPLATES_DIR / item_type
        dest_dir.mkdir(parents=True, exist_ok=True)
        for tpl in src_dir.glob("*.md"):
            dest = dest_dir / tpl.name
            if not dest.exists():
                dest.write_text(tpl.read_text(encoding="utf-8"), encoding="utf-8")


def _sanitize_template_name(raw: str) -> str:
    """A safe, flat filename for a template — no path separators or
    traversal, always ending in .md. Same defensive spirit as main.py's
    _sanitize_relpath for folder paths."""
    name = re.sub(r"[^\w.-]", "-", raw.strip())
    name = name.removesuffix(".md") or "untitled"
    return f"{name}.md"


def template_dir_for(item_type: str, kind: str | None) -> str:
    """Where a new item's templates live: an investigation or artifact has
    its own folder; a plain task and a note use their type's."""
    return kind if item_type == "task" and kind in ("investigation", "artifact") else item_type


def list_template_names(item_type: str) -> list[str]:
    d = TEMPLATES_DIR / item_type
    return sorted(p.name for p in d.glob("*.md")) if d.exists() else []


def get_template(item_type: str, name: str) -> str:
    """A template's body, looked up by name among the files of its folder: a
    name is never joined into a path, so `../` cannot leave it (S2)."""
    if name not in list_template_names(item_type):
        raise FileNotFoundError(name)
    return (TEMPLATES_DIR / item_type / name).read_text(encoding="utf-8")


def set_template(item_type: str, raw_name: str, body: str) -> str:
    """Creates or overwrites a template — the same file either way, since
    there's nothing else identifying "this template" besides its name."""
    if item_type not in VALID_TEMPLATE_TYPES:
        raise ValueError(f"Invalid template type: {item_type!r}")
    name = _sanitize_template_name(raw_name)
    dest_dir = TEMPLATES_DIR / item_type
    dest_dir.mkdir(parents=True, exist_ok=True)
    (dest_dir / name).write_text(body, encoding="utf-8")
    return name


def find_username_by_email(email: str) -> str | None:
    """Maps a verified OIDC email (see main.py's /auth/oidc/callback) to
    an existing username, via the `email:` field on that user's profile
    (workspace/users/<username>.yml — hand-editable like project.yml/kb.yml,
    same "files are the source of truth" spirit as the rest of this app).
    Doesn't provision anything itself — see provision_user_from_email for
    what happens when this comes back empty."""
    email = (email or "").strip().lower()
    if not email:
        return None
    for username in list_known_users():
        if (get_user_profile(username).get("email") or "").strip().lower() == email:
            return username
    return None
