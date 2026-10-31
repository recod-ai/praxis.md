# 3a. HTTP API: identity, session, templates, Home (`/api/me`), scope administration

Source of truth: `app/main.py` (≈3389 lines), `app/config.py`, `app/state_db.py`, `app/vault.py`,
`app/archeion_mirror.py`, `app/git_store.py`, `app/events.py`, `app/permissions.py`.
All `file:line` references are to the current tree. Where `docs/design/schema.md` disagrees with
the code, it says so under **[DOC DRIFT]**. Behaviour that looks unintended is marked **[BUG?]**.
Anything we should decide on purpose in the rewrite is marked **[DECIDE]**.

Besides the tests, behaviours marked "(probed)" were confirmed by running the app against a
throwaway workspace.

---

## 0. Cross-cutting conventions

### 0.1 Error envelope
- Every `HTTPException(code, msg)` returns FastAPI's default `{"detail": "<msg>"}`. `HTTPException(404)` with
  no message returns `{"detail": "Not Found"}`. `HTTPException(401)` with no message returns `{"detail": "Unauthorized"}`.
- Pydantic validation failures return **422** with FastAPI's default `{"detail": [ {loc,msg,type,...} ]}`.
  Every route with a body model can return 422, and so can routes with int path params
  (`request_id: int`). A body model with only defaulted fields still needs a JSON body: posting
  nothing to `/api/me/requests/{id}/reject` gives 422 (probed).
- **423 Locked**, from the global handler `main.py:77-79`: any `vault.ProjectLocked` raised anywhere
  (normally from `config.resolve_scope`, `config.py:482-509`) becomes
  `423 {"locked": true, "slug": "<slug>", "detail": "Project '<slug>' is locked."}` (probed).
  The frontend wraps `window.fetch` (`static/app.js:176-190`). When it gets a 423 whose body has
  `locked` and `slug`, it opens the unlock dialog, POSTs `/unlock`, then retries the original
  request once. **Contract:** the 423 body must keep `locked: true` and `slug`.
- Unhandled exceptions return 500. Known paths are listed per route.

### 0.2 Session and cookie (`main.py:63-74`)
- Starlette `SessionMiddleware` (starlette 1.6.0). The cookie is named `session` and signed with
  itsdangerous `TimestampSigner` using `PRAXIS_SESSION_SECRET`, which defaults to `"dev-only-insecure-secret"`.
  Other settings: `SameSite=Lax`, `max_age` 14 days, `path=/`, **not** `Secure` (`https_only=False`), no domain.
  The session is client-side: base64 JSON inside the signed cookie.
- Session payload: `{"user": "<username>"}`. In oidc mode, authlib also keeps its transient OAuth
  state/nonce keys in the same session.
- `get_current_user` (`main.py:226-230`): returns `session["user"]`. If it is missing or **falsy**,
  the response is `401 {"detail":"Not logged in"}`. The session is not checked against any user registry,
  so any string a signed cookie carries counts as the user.

### 0.3 Auth modes (`main.py:1895-1908`)
`PRAXIS_AUTH_MODE` is `"dev"` (the default) or `"oidc"`. In oidc mode, startup needs
`PRAXIS_OIDC_DISCOVERY_URL`, `PRAXIS_OIDC_CLIENT_ID` and `PRAXIS_OIDC_CLIENT_SECRET` (a missing one is a
KeyError at import). It registers authlib with `scope="openid email profile"` and PKCE S256.

### 0.4 Roles and membership model (`config.py:84-85, 292-324, 653-673`)
- `VALID_ROLES = ["admin","editor","guest"]` and `DEFAULT_ROLE = "editor"`.
- Membership lives in `project.yml` / `kb.yml` under `members: {username: role}`.
- **An empty or missing `members` map means OPEN.** Every logged-in user can access the scope, and
  `get_role` returns `"admin"` for everybody (`config.py:306-316`, `661-665`).
- With a non-empty map, `get_role` returns the user's role. A non-member falls back to `"editor"`, but
  that fallback is unreachable through the access dependencies, which 403 non-members first.
- `is_admin`: role is `admin`. `can_edit`: role is `admin` or `editor`. A `guest` is read-only.
- **There is no "owner" role at scope level.** The dependencies are `*_access`, `*_admin` and `*_editor`.
  "Owner" exists only per item (frontmatter `owner:`) and per folder.

### 0.5 Auth dependencies (`main.py:226-275`)
| Dependency | Checks, in order | Errors |
|---|---|---|
| `get_current_user` | session user truthy | 401 "Not logged in" |
| `require_project_access(slug)` | logged in; `slug in config.list_projects()` (any directory under `workspace/projects/`, `config.py:516-519`); members empty **or** user in members | 401; 404 "Project not found"; 403 "'{user}' is not a member of project '{slug}'" |
| `require_project_admin` | access + `config.is_admin` | + 403 "'{user}' is not an admin of project '{slug}'" |
| `require_project_editor` | access + `config.can_edit` | + 403 "'{user}' has guest (read-only) access to project '{slug}'" |
| `require_kb_access(slug)` | same as project, against `list_knowledge_bases()` | 401; 404 "Note base not found"; 403 "'{user}' is not a member of note base '{slug}'" |
| `require_kb_admin` | kb access + `is_kb_admin` | + 403 "'{user}' is not an admin of note base '{slug}'" |
| `require_kb_editor` | kb access + `can_edit_kb` | + 403 "'{user}' has guest (read-only) access to note base '{slug}'" |

Notes:
- The membership check never touches project content, so it works on a **locked encrypted** project.
  Only content access raises 423.
- **Archived projects and note bases are not access-restricted.** Every route works on them, and the
  archived flag is cosmetic plus a Home filter (`config.py:337-344`). Covered by `tests/test_archiving.py:19`.
- A personal project is an ordinary project whose `members` is `{owner: admin}`. Other users get 403.

### 0.6 Side-effect primitives
- **Git commit**: `git_store.commit_all(root, message, author)` (`git_store.py:96-106`). It runs `git add -A`
  on the whole root and commits only if something is staged. Otherwise it returns None and no commit
  is made, so identical rewrites are no-ops. The author is `Actor(full_name or username, "<username>@praxis.local")`.
  Config and profile changes always commit to `WORKSPACE_DIR`. Every mutation runs under the global `git_store.LOCK`.
- **SSE**: `_publish_item_changed(scope_dir, item_id, user)` publishes
  `{"type":"item_changed","id":<id|null>,"by":<user>}` on channel `project:<slug>` or `kb:<slug>`
  (`main.py:318-326`). It is in-process only (`events.py`).
- **Archeion mirror**: best-effort, never raises, and does nothing when the env vars are unset
  (`archeion_mirror.py:51-57, 96-167`).
  - `_mirror_project_to_archeion(slug, user, msg)` copies `tasks/` and `knowledge/` into the mirror clone,
    commits and pushes. It is **skipped when `vault.has_vault(slug)`** (`main.py:329-336`).
  - `_sync_project_collaborators_to_archeion(slug)` sets the mirror repo's read-only collaborators to match
    members with emails. Also skipped for encrypted projects (`main.py:339-344`).
  - KB equivalents use repo name `kb-<slug>` (`main.py:347-359`, `archeion_mirror.py:45-48`).
  - `_sync_submodule_collaborators(scope_dir)` resyncs Forgejo collaborators for every submodule folder.
    It is skipped if the project is locked (`main.py:665-685`).
