"""praxis.md: the FastAPI app. Startup and shutdown, the session middleware,
and the routers: app/api/ holds every route, app/domain/ the logic behind them.
See docs/design/restructure.md for the layout."""

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from . import config, git_store, index, settings, vault
from .api import (
    auth,
    me,
    people,
    scope_admin,
    scope_attachments,
    scope_events,
    scope_folders,
    scope_highlights,
    scope_items,
    scope_reading,
    scope_submodules,
    templates,
)
from .domain.mirror import _backfill_archeion_mirrors, _mirror_project_to_archeion
from .domain.scope_admin import _migrate_personal_project_statuses, _migrate_projects_to_research


async def _idle_sweep_loop() -> None:
    """Reseal any project nobody's touched in a while — see
    vault.IDLE_TIMEOUT_SECONDS. A minute's granularity is plenty; nothing
    here is time-critical."""
    while True:
        await asyncio.sleep(60)
        with git_store.LOCK:
            vault.sweep_idle(on_before_wipe=git_store.forget_repo)


@asynccontextmanager
async def lifespan(app: FastAPI):
    git_store.repo(config.WORKSPACE_DIR)  # create/open the shared workspace repo (note bases + unencrypted projects)
    git_store.ensure_baseline_commit(config.WORKSPACE_DIR)  # see its docstring — a one-time bootstrap for a pre-existing workspace
    config.ensure_default_templates()  # seed workspace/templates/ once — see its docstring
    index.rebuild_all()  # the index is a cache — always rebuilt fresh from the files at startup
    sweep_task = asyncio.create_task(_idle_sweep_loop())
    _migrate_personal_project_statuses()
    migrated = _migrate_projects_to_research()
    asyncio.get_running_loop().run_in_executor(None, _backfill_archeion_mirrors)
    for slug in migrated:
        asyncio.get_running_loop().run_in_executor(None, _mirror_project_to_archeion, slug, "praxis", "Adopt the research workflow")
    yield
    sweep_task.cancel()
    with git_store.LOCK:
        vault.lock_all(on_before_wipe=git_store.forget_repo)  # don't leave any project decrypted on disk across a restart


app = FastAPI(title="praxis.md", lifespan=lifespan)

# Dev-only default — override with a real secret via PRAXIS_SESSION_SECRET
# before this ever runs anywhere but a single developer's machine; it's
# what signs the session cookie.
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.SESSION_SECRET,
    same_site="lax",
)


@app.exception_handler(vault.ProjectLocked)
def _project_locked_handler(request: Request, exc: vault.ProjectLocked):
    return JSONResponse(status_code=423, content={"locked": True, "slug": exc.slug, "detail": str(exc)})


class _RevalidatedStaticFiles(StaticFiles):
    """No Cache-Control at all lets a browser reuse app.js/style.css on its
    own guess after a deploy, while index.html comes down fresh — the page
    then runs new markup against old code. `no-cache` still caches, but
    checks the ETag first (a 304 when nothing changed)."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


for _area in (people, auth, templates, me, scope_admin):
    app.include_router(_area.router)

for _kind, _prefix in (("project", "/api/projects/{slug}"), ("kb", "/api/knowledge-bases/{slug}")):
    for _area in (scope_items, scope_folders, scope_submodules, scope_attachments, scope_reading, scope_highlights, scope_events):
        app.include_router(_area.router(_kind), prefix=_prefix)

app.mount("/", _RevalidatedStaticFiles(directory=config.APP_DIR / "static", html=True), name="static")
