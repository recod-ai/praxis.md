# 5. External dependencies and deployment

Scope: praxis.md as of 2026-10-26. Paths are relative to `/home/marcos/Documents/Apps/praxis.md` unless prefixed with `agorae/` (`/home/marcos/Documents/Apps/agorae`) or `metroon/` (`/home/marcos/Documents/Apps/metroon`). Every claim has a `file:line` reference. Secret values are never reproduced here.

---

## 0. Overview

| # | Integration | Direction | Sync/async | When down |
|---|---|---|---|---|
| 1 | metroon OIDC login | browser -> metroon -> praxis callback; praxis -> metroon (token + userinfo) | sync, in the request | Login fails (authlib raises, so the user gets a 500 on `/auth/oidc/callback`) |
| 2 | metroon `/internal/directory` | praxis -> metroon | sync, in the request, 5 s timeout | "Add member" autocomplete is empty; a warning is logged |
| 3 | metroon -> praxis `/api/internal/profile-sync` | metroon -> praxis | sync, from metroon's side | metroon logs the failure; name and photo in praxis go stale |
| 4 | archeion read-only mirror (Forgejo) | praxis -> Forgejo (REST + git push) | **sync inside the request handler** after the commit; at startup it runs in an executor thread | Silent: an error is printed and the save still succeeds |
| 5 | archeion submodule folders (Forgejo) | praxis <-> Forgejo (REST + git fetch/push) | sync, in the request | Listing shows `sync_error` plus the stale checkout; writes fail with 502/409 |
| 6 | Bibliographic lookup (Crossref, arXiv, Semantic Scholar, OpenAlex) | praxis -> public APIs | sync, in the request (one or more blocking calls, 15 s timeout each) | 404 "No match found…" |
| 7 | CDN (jsDelivr, Google Fonts, agorae launcher) | browser -> CDN | page load / lazy import | Editor, markdown, math or PDF reader broken; PDF reader falls back to an "open in new tab" link |
| 8 | Local: git binary, SQLite (index + state), RAM scratch for vaults | in-process | sync | Hard failure |

There is no message queue, no cron job and no systemd timer, in either repo, for praxis. The only background work is in-process (see §9).

## 1. OIDC login via metroon

- **Mode switch**: `PRAXIS_AUTH_MODE` (default `"dev"`) (`app/main.py:1895`). In `oidc` mode authlib registers client `oidc` with `server_metadata_url=PRAXIS_OIDC_DISCOVERY_URL`, `client_id=PRAXIS_OIDC_CLIENT_ID` and `client_secret=PRAXIS_OIDC_CLIENT_SECRET`. These are read with `os.environ[...]`, so a missing variable crashes startup (`app/main.py:1898-1908`).
- **Scopes and PKCE**: `scope="openid email profile"`, `code_challenge_method=S256` (`app/main.py:1907`).
- **Flow**:
  1. The login dialog shows a plain link, `<a id="login-oidc-btn" href="/auth/oidc/login">` (`static/index.html:27`), only when the mode is oidc (`static/app.js:249-254`).
  2. `GET /auth/oidc/login` redirects to the provider with `redirect_uri = url_for("oidc_callback")` (`app/main.py:1987-1992`). The URL has to be https. That works because uvicorn runs with `--proxy-headers --forwarded-allow-ips=*` (`Dockerfile:24-31`).
  3. `GET /auth/oidc/callback` exchanges the code, then **explicitly calls the userinfo endpoint**, because email is not in the ID token (`app/main.py:1995-2006`).
  4. It requires `email` and `email_verified`. Otherwise it redirects to `/?auth_error=<msg>` (`app/main.py:2007-2009`). The client shows this in the login dialog and strips it from the URL with `history.replaceState` (`static/app.js:244-247, 286-289`).
  5. It maps email to username with `config.find_username_by_email`. With no match it **auto-provisions** an account with `config.provision_user_from_email`, plus a git commit "Provision {username}" (`app/main.py:2010-2020`).
  6. It sets `session["user"]=username` and redirects to `/` (`app/main.py:2021-2022`).