- **state_db** (`state_db.py`): SQLite at `PRAXIS_STATE_DB`, default `<workspace parent>/state.db`. It is
  outside git, is **not** a cache, and holds the tables `now_items` and `status_requests`.

---

## 1. Identity and session routes

### 1.1 `GET /api/users` (`main.py:1911-1921`)
- **Auth: none.** It powers the dev login picker.
- Response: an array sorted by username. Each entry is `{"username": u, ...profile minus "email"}`.
  Profile keys are whatever `workspace/users/<u>.yml` holds, typically `full_name` and `photo`, and they
  may be `null` or absent.
  `[{"username":"ana"}, {"username":"owen","full_name":"Owen X","photo":"data:image/png;base64,..."}]`
- Known users (`config.list_known_users`, `config.py:715-730`) are the union of all project members,
  all KB members, and every `workspace/users/*.yml` stem. This includes members of encrypted or
  archived scopes.
- **[DOC DRIFT]** schema.md:373 says the list is "built from every project's and note base's
  `members:` list". It also includes profile files, such as OIDC-provisioned accounts.
- Status: 200.

### 1.2 `GET /api/directory` (`main.py:1924-1951`)
- Auth: `get_current_user`, so any logged-in user.
- Behaviour: if `PRAXIS_METROON_URL` or `PRAXIS_INTERNAL_SYNC_SECRET` is unset, it returns `[]`.
  Otherwise it calls `GET {metroon}/internal/directory` with header `X-Internal-Secret` and a 5 s timeout,
  and returns metroon's JSON **verbatim**. The frontend expects name and email entries, but the shape is
  metroon's contract. On an httpx error, a non-2xx response or invalid JSON, it logs a warning and returns `[]`.
- Status: 200 (or 401).

### 1.2b People and names — changes of 2026-10-31

These changes landed after the baseline. They are referenced by function name.

- **`_metroon_directory()`** fetches metroon's `/internal/directory`, now `[{email, name, picture}]`, where `picture` is metroon's public avatar URL or null.
  - The answer is cached for 60 s.
  - When metroon fails, the last good answer is kept.
  - `GET /api/directory` returns this list.
- **`_people()`** returns every known account as `{username, name, photo, email}`.
  - A missing `name` or `photo` is filled from the directory entry with the same email.
  - Then come directory people with no account yet: `username: null`.
- **`GET /api/people`** (logged in) returns `_people()`. It exposes the same emails as `/api/directory` and backs the add-member picker.
- **`GET /api/users`**:
  - unchanged when anonymous;
  - when signed in, it returns `{username, full_name, photo}` with metroon's name and photo filled in, still without email.
- **OIDC callback**: after resolving or provisioning the account, `_fill_profile` copies the userinfo `name` and `picture` into the profile **only where empty**. Commits `Provision <u>`, or `Update <u> profile (from sign-in)` when something changed.
- **Members** (`POST …/members`, project and note base): see §5.7.

### 1.3 `GET /api/auth/config` (`main.py:1954-1965`)
- Auth: none.
- Response: `{"mode": "dev"|"oidc", "metroon_profile_url": "<PRAXIS_METROON_PUBLIC_URL>/profile" | null}`.
  The URL is non-null only in oidc mode with `PRAXIS_METROON_PUBLIC_URL` set.

### 1.4 `GET /api/session` (`main.py:1968-1970`)
- Auth: none. Response: `{"user": "<username>"}` or `{"user": null}`. Status 200 always.

### 1.5 `POST /api/login` (`main.py:1973-1978`)
- Auth: none. Body `LoginRequest {username: str}` (required, `main.py:82-83`).
- In any mode other than `dev`, it returns **404** (`{"detail":"Not Found"}`).
- In dev mode: `session["user"] = username`, response `{"user": username}`, status 200.
- **No validation at all.** The user doesn't need to exist, and the name may contain `/`, `..` or spaces.
  `""` is accepted (200, `{"user":""}`), but every later authenticated call then 401s because the value
  is falsy (probed). Nothing is persisted, and a fresh dev login does not make the user "known" in `/api/users`.
- **[DECIDE]** Validate the username format in the rewrite. See the path-traversal note in §1.9 and §6.4.

### 1.6 `POST /api/logout` (`main.py:1981-1984`)
- Auth: none. It clears the whole session. Response `{"ok": true}`, status 200.
- **It does NOT lock or re-seal open encrypted projects.** Unlocked projects are shared server-wide, not
  per session (`vault.py`).
- **[DOC DRIFT]** The `vault.lock_project` docstring (`vault.py:209`) says "idle timeout, explicit lock, or
  logout", but logout never calls it.

### 1.7 `GET /auth/oidc/login` (`main.py:1987-1992`)
- In non-oidc mode it returns 404. Otherwise it returns authlib's `authorize_redirect` (302 to the IdP)
  with `redirect_uri = url_for("oidc_callback")`, the absolute URL of `/auth/oidc/callback`.

### 1.8 `GET /auth/oidc/callback` (`main.py:1995-2022`)
- In non-oidc mode it returns 404.
- It exchanges the code (`authorize_access_token`), then **explicitly calls the userinfo endpoint**. It does
  not trust ID-token claims, because the IdP leaves email out of the ID token.
- If `email` is missing or `email_verified` is falsy, it redirects (307, the `RedirectResponse` default) to
  `/?auth_error=That%20account%20has%20no%20verified%20email.`. The frontend reads `auth_error` from the
  query string (`static/app.js:244`).
- The username comes from `config.find_username_by_email(email)` (`config.py:840-853`): a case-insensitive,
  trimmed match against `email:` in every known user's profile. The first match in sorted username order wins.
- If no user matches, it **auto-provisions** with `config.provision_user_from_email` (`config.py:766-778`).
  The username base is the email local part, lowercased, with `[^a-z0-9._-]+` collapsed to `-` and
  stripped of `-.`, falling back to `"user"`. It is made unique against known users with suffixes `-2`,
  `-3`, and so on. It writes `workspace/users/<username>.yml` with `email` and commits
  **"Provision {username}"** as that user. The new account belongs to no project or KB.
- Sets `session["user"]` and redirects 307 to `/`.
- Errors: authlib failures (state mismatch, IdP errors) are unhandled and give 500.

### 1.9 `PUT /api/users/me/profile` (`main.py:2025-2035`)
- Auth: `get_current_user`.
- Body `UserProfileRequest {full_name: str|null = null, photo: str|null = null}` (`main.py:126-128`). This is a
  **full replace**: an omitted field becomes null. No validation of photo size or format; the expected
  value is a `data:` URI, and the client caps it at 2 MB.
- In oidc mode it returns 404, because profiles are edited in metroon.
- Effect: `config.set_user_profile` writes `{full_name, photo, email: <existing email preserved>}` to
  `workspace/users/<user>.yml` (`config.py:745-750`) and commits **"Update {user} profile"**.
- Response: `{"username": user, "full_name":..., "photo":..., "email": <existing or null>}`. This route
  **includes email**, unlike `/api/users`.
