# Restructuring the code into modules

Status: backend done (steps 1–6), frontend next. Updated 2026-12-27. Part of [roadmap.md](../roadmap.md) (Phase 2).

Goal: no file holds unrelated concerns, and each piece of logic exists once. Behavior and URLs do not change;
the old client keeps working against every intermediate commit.

## Where we are

| File | Lines | What is in it |
|---|---|---|
| `app/main.py` | 3,553 | App setup, 30 request models, auth dependencies, ~120 helper functions for items, folders, attachments, submodules, PDF reading and highlights, auth/OIDC, and 137 routes |
| `app/config.py` | 853 | Env settings, project config, KB config, statuses, members, users and profiles, templates, folder and attachment indexes |
| `static/app.js` | 6,294 | Everything in the browser: 264 functions, 349 top-level variables, 30 sections |
| `static/style.css` | 1,659 | Tokens, layout and every component |

Two findings shape the plan:

1. **Every scope route exists twice.** About 70 routes are copied once for projects (`/api/projects/{slug}/…`)
   and once for note bases (`/api/knowledge-bases/{slug}/…`). The helpers below them already take a
   `scope_dir`, so the copies differ only in the auth dependency and the archeion mirror call. The same split
   repeats in `config.py`: `get_role` / `get_kb_role`, `set_member_role` / `set_kb_member_role`, and so on.
2. **The browser code has no inline handlers** (`onclick=` etc.) in `index.html` or in generated markup, so it
   can move to ES modules without touching the HTML beyond the `<script>` tag.

## Target layout: backend

```
app/
  main.py               app creation, lifespan, middleware, router mounting (~100 lines)
  settings.py           every PRAXIS_* variable, read once, after .env is loaded (fixes C7)
  scope.py              Scope = (kind: "project" | "kb", slug, dir); one place that knows the two kinds
  api/
    deps.py             current user; scope access, editor and admin dependencies for both kinds
    auth.py             session, dev login, OIDC login/callback, logout
    people.py           /api/users, /api/people, /api/directory, profile, profile-sync
    templates.py        /api/templates…
    me.py               my tasks, to-close, personal project, Now, status requests
    scopes.py           create/list/config/archive/delete, statuses, workflow, members, encryption
    items.py            ┐
    folders.py          │
    attachments.py      │ each a router *factory*: written once, mounted under
    reading.py          │ /api/projects/{slug} and /api/knowledge-bases/{slug}
    highlights.py       │
    submodules.py       │
    events.py           ┘
  domain/               today's main.py helpers, moved, not rewritten
    items.py  folders.py  attachments.py  reading.py  highlights.py
    submodules.py  requests.py  permissions.py
  store/                today's storage.py, git_store.py, index.py, state_db.py, vault.py
  settings_store/       today's config.py, split: scopes.py, statuses.py, members.py, users.py,
                        templates.py, folders.py (folder.yml, attachment and submodule indexes)
  integrations/         archeion_mirror.py, forgejo.py, metroon.py (directory and profile client)
  bib.py                unchanged
```

The router factory, sketched:

```python
def items_router(kind: ScopeKind) -> APIRouter:
    r = APIRouter()

    @r.post("/items")
    def create(req: CreateRequest, scope: Scope = Depends(scope_editor(kind))):
        result = items.create(scope, req, owner=scope.user)
        mirror(scope, f"Create {result['id']}")
        return result
    ...
    return r

app.include_router(items_router("project"), prefix="/api/projects/{slug}")
app.include_router(items_router("kb"), prefix="/api/knowledge-bases/{slug}")
```

Rules: `api/` holds HTTP only (parse, authorize, call, shape the answer). `domain/` never imports FastAPI
except `HTTPException`, until a later step replaces those with domain errors. No module above ~600 lines.

## Target layout: frontend

ES modules loaded natively (`<script type="module" src="js/main.js">`). **No bundler, no build step**: the
server keeps serving static files. CodeMirror, marked and KaTeX stay as CDN globals.

```
static/
  index.html
  js/
    main.js                 boot: session, nav, first view
    core/   api.js          fetch wrapper (unlock-and-retry, errors to toast)
            state.js        the shared state now in ~349 top-level variables, as one exported object
            events.js       SSE and presence
            render.js       markdown → safe HTML; the single place S8's sanitizer lives
            dom.js          toast, dialog helpers, escaping
    ui/     theme.js  sidebar.js  avatars.js  person-picker.js  user-picker-dialog.js
    views/  home.js  board.js (list and kanban)  notes.js  settings.js  now.js  requests.js
    editor/ editor.js  autosave.js  header-panel.js  research-fields.js  history.js
            export-pdf.js  pickers.js  templates.js  new-item.js
    reader/ reader.js  reference-form.js  reading-notes.js  pdf-view.js  find.js
            highlights.js  selection-popover.js  rename.js
    folders/ settings.js  drag-drop.js  submodules.js  submodule-editor.js
    sketch/  (Phase 5 of the roadmap: handwriting lands here, not in a big file)
  css/
    tokens.css  base.css  layout.css
    components/ buttons.css dialogs.css cards.css forms.css avatars.css …
    views/      board.css notes.css reader.css editor.css settings.css
```

