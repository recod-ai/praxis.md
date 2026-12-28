"""A scope is a project or a note base (knowledge base, "kb"): the access
boundary for items, folders, attachments and members (spec/01 §0).

Both kinds keep the same settings in the same shape: `project.yml` or `kb.yml`
with `name`, `icon`, `archived` and `members` (username -> role). This module
is the one place that reads and writes those shared settings, for either kind.
Project-only settings (statuses, research workflow, vault salt) stay in
config.py.

A scope is open to every logged-in user, who then acts as admin, only when its
config says `open: true` (S4). An empty `members` map on its own means nobody
has access: removing members can never open a scope. Scopes that were open the
old way (no members) get the flag once, at startup (migrate_open_flag). An open
scope has no members; adding the first one closes it.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from . import config

ScopeKind = Literal["project", "kb"]


@dataclass(frozen=True)
class Scope:
    kind: ScopeKind
    slug: str

    @property
    def is_project(self) -> bool:
        return self.kind == "project"

    @property
    def dir(self) -> Path:
        return config.project_dir(self.slug) if self.is_project else config.kb_dir(self.slug)

    @property
    def default_icon(self) -> str:
        return config.DEFAULT_PROJECT_ICON if self.is_project else config.DEFAULT_KB_ICON

    @property
    def channel(self) -> str:
        """The events.py channel for this scope's live updates."""
        return f"{self.kind}:{self.slug}"


def project(slug: str) -> Scope:
    return Scope("project", slug)


def kb(slug: str) -> Scope:
    return Scope("kb", slug)


def of_dir(scope_dir: Path) -> Scope:
    """The scope a directory belongs to: projects live under PROJECTS_DIR, note bases under KNOWLEDGE_BASES_DIR."""
    return project(scope_dir.name) if scope_dir.parent == config.PROJECTS_DIR else kb(scope_dir.name)


# --- the settings file ---


def read_config(scope: Scope) -> dict:
    return config.read_project_config(scope.slug) if scope.is_project else config.read_kb_config(scope.slug)


def write_config(scope: Scope, cfg: dict) -> None:
    if scope.is_project:
        config._write_project_config(scope.slug, cfg)
    else:
        config._write_kb_config(scope.slug, cfg)


def _update(scope: Scope, **changes) -> dict:
    cfg = read_config(scope)
    for key, value in changes.items():
        if value is None:
            cfg.pop(key, None)
        else:
            cfg[key] = value
    write_config(scope, cfg)
    return cfg


# --- name, icon, archived ---


def name(scope: Scope) -> str:
    """The display name; the slug (directory name) until someone sets one."""
    return read_config(scope).get("name") or scope.slug


def icon(scope: Scope) -> str:
    return read_config(scope).get("icon") or scope.default_icon


def is_archived(scope: Scope) -> bool:
    """Archived scopes move to the sidebar's Archived section and drop out of
    My tasks and To close (spec/01 UC-5). Access and content don't change."""
    return bool(read_config(scope).get("archived"))


def set_name(scope: Scope, new_name: str) -> str:
    _update(scope, name=new_name)
    return new_name


def set_icon(scope: Scope, new_icon: str) -> str:
    _update(scope, icon=new_icon)
    return new_icon


def set_archived(scope: Scope, archived: bool) -> None:
    _update(scope, archived=True if archived else None)


def group(scope: Scope) -> str | None:
    """Optional free-text group ("PhD", "Courses"...) the sidebar and Home
    sort scopes under; shared by everyone in the scope."""
    return (read_config(scope).get("group") or "").strip() or None


def set_group(scope: Scope, new_group: str | None) -> str | None:
    value = (new_group or "").strip()[:60] or None
    _update(scope, group=value)
    return value


# --- members and roles ---


class LastAdminError(ValueError):
    """A change would leave a closed scope without any admin (S5)."""


def member_roles(scope: Scope) -> dict[str, str]:
    return dict(read_config(scope).get("members") or {})


def members(scope: Scope) -> list[str]:
    return list(member_roles(scope).keys())


def is_open(scope: Scope) -> bool:
    return read_config(scope).get("open") is True


def can_access(scope: Scope, username: str) -> bool:
    return is_open(scope) or username in member_roles(scope)


def role(scope: Scope, username: str) -> str:
    """A member's role. In an open scope everyone is admin."""
    if is_open(scope):
        return "admin"
    return member_roles(scope).get(username, config.DEFAULT_ROLE)


def is_admin(scope: Scope, username: str) -> bool:
    return role(scope, username) == "admin"


def can_edit(scope: Scope, username: str) -> bool:
    return role(scope, username) in ("admin", "editor")


def _check_has_admin(roles: dict[str, str]) -> None:
    if "admin" not in roles.values():
        raise LastAdminError("A project or note base needs at least one admin: make someone else admin first.")


def set_member_role(scope: Scope, username: str, new_role: str, acting_user: str | None = None) -> dict[str, str]:
    """Adds or changes a member. In an open scope this is the first member and
    the scope closes; the acting user joins as admin unless already listed,
    so nobody locks themselves out by adding someone else."""
    if new_role not in config.VALID_ROLES:
        raise ValueError(f"Invalid role: {new_role!r} (must be one of {config.VALID_ROLES})")
    roles = member_roles(scope)
    roles[username] = new_role
    if is_open(scope) and acting_user and acting_user not in roles:
        roles[acting_user] = "admin"
    _check_has_admin(roles)
    _update(scope, members=roles, open=None)
    return roles


def remove_member(scope: Scope, username: str) -> dict[str, str]:
    roles = {u: r for u, r in member_roles(scope).items() if u != username}
    if not is_open(scope):
        _check_has_admin(roles)
    _update(scope, members=roles)
    return roles


def migrate_open_flag() -> list[Scope]:
    """Gives `open: true` to every scope that was open the old way (no
    members and no flag), so it stays open; returns the scopes changed."""
    changed = []
    for scope in [project(s) for s in config.list_projects()] + [kb(s) for s in config.list_knowledge_bases()]:
        cfg = read_config(scope)
        if not cfg.get("members") and "open" not in cfg:
            _update(scope, open=True)
            changed.append(scope)
    return changed