- **[BUG?] Path traversal.** The file path is `USERS_DIR / f"{username}.yml"` with no sanitization, and dev
  login accepts any username.

### 1.10 `POST /api/internal/profile-sync` (`main.py:2038-2061`)
- Auth: header `X-Internal-Secret` must equal `PRAXIS_INTERNAL_SYNC_SECRET`. If the secret is unset or the
  header doesn't match, it returns **401** (`{"detail":"Unauthorized"}`). No session is needed.
- Body `ProfileSyncRequest {email: str, full_name: str|null=null, photo: str|null=null}`.
- If `find_username_by_email` finds no user, it returns `{"synced": false}` (200) and never provisions.
- Otherwise it runs `set_user_profile` (full replace of name and photo, email kept) and commits
  **"Update {username} profile (via metroon)"** authored as that user.
  Response `{"synced": true, "username": "<u>"}`.
- Works in both auth modes.

---

## 2. Templates

`VALID_TEMPLATE_TYPES = ("task","knowledge","investigation","artifact")` (`config.py:49`). Templates live
in `workspace/templates/<type>/<name>.md`. They are seeded once at startup from `<app>/templates/`, and a
seed never overwrites an existing file (`config.py:781-798`).

### 2.1 `GET /api/templates` (`main.py:2067-2069`)
- Auth: **none**.
- Response: `{"task": [...], "knowledge": [...], "investigation": [...], "artifact": [...]}`. Each value is a
  sorted list of filenames **including `.md`**, for example `{"task":["engineering.md","research_question.md"], ...}`.

### 2.2 `GET /api/templates/{item_type}/{name}` (`main.py:2072-2080`)
- Auth: `get_current_user`.
- `name` is used raw, as listed, `.md` included, with no sanitization (`config.py:821-825`).
- 404 "No such template type: '<t>'" for a bad type. 404 "Template not found" if the file is missing.
- Response: `{"type": t, "name": name, "body": "<markdown>"}`.
- Edge case: `name = ".."` resolves to an existing directory, so `read_text` raises and the response is
  a 500. Starlette path params can't contain `/`, which limits traversal.

### 2.3 `PUT /api/templates/{item_type}/{name}` (`main.py:2083-2099`)
- Auth: `get_current_user`. Any logged-in user can create or overwrite **global** templates; there is no
  admin concept.
- Body `TemplateRequest {body: str}`.
- 404 for a bad type.
- Name sanitizing (`config.py:801-807`): `[^\w.-]` becomes `-`, a `.md` suffix is stripped and then
  re-added, and an empty result becomes `untitled.md`. Creating and overwriting are the same operation.
- Commits **"Save template {type}/{saved_name}"**.
- Response: `{"type": t, "name": "<sanitized>.md"}`.

---

## 3. `/api/me/*`: Home, Now and status requests