The 30 `// ---` sections of `app.js` map almost one to one onto these files.

## Order of work

Each step is one commit, keeps the full test suite green and does not change behavior.

### Progress

| Step | State | Commit |
|---|---|---|
| 1. Route snapshot | done (reads the OpenAPI schema) | `15d8515`, `8555876` |
| 2. Browser smoke test | done (`PRAXIS_E2E=1`) | `15d8515` |
| 3. `settings.py` | done, fixes C7 | `a709b12` |
| 4. `scopes.py` | done | `c75d4dc` |
| 5. Helpers to `domain/`, models to `models.py` | done | `87b37ae` |
| 6. Routers in `api/` | done; 88 duplicated routes became 44 written once | `8555876`, `3a0f43e` |
| 7. Split `config.py`, `store/`, `integrations/` | deferred, see below | — |
| 8. `app.js` as an ES module | done; strict mode needed no change (scope analysis found no implicit globals, no top-level `this`) | this commit |
| 9–12. Frontend modules and CSS | next | — |

Result on the backend: `main.py` went from 3,553 to 96 lines; the largest module is now `config.py`
(661 lines), then `bib.py` (615). Two C6 mirror gaps closed as a side effect.

Step 7 is deferred: `config.py` is now cohesive (paths, project-only settings, folder and attachment
indexes, users, templates) and close to the size limit, and moving `storage`, `git_store`, `index`,
`state_db`, `vault` and the integrations into packages would touch most imports and the tests' monkeypatches
for little gain. Revisit when Phase 6 (data model) changes those modules anyway.

Names kept from `main.py` still start with `_` (`_create_item`, …). Dropping the prefix is a later cosmetic
pass, once nothing else is moving.

**Safety nets first (0.5 session)**
1. Route snapshot test: the set of (method, path) pairs in `app.routes` is written to
   `tests/routes.snapshot` and compared on every run. Any refactor that drops or renames a route fails.
2. Browser smoke test (Playwright, against a temporary workspace): log in, open a project, create a task,
   edit and save it, change its status, open Notes, upload an image, open a PDF in the reader. It runs
   before and after every frontend step.

**Backend (3–4 sessions)**
3. `settings.py`: all env reading moves there and runs first. Fixes C7.
4. `scope.py` and the unified config functions (`get_role(scope, user)` instead of `get_role` + `get_kb_role`).
   The old names stay as thin wrappers until nothing calls them, then go.
5. Move helpers from `main.py` into `domain/` modules, one area per commit (items, folders, attachments,
   reading, highlights, submodules, requests). Pure moves with imports fixed.
6. Routers: non-scope areas first (auth, people, templates, me), then the scope factories. This removes the
   ~70 duplicated routes. The route snapshot must not change.
7. Split `config.py` into `settings_store/`; move `storage`, `git_store`, `index`, `state_db`, `vault` into
   `store/` and the integrations into `integrations/`.

**Frontend (3–4 sessions)**
8. Load `app.js` as a module, unchanged except for what strict mode requires. Smoke test.
9. Extract leaves first: `core/api.js`, `core/dom.js`, `core/state.js`, `ui/avatars.js`, `ui/theme.js`.
10. Extract views, then the editor, then the reader and the folders/submodules code. Each extraction is a
    move plus explicit imports and exports.
11. `main.js` is all that is left of `app.js`.

**CSS (1 session)**
12. Split `style.css` along the same lines; `index.html` links the files in order (tokens, base, layout,
    components, views). Screenshots at 1440 px and 820 px before and after must match.

## Why this order relative to the roadmap

- Security fixes (roadmap Phase 1) come first because they are small and urgent, and their tests
  (`tests/test_contract_phase1.py`) also protect this refactor.
- The restructuring comes before project groups, visual work and handwriting, so those land in small
  modules instead of growing `main.py` and `app.js` further.
- S8 (sanitizing rendered markdown) can be done in Phase 1 in place; step 10 then moves it into
  `core/render.js`, where every rendering path goes through it.

## Out of scope here

Data model changes from spec/07 (ids, `sub` identity, URL state, backups). They are easier after this
restructuring, but they change behavior and are planned separately.