- **Registered redirect URI** (on metroon's side): `https://praxis.{{ matrix_domain }}/auth/oidc/callback`, client_id `praxis` (`agorae/inventory/host_vars/boule.agorae.dedyn.io/vars.yml:1704-1707`).
- **Session**: Starlette `SessionMiddleware`, a signed cookie. The secret is `PRAXIS_SESSION_SECRET` (default `"dev-only-insecure-secret"`) and `same_site="lax"` (`app/main.py:68-74`). Other settings are library defaults: cookie name `session`, 14-day max-age, not `https_only`. There is no server-side session store and no token refresh. The OIDC tokens are discarded after the userinfo call.
- **Dev mode**: `POST /api/login {username}` sets the session on trust alone, with no password. It returns 404 in oidc mode (`app/main.py:1973-1978`). `GET /api/users` is unauthenticated and powers the login datalist (`app/main.py:1911-1921`).
- **Other auth endpoints**: `GET /api/session` returns `{user}` (`app/main.py:1968-1970`). `POST /api/logout` clears the session (`app/main.py:1981-1984`). The client then reloads the page (`static/app.js:292-296`). Logout does **not** hit the OIDC end-session endpoint.
- **`GET /api/auth/config`** returns `{mode, metroon_profile_url}`. `metroon_profile_url` is `PRAXIS_METROON_PUBLIC_URL + "/profile"` in oidc mode (`app/main.py:1954-1965`). In oidc mode, profile edits through `PUT /api/users/me/profile` are 404 (`app/main.py:2025-2034`). The deploy playbook also uses this endpoint as its health probe (`agorae/roles/praxis/tasks/main.yml:139-146`).
- **Failure**: no try/except exists around `authorize_access_token` or `userinfo`. If metroon is unreachable, the callback raises and returns 500. If discovery is unreachable at login time, `/auth/oidc/login` returns 500 as well.

## 2. metroon directory (praxis -> metroon)

- `GET /api/directory` (authenticated) calls `GET {PRAXIS_METROON_URL}/internal/directory` with header `X-Internal-Secret: PRAXIS_INTERNAL_SYNC_SECRET` and `timeout=5` (`app/main.py:1924-1951`).
- The response is `[{email, name|null}]`: metroon's allowlist plus its admin (`metroon/src/server.js:1020-1026`).
- If either variable is unset, it returns `[]` without making the call. On an HTTP or JSON error it returns `[]` and logs a warning (`app/main.py:1936-1951`).
- The client caches the result in `memberDirectory` for the "Add member" combobox (`static/app.js:2499-2518`).
- In deployment, `praxis_metroon_url: "http://metroon:4000"` goes over the docker network (`agorae/inventory/host_vars/.../vars.yml:1951`).

## 3. Profile sync (metroon -> praxis)

- `POST /api/internal/profile-sync`, body `{email, full_name?, photo?}`, where `photo` is a `data:` URI (`app/main.py:2037-2041`). The header `x-internal-secret` must equal `PRAXIS_INTERNAL_SYNC_SECRET`. If the secret is empty or does not match, the response is 401 (`app/main.py:2050-2054`).
- It never creates users. With an unknown email it returns `{synced:false}`. Otherwise it sets the profile, commits "Update {u} profile (via metroon)", and returns `{synced:true, username}` (`app/main.py:2055-2063`).
- Caller: `metroon/src/praxis-sync.js:10-23` posts to `${PRAXIS_URL}/api/internal/profile-sync`, with no timeout and no retry. It logs on failure. It is called from `metroon/src/server.js:958` when a profile is saved. Deployment sets `metroon_praxis_url: "http://praxis:8000"` (`agorae/.../vars.yml:1940`).
- The same shared secret is used in both directions (`agorae/roles/praxis/defaults/main.yml:34-42`).

## 4. archeion read-only mirror (`app/archeion_mirror.py`)

- **Purpose**: each project (unless encrypted) and each note base gets its own private repo in org `PRAXIS_ARCHEION_ORG`. Each mirror push copies the current `tasks/` and `knowledge/` trees and makes a new commit against the mirror's own history. It does **not** replicate praxis's internal git history (`app/archeion_mirror.py:1-25`). Note-base repos are named `kb-{slug}` (`app/archeion_mirror.py:45-48`). Project repos are named `{slug}`.
- **Config**: `PRAXIS_ARCHEION_URL`, `_ORG`, `_BOT_USERNAME`, `_BOT_PASSWORD`, `_ADMIN_USERNAME`, `_ADMIN_PASSWORD` and `_MIRRORS_DIR` (default `/data/archeion-mirrors`) (`app/archeion_mirror.py:36-42`). Mirroring is active only if URL, org and the bot credentials are all set (`:51-52`). Collaborator sync additionally needs the admin credentials (`:55-56`).
- **HTTP client**: `forgejo.api()` calls `httpx.request(method, f"{base}/api/v1{path}", auth=(user, pwd), timeout=10)`. Basic auth, **no retries** (`app/forgejo.py:12-13`). Git auth is a credentialed URL, `scheme://user:pass@host/{org}/{repo}.git` (`app/forgejo.py:16-19`).
- **sync_project(slug, name, content_dir, acting_user, message)** (`app/archeion_mirror.py:96-125`):
  1. `GET /repos/{org}/{slug}`. If that is not 200, it calls `POST /orgs/{org}/repos` with `{name, description:"praxis.md — {name} (read-only mirror; edit in praxis.md itself)", private:true, auto_init:true}` (`:71-85`).
  2. Clone into `MIRRORS_DIR/{slug}` if not already there. Credentials end up in that clone's `origin` config (`:88-93`).
  3. Delete and re-copy `tasks/` and `knowledge/`, ignoring `.git` (`:105-113`).
  4. `git add -A`. If anything changed, commit as author `{acting_user} <{acting_user}@praxis.local>` with the given message and run `git push origin HEAD:main` (`:114-123`).
  5. Any `GitCommandError`, `HTTPError` or `OSError` is printed and swallowed (`:124-125`).
- **sync_collaborators(slug, name, members, get_email)** (`app/archeion_mirror.py:128-167`): this uses the **admin** credentials. It maps each member to a Forgejo login by taking the local-part of their email in lowercase (`app/forgejo.py:22-23`). It then calls `GET /repos/{org}/{slug}/collaborators`, `PUT .../collaborators/{login}` with `{"permission":"read"}` for each missing login, and `DELETE` for each extra one. The bot is excluded. Each call is independent and best-effort.
- **Trigger points**:
  - After practically every project mutation, through `_mirror_project_to_archeion(slug, user, msg)`. Examples: save, header, create, delete, rename, move, folder create/delete/rename/settings, attachments, reading notes, highlights, status edits and status-request accept (`app/main.py:2410-3028`; list from grep on `_mirror_project_to_archeion`). The same applies to note bases through `_mirror_kb_to_archeion` (`app/main.py:3120-3353`).
  - Encrypted projects are skipped (`app/main.py:329-336`).
  - On member add or remove, collaborators are resynced (`app/main.py:2701-2702, 2715-2716`, and the KB equivalent at `3093-3094`).
- **It runs synchronously after the response body is computed.** In the route functions, `_mirror_*` is called after the work and before `return` (e.g. `app/main.py:2985-2989`). The client's save request therefore waits for the GitHub-style round trips: up to 10 s per API call, plus clone and push time.
- **The mirror call takes no lock.** Concurrent saves can run `sync_project` on the same mirror clone in parallel.
- **Startup backfill**: `_backfill_archeion_mirrors` runs in the default executor. For every unencrypted project and every note base it does a mirror push ("Sync mirror", author `praxis`) and a collaborator sync (`app/main.py:362-375, 56`). Projects migrated at startup also get "Adopt the research workflow" mirror pushes (`app/main.py:57-58`).
- **Inconsistency**: the project-scope "convert folder to submodule" route does **not** call the mirror (`app/main.py:2808-2810`). The KB route does (`app/main.py:3155`).
- **Bootstrap**: the `praxis` org, the `developers` team and the bot account are created by hand, out of band (`agorae/roles/praxis/defaults/main.yml:60-79`).

## 5. archeion submodule folders (`app/submodules.py`)

- **Purpose**: a knowledge folder becomes a real git submodule backed by a writable repo in org `PRAXIS_SUBMODULES_ORG`. Students clone and push it with their own Forgejo accounts (`app/submodules.py:1-20`).
- **Config**:
  - `PRAXIS_SUBMODULES_ORG` (`:36`).
  - `PRAXIS_SUBMODULES_PUBLIC_URL`, the browser- and student-facing Forgejo URL (`:43`).
  - `PRAXIS_SUBMODULES_SSH_PORT`, default `22` (`:47`).
  - `PRAXIS_SUBMODULES_SYNC_SECONDS`, the fetch throttle, default 15 (`:50`).
  - It reuses `PRAXIS_ARCHEION_URL` (internal) and the `PRAXIS_ARCHEION_ADMIN_*` credentials (`:34`).
  - When anything is unset, every action raises `SubmoduleError` with an explicit message (`:57-67`). Collaborator sync instead no-ops silently (`:230-231`).
- **Remote calls**:
  - **create_submodule_repo** (`:93-149`):
    - `GET /repos/{org}/{name}`. If missing, `POST /orgs/{org}/repos {name, description, private:true, auto_init:false, default_branch:"main"}`.
    - If the repo is empty, it seeds one empty commit by a git push, with 30 s subprocess timeouts and `GIT_TERMINAL_PROMPT=0` (`:74-90`).
    - It then calls `POST /repos/{org}/{name}/branch_protections {branch_name, enable_push:true}`. This blocks force-push and branch deletion.
    - It returns an admin-credentialed clone URL.
  - **sync_checkout(checkout, repo, force)** (`:185-215`):
    - Always does `GET /repos/{org}/{name}` to find the default branch.
    - Then, unless throttled (15 s per repo, in process memory), runs `git fetch <credentialed-url> <branch>` and `git reset --hard FETCH_HEAD`.
    - Credentials go on the command line only. They are scrubbed from error messages.
  - **commit_changes** (`:306-349`) is the only write path:
    - A forced sync, then a mutate step, `add -A`, and a commit authored as `{user} <{user}@praxis.local>` (environment variables at `:315-319`).
    - It pushes `HEAD:refs/heads/{branch}`.
    - A rejected push resets to `HEAD~1` and raises `SubmoduleConflict` (`:341-347`).
  - **sync_collaborators(repo, member_roles, get_email)** (`:218-256`): admin and editor members get `permission:"write"`, everyone else `"read"`, and stale collaborators are removed. It is triggered on conversion and on any member change (`app/main.py:665-685, 752`).
- **Save protocol** (`app/submodules.py:359-391`): `base_version` is git's blob SHA of the file bytes (`:282-285`). A stale base triggers a three-way merge from the repo's own history, with the same 409 payload shape as an item save (see [06-client-and-navigation.md §9](06-client-and-navigation.md#9-client-save-protocol)).
- **What the user sees** (`app/main.py:870-960`):
  - Listing: if Forgejo is unreachable, `sync_error` is set and the last checkout is still shown (`:870-910`).
  - Opening a `.md` file: a best-effort sync, then serve. The `X-Content-Version` header carries the blob SHA (`:916-941`).
  - Writes: `SubmoduleConflict` becomes 409 with the payload, `SubmoduleInvalid` becomes 400, other `SubmoduleError` becomes 502 (`:944-960`).
  - Conversion failures are 400 with the message (`:722-725`).
- **Not supported** in encrypted projects (`app/main.py:696-702`).
- **Clone URLs shown to users**: https `{PUBLIC_URL}/{org}/{repo}.git` (`app/submodules.py:152-157`). ssh is `git@host:path` on port 22, otherwise `ssh://git@host:{port}/path` (`:160-171`). Deployment uses port `2222` (`agorae/.../vars.yml:1971`).

## 6. Bibliographic lookup (`app/bib.py`)

- **Purpose**: given a PDF attachment, extract hints from its first page (DOI, arXiv id, title guess; `app/bib.py:43`) and look up a reference. The result is formatted in Google Scholar's BibTeX and APA style.
- **Trigger**: `POST .../attachments/{filename}/reading/lookup {query?}` (`app/main.py:2895`, `3237`) calls `_lookup_reference`. This runs outside the git lock and synchronously in the request thread (`app/main.py:1322-1330`). The client shows "Searching Crossref, arXiv, Semantic Scholar, OpenAlex…" while it waits (`static/app.js:3976-3991`).
- **HTTP client**: one `httpx.Client` per lookup, with `User-Agent: "praxis.md bibliographic lookup (https://github.com/recod-ai/praxis.md)"`, `timeout=15` and `follow_redirects=True` (`app/bib.py:32-33, 347`). It sends no API keys.
- **Retries**: `_get` retries **only on HTTP 429**, at most twice, sleeping 2 s and then 4 s with a blocking `time.sleep`. Any other non-200 status or any transport error returns `None`, and that source is skipped (`app/bib.py:124-136`).
- **Endpoints**:
  - Crossref by DOI: `GET https://api.crossref.org/works/{doi}` (`:161-163`).
  - Crossref by title: `GET https://api.crossref.org/works?query.bibliographic=…&rows=5` (`:166-167`).
  - arXiv by id: `GET https://export.arxiv.org/api/query?id_list=…`, Atom XML (`:193-194`).
  - arXiv by title: `…?search_query=ti:w1 AND ti:w2…&max_results=5` (`:203-205`).
  - Semantic Scholar: `GET https://api.semanticscholar.org/graph/v1/paper/ARXIV:{id}?fields=…` and `…/paper/search/match?query=…&fields=…` (`:240-246`).
  - OpenAlex: `GET https://api.openalex.org/works?filter=title.search:…&per-page=5` (`:256-257`).
- **Order** (`app/bib.py:331-406`):
  1. A DOI goes to Crossref.
  2. An arXiv id goes to arXiv, then Semantic Scholar to find the published version, falling back to OpenAlex. Crossref is used for the published DOI.
  3. A title goes to Semantic Scholar, then OpenAlex, then Crossref, then arXiv search.
  - Title matches must reach 0.85 similarity (`:34`). The user's `query` overrides the PDF hints (`:334-345`).
- **Failure**: `None` becomes HTTP 404 "No match found. Try the DOI, the arXiv id or the exact title." (`app/main.py:1326-1327`). The worst-case latency is several sources × (15 s + retry sleeps), all inside one HTTP request.
- **Local only**: `PUT .../reading/bibtex` and `PUT .../reading/reference` parse and format without the network (`app/main.py:1332-1350`).

## 7. Live updates and presence (`app/events.py`)

- An in-process pub/sub, `EventBus`, with one `asyncio.Queue` per subscriber per channel. There is no external broker, so it only works with a single process and a single worker (`app/events.py:1-6, 15-32`).
- **Channels**: `project:{slug}` and `kb:{slug}` (`app/main.py:285-291`).
- **SSE endpoints**: `GET /api/projects/{slug}/events` and `GET /api/knowledge-bases/{slug}/events`, which require scope access (`app/main.py:3037-3039, 3372-3374`). The stream sends `data: {json}\n\n` per event and a `: keep-alive\n\n` comment after 15 s idle. It unsubscribes on disconnect (`app/main.py:303-316`).
- **Event types (the complete list)**:
  - `{"type":"item_changed","id":<item_id|null>,"by":<username>}`. Published only when `commit_all` actually committed (`app/main.py:318-326`). `id` is null for folder-level and other non-item changes (e.g. `app/main.py:475, 560, 625, 756`).
  - `{"type":"presence","item_id":…,"users":[sorted usernames]}`. Published on every heartbeat (`app/events.py:41-49`).
  - `{"type":"scope_deleted","by":<username>}`. Published when the project or note base is deleted (added 2026-10-31).
- **Presence**: `POST .../items/{id}/presence` records a heartbeat, prunes entries older than 20 s (`PRESENCE_TTL`), broadcasts the roster and returns `{users:[others]}` (`app/events.py:11, 38-49`; `app/main.py:3032-3034, 3367-3369`). The roster lives in memory only.

## 8. Local persistence (infrastructure)

- **Workspace git repo**: `PRAXIS_WORKSPACE_DIR`, default `<app>/workspace`. The Dockerfile sets `/data/workspace` (`app/config.py:18`; `Dockerfile:21`). The repo has no remote and nothing pushes it (a grep for push or remote finds only submodule comments in `app/git_store.py:169,182`). The `git` binary is required (`Dockerfile:5-9`).
- **Index cache**: SQLite at `WORKSPACE_DIR/.praxis-index.db`, rebuilt from the files on every startup (`app/index.py:21`; `app/main.py:52`).
- **State DB** (`app/state_db.py`): SQLite at `PRAXIS_STATE_DB`, default `WORKSPACE_DIR.parent/state.db` (`app/state_db.py:24`). It holds `now_items` and `status_requests` and is the **only non-rebuildable store** (`:1-14, 33-59`). `user_version` migrations run up to version 2 (`:66-83`). It uses one shared connection guarded by an `RLock` (`:30, 86-96`). Its limits are Now soft 3 and hard 20, and note length 200 (`:26-28`).
- **Vault** (`app/vault.py`): per-project AES-GCM encryption of a tar of `tasks/`, `knowledge/` and `.git`.
  - Key: scrypt with N=2^14, r=8, p=1. Salt in project.yml. File `vault.enc` is laid out as nonce‖ciphertext (`app/vault.py:41-49, 123-145`).
  - The secret is generated server-side (`token_urlsafe(24)`) and shown once (`:79-83, 148-177`).
  - Unlocked copies live under `PRAXIS_SCRATCH_DIR`, default `/dev/shm/praxis` if that exists, otherwise `$TMP/praxis-scratch`. Each copy gets a random dir name with mode 0700 (`:53-57, 116-120`).
  - The secret is held in process memory while the project is open (`:198-204`).
  - The project is resealed after `PRAXIS_PROJECT_IDLE_TIMEOUT` seconds of inactivity (default 1800, `:51`), on an explicit lock, and on shutdown.
  - A locked project answers 423 `{locked:true, slug, detail}` (`app/main.py:77-79`). The client handles this globally (see [06-client-and-navigation.md §10](06-client-and-navigation.md#10-global-fetch-wrapper-vault-unlock)).
- **Upload limit**: `PRAXIS_MAX_UPLOAD_MB`, default 25 (`app/config.py:105`).
- **Templates**: `WORKSPACE_DIR/templates`, seeded from `<app>/templates` (`app/config.py:25-26`; `app/main.py:51`). The Dockerfile copies `templates/` (`Dockerfile:18`).

## 9. Background work, lifespan, scheduling

`lifespan` (`app/main.py:47-62`):

1. Open or create the workspace repo, plus a baseline commit (`:50-51`).
2. Seed the default templates (`:51`).
3. `index.rebuild_all()` (`:52`).
4. Start the `_idle_sweep_loop` asyncio task. Every 60 s it calls `vault.sweep_idle` under `git_store.LOCK` (`:37-44, 53`).
5. Startup data migrations: `_migrate_personal_project_statuses()` and `_migrate_projects_to_research()` (`:54-55`).
6. Fire and forget into the default thread executor: `_backfill_archeion_mirrors`, plus one mirror push per migrated project (`:56-58`).
7. On shutdown: cancel the sweep and `vault.lock_all()` (`:60-62`).

There are no cron, systemd timers, Celery, RQ or similar. The agorae role defines only the container. Its only handler restarts the container (`agorae/roles/praxis/handlers/main.yml:1-6`). The global lock `git_store.LOCK` is a `threading.Lock` (`app/git_store.py:35`), so the design assumes a **single uvicorn worker** (no `--workers` flag in `Dockerfile:31`).

## 10. Deployment (agorae)

- **Playbook**: `agorae/playbooks/praxis.yml:12-16`. It targets hosts `matrix_servers` with role `praxis`.
- **Build**: the role copies `app static templates pyproject.toml uv.lock Dockerfile` from the sibling checkout `../praxis.md` to `/opt/praxis-app` on the server and builds image `praxis-app:latest` there (`agorae/roles/praxis/tasks/main.yml:53-79`; `defaults/main.yml:19-20`).
- **Image**: base `python:3.12-slim`, installs `git` and `uv`, runs `uv sync --frozen --no-dev` and `uvicorn app.main:app --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=*`. It runs as root (`Dockerfile:1-31`; `tasks/main.yml:36-38`).
- **Pre-flight asserts**: `praxis_session_secret`, `praxis_oidc_client_id` and `praxis_oidc_client_secret` must be non-empty (`tasks/main.yml:2-12`).
- **Container** (`tasks/main.yml:87-134`): name `praxis`, restart `unless-stopped`, network `traefik`.
- **Volumes** (`tasks/main.yml:95-104`):
  - `/praxis/data/workspace` -> `/data/workspace`
  - `/praxis/data/state` -> `/data/state` (the state DB)
  - `/praxis/data/archeion-mirrors` -> `/data/archeion-mirrors`
  - `/etc/timezone` and `/etc/localtime`, read-only
  - Host directories are created with mode 0750 (`:31-44`).
- **Traefik labels** (`tasks/main.yml:126-133`): `Host(praxis.{{matrix_domain}})`, entrypoint `web-secure`, TLS with certResolver `default`, service port 8000. There are no middlewares (no auth or rate limit at the proxy).
- **Health/readiness**: after a restart the role polls `https://{domain}/api/auth/config` for a 200, 30 retries × 2 s (`tasks/main.yml:139-146`). There is no Docker healthcheck.
- **Production values (names only)**:
  - `praxis_metroon_url=http://metroon:4000`
  - `praxis_archeion_url=http://forgejo:3000`
  - `praxis_archeion_org=praxis`
  - `praxis_archeion_bot_username=praxis-bot`
  - admin username = `metroon_forgejo_admin_username`
  - `praxis_submodules_org=praxis-submodules`
  - `praxis_submodules_public_url=https://archeion.{{matrix_domain}}`
  - `praxis_submodules_ssh_port=2222`
  - Source: `agorae/inventory/host_vars/boule.agorae.dedyn.io/vars.yml:1943-1971`.
- **Not set in deployment** (so the defaults apply): `PRAXIS_MAX_UPLOAD_MB`, `PRAXIS_PROJECT_IDLE_TIMEOUT`, `PRAXIS_SCRATCH_DIR` and `PRAXIS_SUBMODULES_SYNC_SECONDS`. Vault scratch therefore lands in the container's `/dev/shm`, which Docker limits to 64 MB by default.
- **Backups**: none for praxis. The agorae forgejo role does create a `praxis-workspace` repo with force-push protection and a push-only token `praxis-backup` "for praxis.md's workspace backup" (`agorae/roles/forgejo/defaults/main.yml:56-59`; `agorae/roles/forgejo/tasks/setup.yml:196-282`). **No praxis code or job ever pushes to it** (see the open questions). The state DB and the vaults are not backed up by anything. The archeion mirror is the only off-box copy of unencrypted content.
- **Launcher**: the root landing site lists praxis at `https://praxis.agorae.dedyn.io` (`agorae/roles/root-landing/files/site/agorae-launcher.js:13`). praxis loads that launcher script (see §12).

## 11. Environment variables (complete list)

`.env` at `<app>/.env` is loaded by `load_dotenv` in `config.py` (`app/config.py:16`).

| Variable | Default | Meaning | Ref |
|---|---|---|---|
| `PRAXIS_WORKSPACE_DIR` | `<app>/workspace` (Dockerfile: `/data/workspace`) | Root of the git-tracked workspace | `app/config.py:18`, `Dockerfile:21` |
| `PRAXIS_STATE_DB` | `WORKSPACE_DIR/../state.db` | Now and requests SQLite DB (non-rebuildable) | `app/state_db.py:24` |
| `PRAXIS_MAX_UPLOAD_MB` | `25` | Upload size cap; also caps submodule file serving | `app/config.py:105`, `app/main.py:932` |
| `PRAXIS_SESSION_SECRET` | `dev-only-insecure-secret` | Signs the session cookie | `app/main.py:72` |
| `PRAXIS_AUTH_MODE` | `dev` | `dev` (pick a username) or `oidc` | `app/main.py:1895` |
| `PRAXIS_OIDC_DISCOVERY_URL` | required in oidc | OIDC discovery document | `app/main.py:1904` |
| `PRAXIS_OIDC_CLIENT_ID` | required in oidc | OIDC client id (`praxis`) | `app/main.py:1905` |
| `PRAXIS_OIDC_CLIENT_SECRET` | required in oidc | OIDC client secret | `app/main.py:1906` |
| `PRAXIS_INTERNAL_SYNC_SECRET` | `""` | Shared secret with metroon (profile-sync in, directory out) | `app/main.py:1935, 2052` |
| `PRAXIS_METROON_URL` | `""` | Internal metroon base URL (directory) | `app/main.py:1934` |
| `PRAXIS_METROON_PUBLIC_URL` | `""` | Public metroon URL, used for the `/profile` link | `app/main.py:1961` |
| `PRAXIS_ARCHEION_URL` | `""` | Internal Forgejo base URL (mirror and submodules API/git) | `app/archeion_mirror.py:36` |
| `PRAXIS_ARCHEION_ORG` | `""` | Mirror org | `app/archeion_mirror.py:37` |
| `PRAXIS_ARCHEION_BOT_USERNAME` / `_PASSWORD` | `""` | Mirror push account (team write) | `app/archeion_mirror.py:38-39` |
| `PRAXIS_ARCHEION_ADMIN_USERNAME` / `_PASSWORD` | `""` | Forgejo admin: collaborators, submodule repos and pushes | `app/archeion_mirror.py:40-41` |
| `PRAXIS_ARCHEION_MIRRORS_DIR` | `/data/archeion-mirrors` | Local clones of mirror repos | `app/archeion_mirror.py:42` |
| `PRAXIS_SUBMODULES_ORG` | `""` | Org for submodule repos | `app/submodules.py:36` |
| `PRAXIS_SUBMODULES_PUBLIC_URL` | `""` | Public Forgejo URL for clone and web links | `app/submodules.py:43` |
| `PRAXIS_SUBMODULES_SSH_PORT` | `22` | SSH port shown in ssh clone URLs | `app/submodules.py:47` |
| `PRAXIS_SUBMODULES_SYNC_SECONDS` | `15` | Throttle between fetches of a submodule checkout | `app/submodules.py:50` |
| `PRAXIS_PROJECT_IDLE_TIMEOUT` | `1800` | Seconds before an unlocked vault is resealed | `app/vault.py:51` |
| `PRAXIS_SCRATCH_DIR` | `/dev/shm/praxis` (or `$TMP/praxis-scratch`) | Where unlocked vaults are decrypted | `app/vault.py:53-57` |
| `GIT_TERMINAL_PROMPT` | forced to `0` for subprocesses | Prevents git from prompting | `app/submodules.py:78, 204, 316` |

On the metroon side: `PRAXIS_URL` and `PRAXIS_INTERNAL_SYNC_SECRET` (`metroon/src/praxis-sync.js:8`; `agorae/roles/metroon/tasks/main.yml:140-141`).

## 12. CDN-loaded frontend libraries

| Library | Version | How it is loaded | Ref |
|---|---|---|---|
| CodeMirror 5 (core CSS, `material-darker` theme) | 5.65.16 | `<link>` jsDelivr | `static/index.html:7-8` |
| CodeMirror 5 core JS, `mode/markdown`, `addon/display/placeholder`, `mode/yaml` | 5.65.16 | `<script>` jsDelivr | `static/index.html:642-645` |
| marked | 12.0.2 | `<script>` jsDelivr | `static/index.html:646` |
| KaTeX (CSS and JS) | 0.16.9 | `<link>` and `<script>` jsDelivr; the CSS is also injected into the print iframe | `static/index.html:12, 647`; `static/app.js:1154` |
| Roboto 400/500/700 and Material Symbols Outlined | (Google Fonts, unversioned) | `<link>` fonts.googleapis.com | `static/index.html:9-11` |
| pdf.js (`pdfjs-dist`): `build/pdf.min.mjs`, `build/pdf.worker.min.mjs`, `web/pdf_viewer.mjs`, `web/pdf_viewer.css` | 4.10.38 | Dynamic `import()` the first time the PDF reader opens; retried on failure | `static/app.js:4328, 4361-4376` |
| agorae launcher | unversioned | `<script defer src="https://agorae.dedyn.io/agorae-launcher.js">` | `static/index.html:649` |

Static files are served by `_RevalidatedStaticFiles` with `Cache-Control: no-cache` and the `html=True` index fallback, mounted at `/` (`app/main.py:3377-3389`). The page has no build step and no SRI hashes.

---

## Open questions and inconsistencies

1. **Backup gap**: agorae provisions a `praxis-workspace` backup repo and a push token (`agorae/roles/forgejo/defaults/main.yml:56-59`), but praxis never pushes it, and there is no cron job. The state DB (`/praxis/data/state`) and the encrypted vaults have no backup at all. Is this an intended responsibility of the rewrite?
2. **The mirror push blocks the request**, with no lock around a shared mirror clone (`app/main.py:2985-2989`; `app/archeion_mirror.py:96-125`). Should the rewrite make it async with a queue?
3. **The project route for converting a folder to a submodule skips the mirror push**, while the KB route does it (`app/main.py:2808-2810` vs `3152-3155`).
4. **Possible `.env` ordering bug**: `main.py` imports `archeion_mirror` before `config`, and `config` is what runs `load_dotenv` (`app/main.py:27`; `app/config.py:16`). The `PRAXIS_ARCHEION_*` and `PRAXIS_SUBMODULES_*` variables are therefore not picked up from `.env`, only from the real environment.
5. **Spurious "Merged automatically" banner** (inferred from the code, not reproduced): `saveHeader` never updates `currentVersion` (`static/app.js:1584-1666`), while the version is the whole-file blob. The next body save therefore takes the merge path and reports `merged:true` (`app/main.py:1687-1710`).
6. **OIDC callback errors are unhandled** (500 when metroon is down). Logout does not end the OIDC session.
7. **The session cookie is not `https_only`** (`app/main.py:68-74`).
8. **`/dev/shm` defaults to 64 MB in Docker**, which may be too small for vault scratch space. `PRAXIS_SCRATCH_DIR` is not set.
9. **There are no deep links**, no history, and no `beforeunload` protection. `[[id]]` links are only unique per scope.
10. **History entries render `c.message` with innerHTML** (`static/app.js:1069`). Commit messages include user-supplied filenames.