**Item dict shape.** The responses below embed "item dicts". These are index rows: the full frontmatter
plus `path`, `title`, `excerpt` and `folder` (`index.py:52-59`). Their keys are specified in [3b §3.1](03b-api-content.md#31-item-list-entry-shape-index_item_data-indexpy54);
the most relevant here are `id`, `type`, `kind`, `status`, `owner`, `assigned_to`, `parent`, `priority`,
`due_date` and `title`.

### 3.1 `GET /api/me/tasks` (`main.py:2102-2129`)
- Auth: `get_current_user`.
- For each project, in sorted slug order, it **skips** archived projects (`is_project_archived`), projects
  where the user isn't a member (open projects are included), and **locked** encrypted projects
  (ProjectLocked is swallowed, never a 423).
- **Personal projects are included.** Not checked: kind or research workflow. Every `type == "task"` item
  counts, investigations and artifacts included.
- Task filter: `user in assigned_to`, and the task's status is not in its kind's archived statuses
  (`_task_archived`, `main.py:2229-2230`). **Ownership alone doesn't qualify**; the user must be in `assigned_to`.
- Response: `[{"project": slug, "name": "<display name>", "tasks": [item, ...]}]`. Projects with no matching
  tasks are omitted. Task order is index order, which is unspecified.
- Tests: `tests/test_archiving.py:19` (archived project dropped), `:45` (unarchive brings it back).

### 3.2 `GET /api/me/to-close` (`main.py:2132-2162`)
- Auth: `get_current_user`.
- Covers research projects only (`workflow: research`). It skips archived, non-member and locked projects.
- An investigation qualifies when all of these hold:
  - `type == task`, `kind == investigation`, and `owner == user` (here it is owner, not assignee);
  - its status is not the **last** investigation status;
  - it has at least one child with `parent == inv.id`, `type == task` and `kind == task`;
  - **all** of those children are in the last task status.
- Response: `[{"project", "name", "tasks": [ {...investigation item, "tasks_done": <n children>} ]}]`.
  Note the key is `tasks`, even though the entries are investigations.
- Test: `tests/test_research_workflow.py:111`.

### 3.3 `GET /api/me/personal-project` (`main.py:2165-2174`)
- Auth: `get_current_user`.
- **This is the only creator of personal projects (lazy, on first use).** `config.ensure_personal_project`
  (`config.py:575-597`):
  - The slug is `personal-<username>`.
  - If no project directory with that slug exists, it creates `tasks/` and `knowledge/` and a `project.yml`
    with `{name:"Personal tasks", icon:"person", members:{user: admin}, personal:true, statuses:["todo","done"]}`.
  - There is **no `workflow` key**, so personal projects never get research-migrated
    (`config.py:195`, test `tests/test_research_workflow.py:159`).
  - It then commits **"Ensure personal project for {user}"**, which is a no-op when it already exists.
- Response: `{"slug": "personal-<u>", "name": "<display name>"}`.
- Personal projects are hidden from `GET /api/projects` (§4.2). They can't be archived, can't add or remove
  members, and can't toggle the research workflow (400s, §5). They **can** be renamed, re-iconed, have their
  statuses edited, and be encrypted (no guard).
- **[BUG?] Slug collision.** A regular project named e.g. "Personal Bob" gets slug `personal-bob`. If it
  exists before bob first calls this route, `ensure_personal_project("bob")` returns that **regular**
  project. It isn't `personal`, so bob isn't a member and gets 403s.
  **[DECIDE]** Reserve the `personal-` prefix, or store the personal flag elsewhere.
- **[BUG?]** A username containing `/` produces a nested directory. `list_projects` only sees the top
  segment, so the "exists" check never matches and the config gets rewritten on every call.

### 3.4 Now (private focus list)
Storage: table `now_items(username, project, task_id, position, started_at)` with PK
`(username, project, task_id)` (`state_db.py:35-42`). Limits: `NOW_SOFT_LIMIT=3`, which is advisory and
only drives a UI warning, and `NOW_HARD_LIMIT=20` (`state_db.py:26-27`).

Visibility helper `_project_visible(slug, user)` (`main.py:2207-2213`): the project exists, is **not
encrypted**, and is open or the user is a member.

**Now view** (`_now_view`, `main.py:2233-2251`) is applied on every read, with lazy cleanup:
- If the project no longer exists, the row is **deleted**.
- If the project isn't visible (membership lost, or encrypted), the row is **hidden but kept**, and it
  reappears if access returns.
- If the task is gone, or is no longer `type == task`, the row is **deleted**.
- Otherwise the entry is
  `{"project", "project_name", "task": item, "status_color": <#hex or null>, "archived": bool, "started_at": iso8601-utc}`.
  `status_color` is null when the task's status isn't a known status of the project, and `archived` is
  true when the task's status is one of its kind's archived statuses.
- Archived projects' tasks still show up in Now.

#### `GET /api/me/now` (`main.py:2254-2257`)
- Auth: `get_current_user`. Response:
  `{"items": [nowView...], "soft_limit": 3, "hard_limit": 20}`.
- Order is `position ASC, started_at ASC`.

#### `POST /api/me/now` (`main.py:2260-2272`)
- Auth: `get_current_user`. Body `NowAddRequest {project: str, task_id: str}`.
- Checks, in order:
  1. If `vault.has_vault(project)`: 400 "Encrypted projects can't be used in Now." This runs before the
     membership check, so it reveals to non-members that the project exists and is encrypted.
  2. If the project isn't visible: 404 "Project not found".
  3. If the task isn't found, or isn't `type == task` (looked up in the index under `project_dir(slug)`):
     404 "Task not found".
  4. `state_db.now_add` is **idempotent**: an existing row is returned unchanged with the same
     `started_at`, even when the list is full. A new row gets position `max+1`. If the user already has
     at least 20 rows, the call fails with **409** "Now can hold at most 20 tasks — take something out first."
- Any visible task can be added, whether or not it's assigned to the user, archived, or of a particular kind.
- Response: same as GET (the full list). Status 200.
- Tests: `tests/test_now_and_requests.py:47` (any visible task, privacy, delete), `:57` (idempotent, order,
  409 cap), `:73` (deleted task dropped), `:81` (404 unknown task and unknown project).

#### `PUT /api/me/now/order` (`main.py:2275-2278`)
- Auth: `get_current_user`. Body `NowOrderRequest {items: [{project, task_id}]}`.
- `state_db.now_reorder` (`state_db.py:134-147`): entries listed in the body go first, in body order. Entries
  that don't exist are ignored, and unmentioned entries keep their relative order after the listed ones.
  Positions are renumbered from 0. Never errors except 422. Response: same as GET.

#### `DELETE /api/me/now/{project}/{task_id}` (`main.py:2281-2284`)
- Auth: `get_current_user`. Deletes the row if present. Never 404s. Response: same as GET.

### 3.5 Status-change requests
Storage: table `status_requests(id AUTOINCREMENT, project, task_id, requester, from_status, to_status,
note, state['pending'|'rejected'], decision_note, created_at)` (`state_db.py:44-58`). A unique partial
index enforces **one pending request per (project, task_id, requester)**. Notes are stripped and
truncated to 200 chars (`NOTE_MAX`).

**Principles.** The header is only ever written by the task owner; accepting a request goes through the
normal header path. A request is visible **only** to its requester and the task's current owner, never
to a project admin. The owner is re-read from the task every time, so a transferred task takes its
requests with it.

**Request view** (`_request_view`, `main.py:2287-2322`) returns `(view, stale)`. Stale rows are **deleted**
when read.
- The project is gone: **stale**.
- The project is encrypted: hidden, not stale.
- The task is gone, is no longer a task, or `to_status` is not in the task kind's status list: **stale**.
- For pending rows only:
  - the task already has status `to_status`: **stale**;
  - the requester is no longer in `assigned_to`, or the requester is now the owner: **stale**.
- The viewing user can't see the project: hidden, not stale.
- Otherwise the view is:

```json
{"id": 7, "project": "lab", "project_name": "Lab", "task": {...item},
 "requester": "ana", "owner": "owen", "from_status": "backlog", "to_status": "review",
 "to_status_color": "#fdedc4", "status_color": "#e0e1f9", "note": "please",
 "state": "pending", "decision_note": "", "created_at": "2026-10-26T12:00:00+00:00"}
```

**Aggregate** (`_requests_for`, `main.py:2325-2347`): this builds the response returned by every request route.
- It iterates all pending rows (`created_at ASC`) and then the user's own rows (`created_at DESC`),
  de-duplicated by id.
- `sent` holds the rows where `requester == user`, in any state.
- `received` holds the rows where the state is pending, the user is **not** the requester, and the
  task's current owner is the user.
- `attention = len(received) + count(sent where state == "rejected")`. This drives the nav badge.
- Response: `{"received": [view], "sent": [view], "attention": int}`.
- Order quirk: `sent` lists the pending ones first, oldest first, then the rejected ones, newest first.

#### `GET /api/me/requests` (`main.py:2350-2352`)
- Auth: `get_current_user`. Response: the aggregate. Side effect: stale rows are deleted.
- Tests: `tests/test_now_and_requests.py:99` (visibility), `:155` (stale when the owner moves the task
  anyway), `:163` (a transferred owner receives it).

#### `POST /api/projects/{slug}/items/{item_id}/status-requests` (`main.py:2355-2371`)
- Auth: `require_project_access`. Members of any role, **guests included**, may request.
- Body `StatusChangeRequest {to_status: str, note: str = ""}`.
- Checks, in order:
  1. `has_vault(slug)`: 400 "Status requests aren't available in encrypted projects."
  2. The task is missing or not `type == task`: 404 "Task not found".
  3. The user is the task's owner: 400 "You own this task — change its status directly."
  4. The user isn't in `assigned_to`: 403 "Only people assigned to this task can ask for a status change."
  5. `to_status` isn't in the task kind's status list (`kind_in_project`): 400 "Unknown status: '<s>'".
  6. `to_status` equals the current status: 400 "The task is already in that status."
- Effect: `state_db.request_create` **deletes every earlier row**, pending or rejected, for the same
  (project, task, requester), then inserts a new pending row with `from_status = current status or ""`.
- Not checked: archived project or archived status.
- Response: the requester's aggregate. Status 200.
- No git commit, no SSE event, no mirror.
- Tests: `tests/test_now_and_requests.py:89` (owner 400, unassigned 403, unknown 400, same 400, ok 200),
  `:145` (a new request replaces the old one).

#### `POST /api/me/requests/{request_id}/accept` (`main.py:2388-2412`)
- Auth: `get_current_user`. `request_id: int`; a non-integer gives 422.
- `_own_request_or_404(as_owner=True)` (`main.py:2374-2385`) returns 404 "Request not found" if the row is
  missing, the task is missing, the user isn't the task's current owner, or the project isn't visible to the
  user. The same message is used for every case, so the response doesn't reveal whether the request exists.
  The requester can't accept their own request (404).
- If the state isn't pending: 409 "This request was already answered."
- If `to_status` is no longer in the task kind's status list: the row is **deleted**, then 409 "That status
  no longer exists."
- Effect:
  1. Calls `_save_header` with a header rebuilt from the task, changing only the status. It keeps tags,
     parent, due_date, priority and assigned_to. The research fields are `None`, which means unchanged.
  2. `_save_header` writes the frontmatter (`updated` = today), reindexes, and commits
     **"Update {task_id} header"** to the project's git root as the owner. If the commit happens, it
     publishes SSE `item_changed`.
  3. Then the archeion mirror (`"Update {task_id} header"`), then the row is deleted.
- `_save_header` can also raise:
  - 404 if the item isn't on disk;
  - 403 if the user isn't the owner (shouldn't happen);
  - 400 if the parent is missing or not a task (`_check_parent_is_task`, `main.py:1501-1511`);
  - 400 for an invalid stored priority.
