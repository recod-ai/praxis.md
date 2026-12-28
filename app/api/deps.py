"""Who is asking, and what they may do in a scope: FastAPI dependencies.

`require_<kind>_<level>` check that the scope exists and that the session's
user may read it (access), change content (editor) or administer it (admin);
each returns the username. `scope_ctx(kind, level)` wraps the same checks for
routes written once for both kinds (app/api/scope_*.py) and returns a
ScopeCtx instead.
"""

from dataclasses import dataclass
from pathlib import Path

from fastapi import Depends, HTTPException, Request

from .. import config, scopes
from ..domain.mirror import _mirror_kb_to_archeion, _mirror_project_to_archeion


def get_current_user(request: Request) -> str:
    user = request.session.get("user")
    if not user:
        raise HTTPException(401, "Not logged in")
    return user


def require_project_access(slug: str, user: str = Depends(get_current_user)) -> str:
    if slug not in config.list_projects():
        raise HTTPException(404, "Project not found")
    members = scopes.members(scopes.project(slug))
    if members and user not in members:
        raise HTTPException(403, f"'{user}' is not a member of project '{slug}'")
    return user


def require_project_admin(slug: str, user: str = Depends(require_project_access)) -> str:
    if not scopes.is_admin(scopes.project(slug), user):
        raise HTTPException(403, f"'{user}' is not an admin of project '{slug}'")
    return user


def require_project_editor(slug: str, user: str = Depends(require_project_access)) -> str:
    if not scopes.can_edit(scopes.project(slug), user):
        raise HTTPException(403, f"'{user}' has guest (read-only) access to project '{slug}'")
    return user


def require_kb_access(slug: str, user: str = Depends(get_current_user)) -> str:
    if slug not in config.list_knowledge_bases():
        raise HTTPException(404, "Note base not found")
    members = scopes.members(scopes.kb(slug))
    if members and user not in members:
        raise HTTPException(403, f"'{user}' is not a member of note base '{slug}'")
    return user


def require_kb_admin(slug: str, user: str = Depends(require_kb_access)) -> str:
    if not scopes.is_admin(scopes.kb(slug), user):
        raise HTTPException(403, f"'{user}' is not an admin of note base '{slug}'")
    return user


def require_kb_editor(slug: str, user: str = Depends(require_kb_access)) -> str:
    if not scopes.can_edit(scopes.kb(slug), user):
        raise HTTPException(403, f"'{user}' has guest (read-only) access to note base '{slug}'")
    return user


@dataclass(frozen=True)
class ScopeCtx:
    """The scope a request addresses and the user making it."""

    scope: scopes.Scope
    user: str

    @property
    def dir(self) -> Path:
        return self.scope.dir

    @property
    def can_edit(self) -> bool:
        return scopes.can_edit(self.scope, self.user)

    def mirror(self, message: str) -> None:
        """Push the scope to the archeion mirror after a change (a no-op when the mirror isn't configured)."""
        if self.scope.is_project:
            _mirror_project_to_archeion(self.scope.slug, self.user, message)
        else:
            _mirror_kb_to_archeion(self.scope.slug, self.user, message)


_REQUIRE = {
    ("project", "access"): require_project_access,
    ("project", "editor"): require_project_editor,
    ("project", "admin"): require_project_admin,
    ("kb", "access"): require_kb_access,
    ("kb", "editor"): require_kb_editor,
    ("kb", "admin"): require_kb_admin,
}


def scope_ctx(kind: scopes.ScopeKind, level: str = "access"):
    require = _REQUIRE[(kind, level)]

    def dependency(slug: str, user: str = Depends(require)) -> ScopeCtx:
        return ScopeCtx(scopes.Scope(kind, slug), user)

    return dependency