- Not re-checked at accept time: whether the requester is still assigned, or whether the task already has
  that status. Those only matter on read.
- Response: the owner's aggregate.
- Tests: `tests/test_now_and_requests.py:113` (status applied, request gone from both lists), `:99` (a third
  party and the requester get 404), `tests/test_priority.py:56` (priority kept).

#### `POST /api/me/requests/{request_id}/reject` (`main.py:2415-2421`)
- Auth: `get_current_user`. Body `RequestDecision {note: str = ""}`. A body is required; with none it's 422.
- Same owner-only 404 rule as accept. 409 if the request isn't pending.
- Effect: sets `state = 'rejected'` and `decision_note` (stripped, at most 200 chars). The row stays so the
  requester can see the rejection.
- Response: the owner's aggregate.
- Test: `tests/test_now_and_requests.py:132`.

#### `DELETE /api/me/requests/{request_id}` (`main.py:2424-2429`)
- Auth: `get_current_user`. **Only the requester** can delete, to cancel a pending request or dismiss a
  rejected one. Anyone else gets 404, the owner included.
- Response: the aggregate. Test: `tests/test_now_and_requests.py:132` (the owner's DELETE returns 404).

### 3.6 Hidden state_db hooks from other routes
- `PUT /api/projects/{slug}/statuses` remaps or drops requests (§5.4).
- `POST /api/projects/{slug}/encrypt` runs `state_db.drop_project(slug)`, which deletes **all** Now rows and
  requests for that project (`state_db.py:210-214`).

---

## 4. Creating and listing projects and note bases

### 4.1 `POST /api/projects` (`main.py:2432-2441`)
- Auth: `get_current_user`. Any logged-in user can create a project.
- Body `NewScopeRequest {name: str, icon: str|null = null}` (`main.py:161-167`). The client never supplies the slug.
- 400 "Name can't be empty." when the trimmed name is empty.
- Slug (`config.py:528-539`): the name is lowercased, runs of `[^a-z0-9]` become `-`, and the result is
  trimmed of `-`. If nothing is left the slug is `"untitled"`.
  - Non-ASCII letters are dropped, so "Ação" becomes `a-o`.
  - A collision with an existing project directory adds a suffix: `-2`, `-3`, and so on.
  - Project and KB slugs are separate namespaces.
- Creates `projects/<slug>/tasks/`, `knowledge/` and `project.yml` with
  `{name: <trimmed name>, icon: icon or "folder", members: {creator: admin}, workflow: "research"}`.
  **New projects start with the research workflow ON** (test `tests/test_research_workflow.py:168`).
- Commits **"Create project {slug}"**, then the archeion mirror sync ("Create project {slug}") and the
  collaborator sync.
- Response: `{"slug", "name", "icon"}`. Status 200, not 201.
- `icon` is a free string with no server-side validation; the client picks from `SCOPE_ICONS`.

### 4.2 `GET /api/projects` (`main.py:2444-2461`)
- Auth: `get_current_user`.
- Lists all project directories in sorted order. It **excludes personal projects** (the user's own included)
  and projects that have members where the user isn't one. Open projects are included for everyone.
  **Archived and encrypted projects are included.**
- Entry: `{"slug", "name", "icon", "members": [usernames], "archived": bool, "research": bool}`.
  `members` is a **list of names**, not a role map, and an empty list means open. There is no `encrypted` flag.

### 4.3 `POST /api/knowledge-bases` (`main.py:2464-2473`)
- Same contract as 4.1 with these differences:
  - `kb.yml` holds `{name, icon: icon or "menu_book", members: {creator: admin}}`. There is no workflow.
  - The directory is `knowledge-bases/<slug>/knowledge/`.
  - The commit is "Create note base {slug}".
  - The mirror and collaborator sync use repo `kb-<slug>`. KBs can't be encrypted, so they are always mirrored.
- Response `{"slug", "name", "icon"}`.

### 4.4 `GET /api/knowledge-bases` (`main.py:2476-2490`)
- Entry: `{"slug", "name", "icon", "members": [usernames], "archived": bool}`. Same membership filter as
  projects; there are no personal KBs.

---

## 5. Project-scoped settings

### 5.1 `GET /api/projects/{slug}/config` (`main.py:2496-2519`)
- Auth: `require_project_access`. It does **not** need the project unlocked, and returns 200 on a locked
  encrypted project (probed).
- Response:

```json
{"name": "Lab", "icon": "folder",
 "statuses": ["backlog","in_progress","done"],
 "status_colors": {"backlog":"#e4e1ff", "...": "..."},
 "archived_statuses": [],
 "research": true,
 "kinds": {"investigation": {"statuses": [...], "archived_statuses": [...]},
           "task": {...}, "artifact": {...}},
 "personal": false,
 "members": {"owen":"admin","ana":"editor"},
 "role": "admin",
 "archived": false}
```

- `statuses` and `archived_statuses` are the plain task list.
- `status_colors` covers every status of every kind, fully resolved. An explicit override wins; otherwise the
  colour is `DEFAULT_STATUS_COLOR_PALETTE[index_in_its_kind_list % 6]`, using the first kind that contains the
  name (`config.py:157-164, 269-276`).
- `kinds` is `null` unless the project uses the research workflow (test `tests/test_research_workflow.py:122`).
- `members` is the role map, and `{}` means open. `role` is the caller's role, and is `"admin"` for everyone
  in an open project.
- Default status lists (`config.py:42-63, 144-154`):
  - plain project: `proposal, backlog, ready, in_progress, review, done`;
  - research project, task kind: `backlog, in_progress, done`;
  - research project, investigation kind: `proposal, in_progress, outcome, done`;
  - research project, artifact kind: `drafting, polishing, internal_review, submitted`;
  - personal project: `todo, done`.
  An explicit `statuses:` in `project.yml` overrides the task list; `kind_statuses.<kind>` overrides the
  others in research mode.
- **[DOC DRIFT]** schema.md "Status" (line ~913) only documents the six-status default. New projects are
  research projects, whose task default is three statuses.

### 5.2 `PUT /api/projects/{slug}/statuses/{status}/color` (`main.py:2522-2534`)
- Auth: `require_project_admin`. Body `StatusColorRequest {color: str}`.
- `config.set_status_color` (`config.py:279-289`):
  - 400 "Unknown status: '<s>'" if the status isn't in `all_statuses` (any kind);
  - 400 "Invalid color: '<c>' (expected #rrggbb)" unless the colour matches `#[0-9a-fA-F]{6}`.
  - The colour is stored lowercased in `status_colors`.
- Commits **"Set {slug}'s {status} color"**. No SSE event, no mirror. Doesn't need the project unlocked.
- Response: `{"status_colors": {all statuses: resolved hex}}`.

### 5.3 `PUT /api/projects/{slug}/statuses` (`main.py:2585-2591`, logic in `_apply_statuses` `main.py:2537-2582`)
- Auth: `require_project_admin`.
- Body `StatusesRequest {statuses: [StatusEntry], kind: "investigation"|"task"|"artifact" = "task"}`, where
  `StatusEntry {name: str, original: str|null, color: str|null, archived: bool=false}` (`main.py:136-145`).
  This is a **full list replace**, and list order is board order. `original` is the name before this edit,
  which is how a rename is distinguished from a remove plus an add.
- A non-`task` kind on a non-research project gives 400 "Only a project with the research workflow has
  investigation/artifact statuses."
- Validation (`config.normalize_statuses`, `config.py:212-239`), every failure a 400:
  - the list must not be empty;
  - at most 20 entries (`MAX_STATUSES`);
  - each trimmed name must match `^\w[\w .\-]{0,29}$` (1-30 chars);
  - names must be unique case-insensitively;
  - each colour is the given one, else the previous override for that name, else the palette entry by
    position, and must match `#rrggbb`;
  - at least one status must stay non-archived.
- Needs content (`_list_items`), so a **locked** encrypted project gives 423.
- Task migration:
  - The mapping is built from each entry's `(original or name).strip()` that exists in the old list of
    **that kind**: original maps to the new name.
  - For every task of that kind (`kind_in_project`), a status found in the mapping moves to the mapped name.
    A status **not** in the mapping makes the whole call fail with **409** "{n} task(s) are still in
    '<status>' — move them to another status before removing it." Nothing is written in that case.
  - Statuses that existed in the old list but now have no tasks can be dropped freely.
- Writes:
  - `config.set_statuses` writes `statuses`, or `kind_statuses.<kind>` in research mode for a non-task kind.
  - It merges `status_colors`, which are shared by name across kinds.
  - It rebuilds `archived_statuses`: other kinds' archived entries are kept, and the key is dropped when empty.
- Then `state_db.requests_remap_statuses(slug, mapping)` (`state_db.py:193-207`): a request whose `to_status`
  is not in the mapping is **deleted**. The others get `to_status` and `from_status` relabelled; a
  `from_status` that isn't in the mapping is left as is.
  - **[BUG?] (probed)** The mapping only covers the edited kind. In a research project, saving one kind's
    list deletes every pending request that targets a different kind's status. For example, editing
    "artifact" statuses deletes a pending request to move an investigation to "outcome".
- Moved tasks get their frontmatter `status` rewritten (`updated` is not touched) and reindexed.
- Commits **"Update {slug} statuses"** to the workspace repo and, for an unlocked encrypted project, also to
  its inner repo.
- Publishes SSE `item_changed` with `id: null`, always, even without a commit.
- Then the archeion mirror ("Update statuses"); the mirror only covers `tasks/` and `knowledge/`.
- Response: the full `GET .../config` body.
- Tests: `tests/test_now_and_requests.py:171` (a rename relabels pending requests, a removal drops them),
  `tests/test_research_workflow.py:98` (per-kind editing).

### 5.4 `PUT /api/projects/{slug}/workflow` (`main.py:2594-2603`)
- Auth: `require_project_admin`. Body `WorkflowRequest {research: bool}`.
- 400 "Personal projects don't use the research workflow." for a personal project.
- Needs content, so a locked project gives 423 (probed).
- `config.set_research_workflow` (`config.py:174-186`):
  - **Enabling** sets `workflow: research`. If there is no explicit `statuses:` and the task statuses in use
    (any kind) aren't a subset of `{backlog, in_progress, done}`, it first writes the old implicit default
    list explicitly: the six statuses, or `todo, done` for a personal project. This keeps every task's
    column. Test `tests/test_research_workflow.py:85`.
  - **Disabling** sets `workflow: none`, never removing the key, so the startup migration never re-runs
    (test `tests/test_research_workflow.py:132`).
  - Existing `kind:` fields and `kind_statuses` stay on disk but are ignored while the workflow is off.
  - Enabling doesn't validate existing tasks; orphan tasks stay valid until their kind or parent changes.
- Commits **"Enable|Disable research workflow in {slug}"**, publishes SSE `item_changed` with `id: null`.
  No mirror.
- Response: the full config body.

**Startup and unlock research migration** (`main.py:2621-2658`). A project whose `project.yml` has no
`workflow` key and isn't personal gets migrated once:
- every `type: task` without `kind` becomes `kind: investigation`;
- `kind_statuses.investigation` takes the old status list, and `statuses` becomes the research task default;
- it commits "Move {slug} to the research workflow: existing tasks become investigations" as `praxis`.

Sealed projects are skipped at startup and migrated on the next unlock. Migrated slugs are mirrored with
"Adopt the research workflow". Test `tests/test_research_workflow.py:132`.

### 5.5 `PUT /api/projects/{slug}/config` (`main.py:2661-2668`)
- Auth: `require_project_admin`. Body `ProjectConfigRequest {name: str, icon: str}`, both required.
- 400 "Name can't be empty." for a blank trimmed name. The icon is unvalidated and may even be `""`;
  an empty icon falls back to `"folder"` on read.
- Sets `name` (trimmed) and `icon`, then commits **"Update {slug} settings"**. The slug never changes.
  Allowed on personal projects. No SSE event, no mirror (the mirror repo's description keeps the old name).
- Response: `{"name": "<trimmed>", "icon": "<as sent>"}`.

### 5.6 `POST /api/projects/{slug}/archive` (`main.py:2671-2679`)
- Auth: `require_project_admin`. Body `ArchiveRequest {archived: bool}`.
- 400 "This is a personal project — it can't be archived." for a personal project.
- Sets `archived: true`, or removes the key when false. Commits **"Archive {slug}"** or **"Unarchive {slug}"**.
  Idempotent: a repeat is a no-op commit.
- Response: the full config body, with `archived` updated.
- Effects of being archived:
  - it appears in `GET /api/projects` with `archived: true`, and the frontend shows it in the "Archived" section;
  - it is excluded from `/api/me/tasks` and `/api/me/to-close`;
  - nothing else changes: access, editing, Now and requests all keep working.
- Tests: `tests/test_archiving.py:19`, `:45`, `:56` (an editor gets 403), `:69` (a personal project gets 400).

### 5.6b `DELETE /api/projects/{slug}` (`project_delete`, `_delete_project`)
*Added 2026-10-31, after the baseline; tests in `tests/test_scope_deletion.py`.*
- Auth: `require_project_admin`. Body `DeleteScopeRequest {confirm: str}`, the project's current **name**. A DELETE with a JSON body; the client sends it with `fetch`.
- Errors:
  - 400 "This is a personal project — it can't be deleted." for a personal project;
  - 400 "Type the name exactly ({name}) to confirm." when `confirm.strip() != name.strip()`;
  - 403 for a non-admin;
  - 404 for an unknown slug.
  - It never returns 423: a locked encrypted project is deleted without unlocking.
- Effects, under the git lock:
  1. If the vault is open, its scratch index rows are removed and the scratch copy is wiped without resealing (`vault.discard_project`).
  2. Every registered submodule folder is unlinked (`git_store.remove_submodule`).
  3. The index rows are removed (`index.remove_scope`) and `projects/<slug>/` is deleted.
  4. Commit **"Delete project {slug}"** to the workspace repo.
  5. `state_db.drop_project(slug)` deletes all Now rows and status requests.
- After the lock:
  - SSE `{"type":"scope_deleted","by":<user>}` on `project:<slug>`;
  - for an unencrypted project, `archeion_mirror.sync_collaborators(slug, name, [])`, which removes every collaborator from the mirror repo (the repo itself is kept).
- Response: `{"slug": "<slug>"}`, status 200.

### 5.7 `POST /api/projects/{slug}/members` (`main.py:2682-2702`)
> **Changed 2026-10-31.**
> - The body is `MemberRequest {username?: str, role, email?: str}`, and `_member_username` decides who is added:
>   - an `email` finds the account linked to it, or provisions one named from metroon; an email without `@` is a 400;
>   - otherwise `username` must be an existing account or match `^[a-z0-9][a-z0-9._-]{0,63}$` (400 otherwise); none given is a 400.
> - An existing account's email is never rewritten.
> - The commit is `Add <resolved username> to <slug>`.
> - The response adds `username`: `{"members": {...}, "username": "<resolved>"}`.
>
> The baseline description below (email linking, unvalidated username) no longer applies.
- Auth: `require_project_admin`.
- Body `MemberRequest {username: str, role: str = "editor", email: str|null = null}` (`main.py:86-89`).
- Checks:
  - 400 "This is a personal project — nobody else can be added to it." for a personal project;
  - 400 "Invalid role: '<r>' (must be one of ['admin', 'editor', 'guest'])".
- This is an **upsert**: adding an existing member changes their role, and this is also how roles are
  edited. `username` isn't validated; empty strings and unknown users are accepted.
- **Lock-out guard:** if the project was open (no members) and the acting user isn't in the resulting
  map, the acting user is added as `admin`. Doc: schema.md "Adding the first member…".
  Edge cases not guarded:
  - On an open project, adding **yourself** as `guest` leaves the project with no admin.
  - An admin can demote themselves or the last admin.
- If `email` is given, `config.link_user_email` writes `email` (trimmed, lowercased) into
  `workspace/users/<username>.yml`, keeping the other profile fields.
  - There's no check that another user already has that email; `find_username_by_email` takes the first
    match alphabetically.
  - **[BUG?] Path traversal:** the username is unsanitized in the file path, so an admin of any project can
    write a YAML file anywhere a `../` path reaches, e.g. `../projects/x/project`.
- Commits **"Add {username} to {slug}"**, then the archeion collaborator sync (skipped if encrypted) and
  the submodule collaborator sync (skipped if locked).
- Response: `{"members": {username: role, ...}}`.

### 5.8 `DELETE /api/projects/{slug}/members/{username}` (`main.py:2705-2714`)
- Auth: `require_project_admin`.
- 400 "This is a personal project — its only member can't be removed." for a personal project.
- Removes the username if present. A missing username is a 200 no-op.
- Commits **"Remove {username} from {slug}"**, then the same two syncs as adding.
- Response: `{"members": {...remaining}}`.
- **Guards that don't exist:**
  - An admin can remove themselves, or the last admin.
  - **[BUG?] (probed)** Removing the **last member** writes `members: {}`, which makes the project **open to
    every logged-in user, each acting as admin**. The previous members lose nothing, but everyone else
    gains full access.
  - **[DECIDE]** Refuse removing or demoting the last admin, and never let membership become empty implicitly.
- Removal doesn't touch items: the removed user stays as `owner` or `assigned_to` on tasks. Their Now
  entries and requests become hidden, and pending requests from them go stale only once they're no longer
  assigned.

### 5.9 Encryption

The unlocked state is **process-global**, not per session: one decrypted scratch copy is shared by every
member (`vault.py:75, 99-113`). Content access bumps an idle clock, and a sweep every 60 s re-seals
projects idle longer than `PRAXIS_PROJECT_IDLE_TIMEOUT` (default 1800 s) (`main.py:37-45`). Shutdown
re-seals everything (`main.py:59-61`).

#### `GET /api/projects/{slug}/lock-status` (`main.py:2721-2723`)
- Auth: `require_project_access`, so any member.
- Response: `{"encrypted": bool, "open": bool}`. `encrypted` means `vault.enc` exists. `open` means the
  project is in the unlock registry, and is always false for plain projects.

#### `POST /api/projects/{slug}/encrypt` (`main.py:2726-2743`)
- Auth: `require_project_admin`.
- 409 "This project is already encrypted." if `vault.enc` already exists.
- Effects, under the git lock:
  1. `git init` a standalone repo inside `projects/<slug>/` that excludes `project.yml`, `vault.enc` and
     `.seal-staging-*`, then a baseline commit "Initial import" by `system`.
  2. Generate the secret, `secrets.token_urlsafe(24)`, and a 16-byte salt.
  3. Move `tasks/`, `knowledge/` and `.git` into a staging directory, tar them uncompressed, and encrypt with
     AES-256-GCM using a key derived by scrypt (n=2^14, r=8, p=1). The file is `nonce(12) || ciphertext`,
     written atomically to `vault.enc`. Then remove the plaintext (`vault.py:148-177`).
  4. Write `vault_salt` (hex) into `project.yml`.
  5. Forget the cached repo, rebuild the index for the scope (now empty), and
     **`state_db.drop_project(slug)`** (all Now rows and requests for the project).
  6. Commit **"Encrypt project {slug}"** to the workspace repo. This records the plaintext deletion, but
     **the plaintext stays in workspace git history**.
- After encrypting, the project is **sealed** (not open): content routes return 423 until someone unlocks.
- Response: `{"secret": "<token>"}`. It is shown exactly once and never stored server-side.
- Not done: the archeion mirror keeps whatever was last pushed (nothing deletes it); later syncs are just
  skipped. Personal projects can be encrypted, since there is no guard.
- **[DOC DRIFT]** schema.md:1060-1061 says the server stores "a salt and a hash to check a re-entered one
  against". Only the salt is stored, and a wrong secret is detected by the AES-GCM tag failing.
- **[DOC DRIFT]** schema.md mentions "Rotating a project's password", but no route exists, nor any decrypt
  or un-encrypt route.

#### `POST /api/projects/{slug}/unlock` (`main.py:2746-2758`)
- Auth: `require_project_access`. **Any member, guests included, can unlock.**
- Body `UnlockRequest {secret: str}`.
- 400 "This project isn't encrypted." when there's no `vault.enc`.
- 401 "Wrong project password." when the GCM tag fails. This is the same status code as "not logged in";
  the frontend shows `detail`.
- **If the project is already open, it returns 200 without checking the secret at all** (probed;
  `vault.py:180-187`).
- Effects: decrypt into `/dev/shm/praxis/<random hex>` (mode 0700; fallback `$TMP/praxis-scratch`), register
  it with the secret held in memory for re-sealing, open the inner repo, rebuild the index for the scratch
  directory, and run the research migration if the project still needs it.
- A missing `vault_salt` raises an unhandled ValueError, giving 500.
- Response: `{"ok": true}`.

#### `POST /api/projects/{slug}/lock` (`main.py:2761-2765`)
- Auth: `require_project_admin`. This is asymmetric: any member can unlock, but only an admin can lock.
- `vault.lock_project` re-tars the current scratch state, including new inner-repo commits, into `vault.enc`
  under the same secret and salt, then wipes the scratch directory and drops the cached repo.
- It's a **no-op** returning 200 if the project isn't open, or isn't encrypted at all (probed).
- Response: `{"ok": true}`.
- No SSE event. Other clients find out through 423 on their next request.

---

## 6. Note-base-scoped settings (`main.py:3040-3104`)

### 6.1 `GET /api/knowledge-bases/{slug}/config` (`main.py:3046-3054`)
- Auth: `require_kb_access`. Response:
  `{"name", "icon", "members": {user: role}, "role": "<caller's role>", "archived": bool}`.
  There are no `statuses`, `personal` or `research` keys.

### 6.2 `PUT /api/knowledge-bases/{slug}/config` (`main.py:3057-3064`)
- Auth: `require_kb_admin`. Body `KbConfigRequest {name: str, icon: str}`.
- 400 when the name is blank.
- Commits "Update {slug} settings". Response `{"name", "icon"}`.

### 6.3 `POST /api/knowledge-bases/{slug}/archive` (`main.py:3067-3073`)
- Auth: `require_kb_admin`. Body `{archived: bool}`. There is no personal check, since personal KBs don't exist.
- Commits "Archive {slug}" or "Unarchive {slug}". Response: the KB config body.
- Test: `tests/test_archiving.py:77`.

### 6.3b `DELETE /api/knowledge-bases/{slug}` (`kb_delete`, `_delete_kb`)
*Added 2026-10-31.*
- Same contract as §5.6b for a note base:
  - `require_kb_admin`; body `{confirm: <name>}` (400 on mismatch);
  - unlinks submodule folders, removes the index rows and `knowledge-bases/<slug>/`;
  - commits **"Delete note base {slug}"**;
  - publishes `scope_deleted` on `kb:<slug>`;
  - empties the collaborators of mirror repo `kb-<slug>`.
- There is no personal or encryption case.
- Response `{"slug"}`.

### 6.4 `POST /api/knowledge-bases/{slug}/members` (`main.py:3076-3092`)
- Same contract as §5.7, using `kb.yml`. Differences:
  - there is no personal check;
  - collaborator sync goes to `kb-<slug>` and is never skipped (no encryption);
  - submodule sync uses `kb_dir`.
- Same open-project lock-out guard, upsert semantics, email linking and path-traversal caveat.
  Commits "Add {username} to {slug}".
- Response `{"members": {...}}`.

### 6.5 `DELETE /api/knowledge-bases/{slug}/members/{username}` (`main.py:3095-3104`)
- Same as §5.8 without the personal check. **Removing the last member opens the note base to everyone
  as admin.** Commits "Remove {username} from {slug}". Response `{"members": {...}}`.

---

## 7. Summary of git commit messages (this document)

All of these commit to `WORKSPACE_DIR`. The exception is the inner repo for an unlocked encrypted
project, which applies to the statuses commit and the unlock migration.

| Route | Commit message | Author |
|---|---|---|
| oidc callback (new user) | `Provision {username}` | the new user |
| PUT /api/users/me/profile | `Update {user} profile` | user |
| POST /api/internal/profile-sync | `Update {username} profile (via metroon)` | that user |
| PUT /api/templates/{t}/{n} | `Save template {t}/{saved_name}` | user |
| GET /api/me/personal-project | `Ensure personal project for {user}` | user (only when it was created) |
| accept request | `Update {task_id} header` (project git root) | owner |
| POST /api/projects | `Create project {slug}` | user |
| POST /api/knowledge-bases | `Create note base {slug}` | user |
| PUT statuses/{s}/color | `Set {slug}'s {status} color` | admin |
| PUT statuses | `Update {slug} statuses` (workspace + inner repo if encrypted) | admin |
| PUT workflow | `Enable research workflow in {slug}` / `Disable …` | admin |
| PUT config (project/kb) | `Update {slug} settings` | admin |
| POST archive (project/kb) | `Archive {slug}` / `Unarchive {slug}` | admin |
| POST members (project/kb) | `Add {username} to {slug}` | admin |
| DELETE members (project/kb) | `Remove {username} from {slug}` | admin |
| POST encrypt | inner repo `Initial import` (system), then workspace `Encrypt project {slug}` | admin |
| DELETE project / kb | `Delete project {slug}` / `Delete note base {slug}` | admin |
| unlock / startup migration | `Move {slug} to the research workflow: existing tasks become investigations` | `praxis` |

**SSE in this document:**
- `PUT statuses`: `item_changed` with `id: null`.
- `PUT workflow`: `item_changed` with `id: null`.
- Request accept: `item_changed` with the task id, emitted by `_save_header` only if a commit happened.
- DELETE project / kb: `scope_deleted` `{type, by}`, always.

Nothing else here publishes, including member changes, config, archive, encrypt and lock.

**Archeion calls in this document:**
- Project create: sync + collaborators.
- KB create: sync + collaborators.
- Statuses: sync.
- Request accept: sync.
- Members add/remove (project/kb): collaborators + submodule collaborators.
- DELETE project / kb: collaborators emptied (repo kept).

Not mirrored: config, archive, workflow, encrypt, unlock, lock.

---

## 8. Open questions and inconsistencies (for the rewrite)
1. **Removing the last member, or the last admin, silently makes the scope open-to-all-as-admin.** There is
   also no guard against demoting the last admin (§5.7, §5.8, §6.5).
2. **Editing one research kind's statuses drops pending requests that target other kinds' statuses**
   (`state_db.requests_remap_statuses` gets a mapping for one kind only; probed) (§5.3).
3. **Personal-project slug collision**: a regular project named "Personal X" takes over
   `personal-x` (§3.3).
4. **Unvalidated usernames** (dev login, member add, profile) are used in file paths (`users/<u>.yml`,
   `projects/personal-<u>`). That allows path traversal, and an empty username "logs in" but then 401s (§1.5, §5.7).
5. **Unlock skips the secret check when the project is already open.** Any member, guests included,
   can unlock, but only admins can lock (§5.9).
6. **Encrypting leaves plaintext in the workspace git history and the stale archeion mirror** (§5.9).
7. `POST /api/me/now` returns 400 for an encrypted project **before** checking membership, which reveals
   that it exists.
8. **401 means both "not logged in" and "wrong project password"** (`/unlock`).
9. **Doc drift:**
   - `/api/users` source;
   - default status list (new projects are research projects);
   - "salt and a hash";
   - password rotation;
   - the `vault.lock_project` docstring says logout locks;
   - schema.md "Open items" says there's no remote/push, but the archeion mirror exists.
10. There is no scope-level "owner" role. Scope roles are admin, editor and guest.
11. `GET /api/templates` is unauthenticated, while `GET /api/templates/{t}/{n}` requires login, which is
    inconsistent. `PUT` lets any logged-in user overwrite global templates.
12. `POST` create routes return 200, not 201. Status codes for create and delete should be decided on
    purpose if the new version changes them, because the frontend checks `res.ok`.
