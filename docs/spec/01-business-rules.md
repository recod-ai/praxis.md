# 1. Business rules and use cases

Scope: what the system does, for whom, and under which rules, with emphasis on exceptions.
Source of truth is the code (`app/`, `static/app.js`) and the tests (`tests/`). Where
`docs/design/schema.md` (abbrev. **schema**), `docs/tutorial.md` (**tutorial**) or
`README.md` disagree with the code, it is noted as **[DOC≠CODE]**. Rules enforced only in
the browser are marked **[CLIENT-ONLY]**: a rewrite must decide whether they move to the
server. Things that look like bugs or unintended behavior are marked **[SUSPECT]**. The
rewrite should decide on purpose whether to keep each one.

File references are `path:line`. `main` = `app/main.py`, `cfg` = `app/config.py`,
`perm` = `app/permissions.py`, `sdb` = `app/state_db.py`, `js` = `static/app.js`.

---

## 0. Domain glossary (minimum needed to read the rules)

| Term | Meaning | Where |
|---|---|---|
| **Scope** | A **project** (`workspace/projects/<slug>/`, has `project.yml`) or a **note base** (= knowledge base, KB; `workspace/knowledge-bases/<slug>/`, has `kb.yml`). It is the access boundary: ids, tags, parents and lookups never cross scopes. | `cfg:111-116`, `app/storage.py:1-12`, `app/index.py:10-12` |
| **Item** | A markdown file with YAML frontmatter. `type: task` or `type: knowledge` (shown in the UI as a "Note"). | schema:3-9 |
| **Header** | The frontmatter: owner, status, parent, tags, assigned_to, due_date, priority, plus research fields. | `perm:1-17` |
| **Body** | The markdown below the frontmatter. | |
| **Kind** | In a *research* project only, a task is `kind: investigation | task | artifact` (a missing kind means `task`). | `cfg:57,130-141` |
| **Personal project** | `personal-<username>`: a hidden project, one per user, with only that user as a member. | `cfg:559-597` |
| **Folder** | A real directory under a scope's `knowledge/`. It may have a `folder.yml` (owner/type/users). Notes only; tasks are never in folders. | `cfg:99-103,408-432` |
| **Submodule folder** | A folder that is a git submodule pointing at a Forgejo repo. Its content is outside the praxis item model. | schema:695-802 |
| **Attachment** | An uploaded PDF or image inside a notes folder, owned by its uploader (`.attachments.yml`). | `cfg:105-108,466-479` |
| **Reading note** | The single knowledge note per PDF (`pdf: <filename>` in its header). It holds the reference (`bibtex`) and the reading notes in its body. | `main:1194-1202` |
| **Now** | A private, ordered per-user focus list of tasks (SQLite, not git). | `sdb:1-14` |
| **Status request** | An assignee's request to the owner to change a task's status (SQLite). | `sdb:150-207` |

ID format: `<type>-<year>-<NNN>`, per scope, per type, per calendar year. It is max+1 over the ids currently indexed (`app/index.py:133-145`). See edge cases E-60/E-61.

---

## 1. Actors and roles

### 1.1 Identity
- **Anonymous**: can only call `GET /api/users` (the login picker; lists every known username with full_name/photo, never email, `main:1911-1921`), `GET /api/templates` (`main:2067-2069`), `GET /api/auth/config`, `GET /api/session`, the login routes and the static files. Every other route needs a session (`get_current_user`, `main:226-230`, which returns 401).
- **Logged-in user**: a username stored in a signed session cookie (`main:70-74`). The username is the only identity used by permissions.
  - In **dev mode** (`PRAXIS_AUTH_MODE=dev`, the default, `main:1895`) the user types any username. There is no password and no server-side check that the user exists: any string is accepted (`main:1973-1978`). The client offers known users as a datalist but allows free typing (`js:261-269`). **[DOC≠CODE]** schema:372-377 says "choosing a username from a dropdown".
  - In **oidc mode** the identity is the verified email, mapped to a username (UC-1b).
- **Internal service (metroon)**: pushes profile edits through `POST /api/internal/profile-sync`, authenticated by the shared secret `X-Internal-Secret`. It never creates accounts (`main:2050-2061`).
- **System user `praxis`/`system`**: the author of migration and baseline commits (`main:56-58,2616,2646`; `app/git_store.py:75`).

### 1.2 Scope roles (per project and per note base, the same model)
`members:` maps username to `admin | editor | guest` (`cfg:84-85,292-324`, `cfg:653-673` for KBs).

| Situation | Effective role | Code |
|---|---|---|
| `members:` empty or missing (an "open" scope) | **everyone is `admin`**, including users who are not listed | `cfg:313-315`, `cfg:662-664` |
| User listed | their listed role | `cfg:316` |
| Scope has members and the user is not listed | access denied (403) by `require_project_access` / `require_kb_access`. `get_role` would return `editor` (DEFAULT_ROLE) for them, but they never get that far. | `main:233-239,254-260`, `cfg:316` |

- `admin`: everything an `editor` can do, plus managing members/roles, name/icon, statuses and colors, the research workflow, archive, encrypt and lock. Admins also pass every folder write ACL (`perm:74-75`) and may rename or configure any folder (`main:614,648`).
- `editor`: may call mutating routes (`require_*_editor`, `main:248-251,269-272`). Item-level owner/assigned rules still apply.
- `guest`: read-only. Every mutating item/folder/attachment route rejects a guest with 403 before any owner/assignee check (`main:248-251`). Exceptions where a guest *can* change state: see the matrix (status requests, accepting requests, Now, unlock, presence).

Roles are scope-wide. There is no site admin anywhere (templates are global and writable by anyone, `main:2087-2099`).

### 1.3 Item-level roles (orthogonal to scope roles)
- **Owner** (`owner:` in the header): the only person who may edit the header, rename, transfer, delete, or move the item (`perm:49-53`; `main:1782-1847`, `main:486-487`).
- **Assignee** (`assigned_to:`): may edit the **body**.
  - Task: an empty list means "owner only" (`perm:34-39`).
  - Knowledge: an empty list means "anyone with editor access" (`perm:40-44`). The UI calls this field "Users" on notes (`js:1558`).
- **Folder owner** (`folder.yml owner:`): manages the folder's write list (`users:`) and may rename the folder (`main:629-652,586-626`).
- **Attachment uploader**: the only person who may delete the attachment (`main:1120-1121`).
- **Highlight author**: the only person who may recolor, comment on, or delete the highlight (`main:1405-1411`).
- **Requester / task owner** of a status request (UC-15).

### 1.4 Scope types
| | Project | Note base (KB) | Personal project |
|---|---|---|---|
| Holds tasks | yes | **no**: creating a task returns 400 (`main:3315-3316`) | yes |
| Holds notes/folders/attachments | yes | yes | yes |
| Statuses, Kanban | yes | no | yes (`todo, done` default, `cfg:43,595`) |
| Research workflow | on by default (`cfg:554`) | n/a | **never** (`main:2596-2597`; migration skipped, `cfg:195`) |
| Encryption | yes (admin) | **no** routes exist | not blocked by the server **[SUSPECT]** (`main:2726-2743` has no personal-project check) |
| Members editable | yes | yes | **no**: add/remove return 400 (`main:2684-2685,2707-2708`) |
| Archivable | yes | yes | **no**: 400 (`main:2673-2674`) |
| Deletable | yes (admin) | yes (admin) | **no**: 400 (`_delete_project`) |
| Listed in sidebar | yes | yes | no (`main:2448-2449`); its tasks surface in Home |
| Archeion mirror | when not encrypted | yes | when not encrypted (not excluded) |

---

## 2. Permission matrix

Legend: ✔ allowed · ✘ denied (HTTP code) · O = only the item owner · A = only an assignee (or, for a note with an empty list, anyone with editor access) · F = folder write check (`perm:56-82`) · "member" = passes `require_*_access`.

### 2.1 Scope-level actions

| Action | Route (main) | admin | editor | guest | non-member | Notes |
|---|---|---|---|---|---|---|
| Create project / KB | `2432`, `2464` | ✔ any logged-in user | ✔ | ✔ | ✔ | Creator becomes the sole admin (`cfg:553,607`) |
| List projects / KBs | `2444`, `2476` | ✔ | ✔ | ✔ | hidden | Open scopes are listed for everyone; personal projects are never listed |
| Read config (statuses, members, role) | `2496`, `3048` | ✔ | ✔ | ✔ | ✘403 | Reveals the full member→role map to guests |
| Rename / change icon | `2661`, `3059` | ✔ | ✘403 | ✘403 | ✘ | The name must not be blank (400). The icon is not validated server-side **[CLIENT-ONLY: picked from `SCOPE_ICONS`, js:478]** |
| Add member / change role (same call) | `2682`, `3078` | ✔ | ✘ | ✘ | ✘ | Personal: 400. The role must be valid (400). The username is not validated |
| Remove member | `2705`, `3097` | ✔ | ✘ | ✘ | ✘ | **No last-admin protection** (E-1, E-2) |
| Archive / unarchive | `2671`, `3069` | ✔ | ✘ | ✘ | ✘ | Personal: 400 |
| Delete project / KB | `DELETE /api/projects/{slug}`, `DELETE /api/knowledge-bases/{slug}` | ✔ | ✘ | ✘ | ✘ | Must send the scope's name; personal: 400 (UC-5b) |
| Toggle research workflow | `2594` | ✔ | ✘ | ✘ | ✘ | Personal: 400 |
| Edit status list (per kind) | `2585` | ✔ | ✘ | ✘ | ✘ | `kind≠task` on a non-research project: 400 |
| Set a status color | `2526` | ✔ | ✘ | ✘ | ✘ | |
| Encrypt project | `2726` | ✔ | ✘ | ✘ | ✘ | Already encrypted: 409 |
| Unlock project | `2746` | ✔ | ✔ | **✔** | ✘ | Any member, guests included |
| Lock now | `2761` | ✔ | ✘ | ✘ | ✘ | |
| Lock status | `2721` | ✔ | ✔ | ✔ | ✘ | |
| SSE events, presence heartbeat | `3032-3039`, `3367-3374` | ✔ | ✔ | ✔ | ✘ | |
| Read items, tags, folders, attachments, history, highlights, annotated PDF, submodule listing and history | various GETs | ✔ | ✔ | ✔ | ✘403 | Reading is never restricted by folder ACLs |

### 2.2 Item actions (project or KB)

| Action | Route | Scope gate | Item rule | Failure code |
|---|---|---|---|---|
| Create task/note | `POST .../items` `2978`, `3313` | editor+ | — ; a note inside a folder also needs **F** on that folder (`main:1642-1649`) | guest 403; folder 403; KB task 400 |
| Save body | `PUT .../items/{id}` `2985` | editor+ | owner, or **A** (`perm:28-46`) | **409** (not 403) when the item rule refuses (`main:1680-1682`) **[DOC≠CODE: schema calls it a rejection without a code; the header route uses 403]** |
| Save header | `PUT .../header` `2992` | editor+ | **O** (`perm:49-53`) | 403 |
| Transfer ownership | `PUT .../owner` `2999` | editor+ | **O** | 403 |
| Rename file | `PUT .../filename` `3006` | editor+ | **O** | 403/400/409 |
| Move note to folder | `PUT .../folder` `2961` | editor+ | **O** + type knowledge + **F** on the destination | 403 (not owner, checked first), 400 (task), 403 (folder) |
| Delete item | `DELETE .../items/{id}` `3013` | editor+ | **O**, and no item has it as `parent` | 403 / 409 |
| View history | `GET .../history` `3020` | member | — | |
| Restore version | `POST .../history/{sha}/restore` `3025` | editor+ | same as body save (owner or **A**) | 409 / 404 |
| Ask for a status change | `POST .../status-requests` `2355` | **member (guests included)** | must be in `assigned_to` and not the owner | 400 owner / 403 not assigned |
| Accept / reject a request | `POST /api/me/requests/{id}/accept|reject` `2388`, `2415` | **only logged-in**; no role check | current task owner, and the project visible to them | 404 for anyone else |
| Cancel / dismiss own request | `DELETE /api/me/requests/{id}` `2424` | logged-in | requester | 404 |
| Add to / reorder / remove from Now | `/api/me/now*` `2254-2284` | member of the project (any role) | any task the user can see | 404 / 409 / 400 (encrypted) |

`_get_item` returns the computed `permissions` object (`main:1490-1497`): `can_edit_body`, `can_edit_header`, `can_rename`, `can_transfer_owner`, `can_move` (knowledge only), `can_delete`. Each is `can_edit_scope && <item rule>`. The UI must rely on these flags rather than re-deriving them (`js:1704-1716`).

### 2.3 Header vs body save rules (the central split)
1. Two separate write paths. The body route carries no header data. The header route carries only header fields and is owner-only (`perm:1-17`, `main:1661-1779`).
2. The header save is a **full replace** of `tags, parent, assigned_to` and, for tasks, `status, due_date, priority` (`main:1762-1772`). A field the client omits is reset: `tags` and `assigned_to` become `[]`, `parent`, `status` and `due_date` become `null`. `priority: null` removes the key from the file (`main:1768-1772`).
3. Exception: the research fields (`kind, hypothesis, proof_criterion, artifact_type, evidence`) are "leave as is" when null or absent (`main:209-216,1536-1563`). Empty hypothesis or proof text removes the key. An empty `artifact_type` removes it.
4. For knowledge items, `status/due_date/priority` in the request are ignored (`main:1765`).
5. Reading-note reference fields (`bibtex`, `bib_source`, `pdf`) are written by the reading routes, **bypassing** the owner-only header rule; they are gated by **F** instead (`main:1194-1202,1272-1314`).
6. A guest who is the item's owner or an assignee still cannot write anything, because the route gate runs first (schema:337-342; `main:248-251`). **Exception**: accepting a status request (E-20).

### 2.4 Folder write rules (`perm:56-82`)
`check_folder_write(folder_meta, role, user)`:
1. `role == admin` → allowed.
2. `folder.yml` missing, or `users: []` → any editor allowed.
3. Otherwise only `owner` or a user listed in `users`.

| Operation | Which folder's `folder.yml` is checked | Code |
|---|---|---|
| Create a note in a folder | the target folder | `main:1642-1648` |
| Create a subfolder | the **parent** of the new folder (the root counts as `{}`, so it is open) | `main:459-466` |
| Upload an attachment | the target folder | `main:1079-1082` |
| Move a note in | the destination (the root counts as `{}`) | `main:491-496` |
| Rename an attachment | its folder | `main:1151-1153` |
| Create or update a reading note / reference | the PDF's folder | `main:1284-1286` |
| Add, update or delete a highlight | the PDF's folder, plus author-only for update/delete | `main:1393-1395,1405-1411` |
| Edit a note's body, header, delete a note, move a note **out** | **not checked** | — |
| Delete a folder | **not checked**; requires owning every *note* in the subtree | `main:549-555` |
| Delete an attachment | **not checked**; uploader only (admins included in the restriction) | `main:1120-1121` |
| Rename a folder | folder owner, or admin, or anyone if the folder has no owner | `main:613-615` |
| Change folder settings (`users`) | same as rename. A submodule folder returns 400. The first editor of an ownerless folder becomes its owner (`cfg:428`) | `main:643-650` |

Only the immediate folder's `folder.yml` is consulted. ACLs are **not inherited** (E-31).

---

## 3. Use cases

Format: **Goal / Actor / Preconditions / Main flow / Alternatives & exceptions / Postconditions**.

### UC-1a Log in (dev mode)
- **Goal**: start a session. **Actor**: anyone.
- **Pre**: `PRAXIS_AUTH_MODE` unset or `dev`.
- **Main**: the client loads `/api/auth/config` and `/api/session`. If there is no session it shows the login dialog with a datalist of `/api/users`. The user types a username and the client posts `/api/login {username}`, which sets `session.user` (`main:1973-1978`; `js:249-306`).
- **Exceptions**: an empty username is blocked client-side only (`js:284`). The server accepts any string, including names never seen before. The login dialog cannot be dismissed with Escape (`js:241`).
- **Post**: the session cookie is set. The user is a member of nothing until someone adds them, but every *open* scope is visible to them as admin.

### UC-1b Log in (OIDC)
- **Pre**: `PRAXIS_AUTH_MODE=oidc` and the `PRAXIS_OIDC_*` env vars are set.
- **Main**: `/auth/oidc/login` redirects to the provider. `/auth/oidc/callback` exchanges the code and calls the **userinfo endpoint** (not the ID token claims). It requires `email` and `email_verified`. It maps the email to a username through profile files (`cfg:840-853`). If none matches, it auto-provisions a username from the email's local part (`[^a-z0-9._-]`→`-`, de-duplicated with `-2`, `-3`…) and commits `Provision <user>` (`main:1995-2022`; `cfg:766-778`).
- **Exceptions**: no email or an unverified email → redirect to `/?auth_error=…`, shown in the login dialog (`main:2008-2009`; `js:243-247`). `/api/login` and `PUT /api/users/me/profile` return 404 in this mode (`main:1975-1976,2030-2031`). Two profiles with the same email → the first in sorted username order wins.
- **Post**: an account exists with zero memberships, unless an admin pre-registered it (UC-4 with `email`).

### UC-1c Log out
`POST /api/logout` clears the session (`main:1981-1984`). It does **not** lock encrypted projects (the vault is shared by all members, not per session; schema:1066-1071).

### UC-2 Edit own profile
- Dev mode only. Full replace of `full_name` and `photo` (a data URI). The email is preserved and is never editable here (`cfg:745-750`; `main:2025-2035`).
- **[CLIENT-ONLY]** The photo is capped at 2 MB (`js:330,363`). The server has no size limit.
- metroon sync updates the same fields by email and returns `{synced:false}` when the email is unknown (`main:2050-2061`).

### UC-3 Create a project or note base
- **Actor**: any logged-in user. **Pre**: a non-blank name (400 otherwise).
- **Main**: slug = lowercased name with every non-`[a-z0-9]` run collapsed to `-`; an empty result becomes `untitled`; a clash adds a `-2`, `-3`… suffix (`cfg:528-539`). Writes `project.yml {name, icon, members:{creator: admin}, workflow: research}`, or `kb.yml` without `workflow` (`cfg:542-609`). Commits, then mirrors to archeion and syncs collaborators (`main:2432-2473`).
- **Post**: the slug is immutable. The display name can be edited later; links and URLs use the slug.

### UC-4 Manage members
- **Actor**: a scope admin. **Pre**: not a personal project.
- **Main (add or change role)**: `POST .../members {username, role, email?}` upserts the role. If the scope was **open** (no members) and the acting admin is not in the new list, the actor is also added as `admin`, so they do not lock themselves out (`main:2689-2696`, `3083-3088`). If `email` is given, it is written to `users/<username>.yml` and overwrites any existing email (`cfg:753-763`). Then archeion and submodule collaborators are re-synced (`main:2700-2701`).
- **Main (remove)**: `DELETE .../members/{username}` (`main:2705-2714`).
- **Exceptions**: invalid role → 400. Personal project → 400. **No guard** for removing or demoting the last admin, or oneself (E-1, E-2, E-3).
- **Post**: removing a member does not touch items they own or are assigned to (E-4).
- **Changed 2026-10-31** (`_member_username`, `_people`; tests in `tests/test_people.py`):
  - The picker lists `GET /api/people`: accounts here plus everyone metroon allows, merged by email, with metroon's name and photo filling what a profile lacks.
  - Picking someone with an account sends `{username}`. Picking someone who never signed in sends `{email}`, and the server finds the account linked to that email or provisions one named from metroon. The username is no longer guessed in the browser.
  - The email of an existing account is **never** rewritten (E-7 fixed). A new username must match `^[a-z0-9][a-z0-9._-]{0,63}$`.
  - Errors show inline under the field, and role changes and removals report through toasts instead of `alert()`.
  - The member list waits for profiles before drawing its rows, so a name no longer shows as a bare username.

### UC-5 Archive / unarchive a scope
- **Actor**: a scope admin. **Main**: `POST .../archive {archived}` sets or removes `archived: true` (`cfg:347-353,644-650`).
- **Effects**: (1) the sidebar moves the scope to an "Archived" section (client, `js:1939`). (2) `/api/me/tasks` skips the project (`main:2113-2114`). (3) `/api/me/to-close` skips it too (`main:2140`). **[DOC≠CODE]** schema:144 says archiving changes "exactly two things"; To-close is a third.
- **Not affected**: access, writes (an archived project stays fully editable by URL), Now entries (still listed), mirroring.
- **Exception**: personal project → 400 (test `tests/test_archiving.py:284-289`). Non-admin → 403 (`tests/test_archiving.py:271-281`).

### UC-5b Delete a scope
*Added 2026-10-31, after the baseline: `_delete_project` / `_delete_kb` in `app/main.py`; tests in `tests/test_scope_deletion.py`.*
- **Goal**: remove a project or note base for good. **Actor**: a scope admin (403 otherwise). **Pre**: not a personal project (400).
- **Main**: Settings → Delete (the last section). The admin types the scope's current **name**; the button stays disabled until it matches **[CLIENT-ONLY check, repeated by the server]**. `DELETE /api/{projects|knowledge-bases}/{slug} {confirm}`: a `confirm` that doesn't equal the name (both trimmed) → 400, nothing removed.
- **Effects**, in order:
  1. An open encrypted project has its decrypted copy wiped without resealing, and its index rows dropped. A locked one is deleted **without its password**.
  2. Submodule folders are unlinked, as in UC-22. The Forgejo repos stay.
  3. The index rows go, then the scope directory goes entirely: tasks, notes, attachments, highlights, folder settings, `project.yml`/`kb.yml`, `vault.enc`.
  4. One workspace commit: `Delete project <slug>` / `Delete note base <slug>`.
  5. Every Now entry and status request about the project is deleted.
  6. An SSE `scope_deleted` event reaches the clients viewing the scope. They close the editor, go to Home and show who deleted it.
  7. The archeion mirror repo is **kept** but its collaborators are all removed. Encrypted projects have no mirror to touch.
- **Post**: the slug is free again; a new scope with the same name gets the same slug. An unencrypted scope remains in the workspace git history, recoverable only by someone with server access. An encrypted one can't be recovered: its history lived inside the vault.
- **Not done**: no trash or undo in the app; members are not notified other than through the live event; `[[id]]` links and attachment URLs pointing into the deleted scope from other scopes just break.

### UC-6 Encrypt / unlock / lock a project
- **Encrypt** (admin, `main:2726-2743`). Pre: not already encrypted (409 otherwise).
  1. Give the project its own git repo, excluding `project.yml`, `vault.enc` and staging files.
  2. Generate a random secret (`token_urlsafe(24)`).
  3. Tar `tasks/`, `knowledge/` and `.git` without compression, encrypt with AES-256-GCM using a scrypt-derived key, and write `vault.enc`. Remove the plaintext.
  4. Store `vault_salt` in `project.yml` (`app/vault.py:148-177`).
  5. Rebuild the index (now empty) and **delete every Now entry and status request** for the project (`sdb:210-214`).
  6. Return the secret, shown **once** (`js:2453-2468`). The server never stores it. A lost secret means the content is lost.
- **Unlock** (any member, guests included, `main:2746-2758`). Decrypts into an unpredictable RAM-backed scratch directory (`/dev/shm/praxis/<random>`) shared by **all** users. Idempotent: if the project is already open, it does **not** re-check the secret (`app/vault.py:180-187`). A wrong secret returns 401. After unlocking it rebuilds the index and runs the pending research migration.
- **Lock** (admin): re-seals the current state, new commits included, then wipes the scratch copy. **Auto-lock** after `PRAXIS_PROJECT_IDLE_TIMEOUT` (default 1800 s) of no content access, swept every 60 s, and on server shutdown (`main:37-45,60-62`; `app/vault.py:51,233-249`).
- **While locked**: every route that touches content raises `ProjectLocked` → **423** `{locked, slug}` (`main:77-79`). Config, members, lock status and the project list still work (`project.yml` stays plaintext). The client intercepts 423, prompts for the password once per slug (a single shared prompt), and retries the request once (`js:115-197`).
- **Encrypted projects never**: get mirrored (`main:334-335`), get used in Now (400, `main:2262-2263`), get status requests (400, `main:2357-2358`), get submodule conversions (400, `main:697-702`). A locked project is silently skipped in My tasks and To-close (`main:2118-2121,2145-2148`).

### UC-7 Create an item (task or note)
- **Actor**: editor+. **Pre**: the scope is accessible; for a KB, `type` must be `knowledge` (400 otherwise).
- **Main** (`main:1578-1658`):
  1. If `parent` is given it must exist **and** be `type: task` (`_check_parent_is_task`, 400 otherwise).
  2. Research project and type task: `kind` defaults to `task`. A `kind: task` needs an investigation as parent (400 otherwise). Research fields are validated (UC-12).
  3. id = next id for the type.
  4. Body = the template file (from the kind's template folder, `cfg:810-813`; missing → 404) or `DEFAULT_ITEM_BODY`. Then the title is applied as the H1: it replaces a first line starting with `#`, or is prepended. A blank title falls back to the id (`main:1566-1575,1604`).
  5. **Auto-assign**: a task created with an empty `assigned_to` in a project whose member list is exactly `[creator]` (personal or solo project) gets `assigned_to: [creator]` (`main:1606-1613`).
  6. Tasks: `status = req.status or first status of the kind's list`. **The status is not validated** (E-40). `due_date` is stored as given. `priority` is validated (UC-11).
  7. Notes: placed in `knowledge/<folder>`. The folder must not be inside a submodule (400) and must pass **F** (403). A non-existent folder is created implicitly, **without** a `folder.yml` (E-30).
- **[CLIENT-ONLY]** A title is required in the dialog. In a research project the "Investigation" select is required for kind task (`js:5975-5982`). Artifacts never send a parent (`js:6113-6116`). Templates are preselected by kind: `investigation.md`, `engineering.md`, `<artifact_type>.md` (`js:5990`).
- **Post**: one commit `Create <type> <id>`, one `item_changed` event, an archeion mirror push.
- Tests: `tests/test_item_creation.py` (title replaces the template placeholder; default body has Summary/Notes; missing title falls back to the id).

### UC-8 Edit an item body (autosave, concurrency, presence)
- **Actor**: the owner or an assignee (UC rules in §2.3). **Pre**: editor+.
- **Main**: `GET .../items/{id}` returns `body`, `metadata`, `version` (the git **blob** sha of the file at HEAD) and `permissions`. The client autosaves `PUT {body, base_version}` 1.5 s after the last keystroke, at most 8 s after typing began (`js:760-772`). The server (`main:1661-1730`):
  - `base_version` missing, or equal to the current version → write and commit `Edit <id>`.
  - `base_version` differs → three-way merge (`git merge-file`) of the base body, the current body and the new body.
    - Clean merge → write and commit `Merge concurrent edits to <id>`; respond `{merged:true, body}`. The client replaces the editor text (keeping the cursor) and shows a banner.
    - Overlap → **409** `{conflict, reason, merged_body (with <<<<<<< markers), version}`. Nothing is written.
    - Base blob not found → 409 `{conflict, reason:"…reload…", current_body, version}`.
  - Writing identical bytes produces no commit and no event, and the version is unchanged.
  - Every save sets `updated:` to today.
- **[CLIENT-ONLY]** Autosave is paused while the text contains conflict markers (`js:793-796,817`). No overlapping PUTs are sent (`js:810-815`). Closing the editor flushes the pending save. Leaving the document asks for confirmation if the last save failed or markers remain (`js:881-918`). Tasks open in read mode, notes in edit mode, and users without body rights never get edit mode (`js:1782`).
- **Presence**: a heartbeat `POST .../presence` every 8 s. The server keeps a 20 s TTL and broadcasts the roster. The response lists *other* users currently on the item (`app/events.py:12,39-49`; `js:955-976`).
- **Live updates**: every committing write publishes `item_changed {id, by}` on the scope's SSE channel. Clients ignore events where `by` is themselves. Otherwise they reload the item list and, if the changed item is open, show a "Someone else just updated this item" banner instead of overwriting the editor (`main:318-326`; `js:926-946`).
- Submodule notes use the same flow with their own versioning (UC-23).

### UC-9 Edit an item header
- **Actor**: the owner (editor+). **Main**: each field change sends the full header form (`js:1584-1667`). See §2.3 for replace semantics.
- **Validations** (`main:1733-1779`):
  - `parent`, if given, must exist and be a task (400).
  - Research rules (UC-12).
  - `priority` must be valid (400).
  - **Not validated**: `status` (may be null or any string), `assigned_to` (non-members allowed), `tags`, `due_date` format, parent cycles (E-41, E-42).
- **[CLIENT-ONLY]** Header saves are serialized: one in flight, one pending (`js:1584-1596`). After a failed save the fields revert to the stored values (`js:1648-1657`). Tags are picked from existing tags or created new (`GET .../tags`); assignees are picked from members.

### UC-10 Task status workflow and colors
- **Status lists** (`cfg:144-154`):
  - Research project, kind investigation or artifact: `kind_statuses[kind]`, or the defaults `investigation: proposal→in_progress→outcome→done` and `artifact: drafting→polishing→internal_review→submitted`.
  - Otherwise: explicit `statuses:`, else `todo, done` for a personal project, else `backlog→in_progress→done` (research project) or `proposal→backlog→ready→in_progress→review→done` (plain project).
  - In a non-research project every task uses `statuses:` whatever `kind:` it still carries (`cfg:137-141`).
- **Moving a task**: Kanban/List drag-and-drop or the Status field. Both perform a header save. Only the owner's cards are draggable **[CLIENT-ONLY, js:3499,5825]**; the server enforces owner-only on the header anyway. A drag rebuilds the header from the cached item including `priority` and `parent`, but **not** the research fields (they are null, so kept) (`js:5870-5895`).
- **Editing a status list** (admin, `PUT .../statuses {kind, statuses:[{name, original, color, archived}]}`, `main:2537-2591`; `cfg:212-259`):
  - Validation (400): at least 1 and at most 20 entries. Each name matches `^\w[\w .\-]{0,29}$` (Unicode letters allowed). No case-insensitive duplicates. Colors match `#rrggbb`. At least one status must stay non-archived.
  - Rename (`original`→`name`) moves the tasks in that status to the new name.
  - Removing a status that still has tasks → **409** "N task(s) are still in 'X'".
  - Pending status requests are remapped: a request whose target status was removed is dropped; a renamed "from" status is relabeled (`sdb:193-207`).
  - Colors and the archived flag are keyed by status **name** and shared across kinds (`cfg:242-259`).
- **Archived statuses**: hidden from boards, List and Home unless the per-viewer toggle "Show archived" is on **[CLIENT-ONLY, stored in localStorage per scope slug, js:3356-3363]**. The server excludes archived-status tasks from `/api/me/tasks` (`main:2125`). Now shows them with an `archived` flag.
- **Colors**: an explicit override in `status_colors`, else a 6-color pastel palette indexed by the status's position in its own kind's list (`cfg:75-82,269-276`). Admins set them with `PUT .../statuses/{status}/color`; the status must exist in some kind and the color must match `#rrggbb` (`cfg:279-289`). The API returns fully resolved colors so the client never computes them.
- **[CLIENT-ONLY]** Readable text color on a status background uses luminance > 0.6 (`js:3438-3448`). The status editor will not remove the last row (`js:2237`).

### UC-11 Priority
- Values: `urgent | high | normal | low` (`cfg:67`). Input is trimmed and lowercased. An empty value means none. Anything else → 400 on create and on header save (`main:219-223`; `tests/test_priority.py:192-197`).
- Tasks only. A header save with `priority: null` removes the key (`tests/test_priority.py:180-189`).
- Accepting a status request keeps the priority (`main:2405`; `tests/test_priority.py:200-215`).
- **[CLIENT-ONLY]** Sorting: inside every Home tab, List section and Kanban column, tasks sort by priority rank, with no-priority last. The sort is stable. Now is **not** re-sorted (`js:3450-3459`).

### UC-12 Research workflow (investigations, tasks, artifacts)
- **Toggle** (admin, not personal, `main:2594-2603`; `cfg:174-186`).
  - Turning it on: if the project has no explicit `statuses:` and some task uses a status outside `backlog/in_progress/done`, the old implicit default list is written out first, so no task loses its column (test `tests/test_research_workflow.py:271-281`).
  - Turning it off writes `workflow: none` (never removes the key). `kind:` and `kind_statuses` stay in the files.
- **Kinds and fields**:
  - Investigation: `hypothesis`, `proof_criterion`.
  - Task: `parent` must be an investigation.
  - Artifact: `artifact_type ∈ {paper, patent, release}`, plus `evidence` = a de-duplicated list of investigation ids (each must exist and be an investigation, 400 otherwise) (`main:1536-1563`).
- **Hard rule (no orphan tasks)**, `_check_task_parent` (`main:1524-1533`):
  - On create: a `kind: task` without a parent → 400. A parent that is not an investigation → 400 (`tests/test_research_workflow.py:221-228`).
  - On header save: checked **only if kind or parent changes** (`main:1753-1754`). A legacy task without a parent can still change status.
  - Changing an investigation to another kind while `kind: task` children point at it → **409** "N task(s) belong to this investigation — move them first" (`main:1755-1759`; test `:262-268`). Investigation→task also has to satisfy the parent rule.
- **Statuses per kind**: each kind starts in its own first status (test `:231-240`). Each kind's list is edited separately (test `:284-294`).
- **Migration** of projects with no `workflow` key, run once at startup (`main:2621-2658`): every task without a kind becomes an investigation. The current status list becomes `kind_statuses.investigation`, and `statuses` resets to the task defaults. Committed as `praxis`. Personal projects are skipped. A sealed encrypted project is migrated on its next unlock (test `:318-342`).
- **To close** (`GET /api/me/to-close`, `main:2132-2162`): investigations the user **owns**, in non-archived, unlocked research projects the user can access. Conditions: the investigation has ≥1 `kind: task` child, **all** of those are in the task list's last status, and the investigation is not in its own last status (test `:297-305`). **[CLIENT-ONLY]** The Home tab is shown only when the list is non-empty (`js:2959`).
- **[CLIENT-ONLY]**
  - Changing Kind in the header resets the status picker to the new kind's first status (`js:1518-1521`); the server does not validate status against kind.
  - An artifact's header save forces `parent: null` (`js:1615`).
  - The "no investigation" badge marks a `kind: task` whose parent is missing or not an investigation (`js:3424-3428`).
  - The investigation card shows "done/total tasks"; the artifact card shows type and evidence count (`js:3405-3422`).
  - The parent picker offers only investigations in research projects (`js:1416-1431`).
- **[DOC≠CODE]** tutorial:156-160 ("set Parent investigation first, then Kind") matches the code only because the client sends both fields in one save. Changing Kind first fails with 400 because the parent select is still empty.

### UC-13 Assignment
- `assigned_to` is set at create or by the owner in the header. Members are not validated. It grants body edit (§2.3).
- It drives **My tasks**: `GET /api/me/tasks` returns tasks where the user is in `assigned_to` (ownership alone does **not** count). It covers every accessible, non-archived, unlocked project, personal ones included, and skips archived-status tasks. Results are grouped by project (`main:2102-2129`).
- **[CLIENT-ONLY]** Home buckets by due date in the browser's local timezone (`js:2809-2818`): `today` (diff 0), `this_week` (1–6 days ahead), `others` (no date, **overdue**, or ≥7 days). The default tab is Now if Now is non-empty, else Today (`js:2844`).

### UC-14 "Now" list
- **Actor**: any logged-in user. **Pre**: the project exists, is visible to the user (any role, or an open project), and is **not encrypted**. The task exists in the index and is `type: task`. It does not need to be assigned to the user (`tests/test_now_and_requests.py:47-54`).
- **Main**: `POST /api/me/now {project, task_id}` appends with `started_at = now (UTC)`. Idempotent: re-adding keeps the original row and time. `PUT /api/me/now/order {items}` puts the listed items first, followed by the unlisted ones in their previous order (`sdb:134-147`). `DELETE` removes (no validation).
- **Limits**: a soft limit of 3 (the UI warns) and a hard limit of 20 (409) (`sdb:26-27,117-118`; test `:57-70`).
- **Lazy cleanup on read**: rows for a deleted project or task are deleted. Rows for a project the user lost access to are **hidden but kept**, so they come back if access returns (`main:2233-2251`; test `:73-78`).
- **Privacy**: per user, stored outside git and outside the mirror (`sdb:12-14`).
- **Exceptions**: unknown project → 404, unknown task → 404, encrypted project → 400 (`main:2260-2272`).

### UC-15 Status-change requests
- **Request** (`main:2355-2371`). Actor: a project member (guests allowed) who is in `assigned_to` and is **not** the owner.
  - 400 if the actor is the owner.
  - 403 if the actor is not assigned.
  - 400 for an unknown status (validated against the task's kind list) or the current status.
  - 400 in an encrypted project.
  - Note is trimmed and capped at 200 chars. A new request from the same requester for the same task **replaces** their previous one, pending or rejected (`sdb:153-166`; test `:145-152`).
- **Visibility**: only the requester (sent) and the **current** owner (received, pending only). Admins cannot see others' requests (test `:99-110`). The owner is read from the task each time, so transferring a task moves its requests to the new owner (test `:163-168`). `attention` = received + own rejected (`main:2346`).
- **Accept** (current owner only, otherwise 404): the request must be pending (409 if not). If the target status no longer exists → the request is deleted and 409. Otherwise the server performs a header save as the owner, rebuilt from the cached task (tags, parent, status=target, due_date, priority, assigned_to; research fields kept), mirrors, and **deletes** the request (`main:2388-2412`; test `:113-120`).
- **Reject** (owner): state becomes `rejected` with a decision note (≤200 chars). The requester still sees it until they dismiss it (test `:132-142`). Only the requester can dismiss (the owner gets 404).
- **Stale removal on read** (`main:2287-2322`). The row is deleted if:
  - the project is gone,
  - the task is gone,
  - the target status is no longer in the task's kind list,
  - or, for a pending request: the task already has the target status (test `:155-160`), the requester is no longer assigned, or the requester has become the owner.
  - Requests on encrypted projects are hidden but not deleted.
- **[CLIENT-ONLY]** The "Ask owner to change…" control appears when the task is assigned to the user and they cannot edit the header (`js:3185-3197`).

### UC-16 Tags
- Free strings on items, fully replaced on header save. `GET .../tags` returns the sorted union of tags used in the scope, computed from the index (`app/index.py:126-130`).
- **[CLIENT-ONLY]** Tags are picked from existing ones or created new (no closed vocabulary). Neither side applies case or format normalization (schema:933-945).

### UC-17 Templates
- Templates are global files in `workspace/templates/{task,knowledge,investigation,artifact}/*.md`. Shipped templates are seeded once at startup and never overwrite an existing file (`cfg:781-798`).
- **List**: unauthenticated. **Get** and **put**: any logged-in user, guests of every scope included. There is no delete. The type must be one of the 4 (404 otherwise). The name is sanitized (`[^\w.-]`→`-`) and always ends in `.md`. A PUT to an existing name overwrites it (`cfg:801-837`; `main:2067-2099`).
- At item creation the template body is copied once; nothing records which template was used.
- **[CLIENT-ONLY]** The edit dialog disables renaming (a rename would create a second file) (`js:6028-6034`).
- `templates/knowledge/reading.md` is used for reading notes and is **not** among the shipped ones listed in schema:254-269 **[DOC≠CODE: schema lists 4 knowledge templates, the code ships 5]**.

### UC-18 Folders (notes only)
- **Create** (editor+): the path is sanitized (`_sanitize_relpath`, `main:378-386`). It is refused inside a submodule (400) and needs **F** on the parent. `mkdir -p`, a `.gitkeep`, and a `folder.yml {owner: creator, type: normal, users: []}` are written, **overwriting any existing `folder.yml`** (E-32). Commit `Create folder`.
- **List**: a flat list of every directory under `knowledge/`, with metadata. It does not descend into a submodule checkout (`main:426-451`).
- **Rename** (`main:586-626`): only the last path segment (a `/` in the new name becomes a space).
  - Who may: the folder owner, an admin, or anyone if the folder has no owner (403 otherwise; test `tests/test_folder_rename.py:135-144`).
  - Refused for a submodule folder, a folder inside one, or a folder that contains one (400).
  - 409 when the target exists (a case-only rename on a case-insensitive disk is allowed); test `:125-132`. Renaming to the same name is a no-op.
  - Rewrites every `/attachments/…?folder=<old…>` link in **every** item of the scope (test `:102-122`).
- **Delete** (`main:525-561,760-770`): editor+. Allowed only if the user owns **every note** in the subtree; otherwise 403 listing the ids not owned. Deletes everything (`rmtree`), including other people's attachments and highlights (E-33). A submodule folder is **unlinked** instead (UC-22).
- **Settings** (`main:629-652`): replaces `users` (full replace). The owner is set once (the first configurer of an ownerless folder becomes owner). A submodule folder → 400. No event is published.
- **Move a note** (UC-19).
- **[CLIENT-ONLY]** Only the note owner sees drag handles (`js:5106`). The folder settings dialog is manageable by the owner, an admin, or anyone if the folder has no owner (`js:4917`).

### UC-19 Rename / move / delete / transfer an item
- **Rename file** (owner, `main:1782-1807`): `[^\w-]`→`-`, leading/trailing `-` stripped. Empty → 400. 409 if another file has that name in the same directory. The id never changes, so links (`parent`, `[[id]]`) survive. History follows renames (`--follow`). **[DOC≠CODE / CLIENT-ONLY]** The server allows renaming tasks too; the UI shows the button for notes only (`js:1712`); schema:237 says "supported for knowledge".
- **Move to folder** (`main:479-507`): the owner check runs first (403), then the type check (non-knowledge → 400), then the submodule check (400), then **F** on the destination (403), then 409 if a same-named file exists there. A missing destination directory is created.
- **Delete** (owner, `main:1828-1847`): **409** if any item (task **or note**) has `parent == id`. Evidence references and `[[id]]` links are **not** checked (E-50).
- **Transfer owner** (current owner, `main:1810-1825`): sets `owner = new_owner` with **no validation** (E-5).

### UC-20 Attachments
- **Upload** (editor+, `main:1069-1098`):
  - Extension must be one of `.pdf .png .jpg .jpeg .gif .webp .svg` (case-insensitive; 400 otherwise). Max `PRAXIS_MAX_UPLOAD_MB` (25) → 413.
  - Refused inside a submodule folder (400). Needs **F**.
  - Filename sanitized (`[^\w-]` in the stem →`-`, extension lowercased). On a clash the name gets `-2`, `-3`… The owner and upload date are recorded in `.attachments.yml`.
- **List/Get**: only files that are recorded in `.attachments.yml` **and** present on disk. A file dropped in by hand is not served (404) (`main:813-826,1101-1108`). Served inline.
- **Delete**: the uploader only (admins included in the restriction, 403). Also removes its highlights. The reading note is **not** removed (E-51) (`main:1111-1131`).
- **Rename** (`main:1137-1191`): needs **F** (not uploader-only). The extension is kept (a typed extension is stripped and re-added). The name is sanitized. 409 on a clash. Moves the highlights, rewrites matching links (same folder only) in every item of the scope, and updates the reading note's `pdf:` (test `tests/test_reading.py:200-221`).
- Embedding is plain markdown with the attachment URL `…/attachments/<file>?folder=<path>`. **[CLIENT-ONLY]** The image width syntax `![alt|400]` / `![alt|50%]` (`js:578`).

### UC-21 PDF reader: reference lookup, reading notes, highlights, export
- **Open** (any member): `GET …/attachments/{file}/reading` returns the reading note id and version, the `bibtex`, `bib_source`, the parsed record, the APA citation, and `hints` extracted from page 1 (DOI, arXiv id, title; the arXiv side stamp is skipped) (`main:1253-1269`; test `tests/test_reading.py:56-61`). A non-PDF → 400 (test `:156-167`).
- **Start reading notes** (editor+, **F**): creates the reading note if it is missing, from `templates/knowledge/reading.md` titled with the PDF stem. Idempotent (test `:156-162`).
- **Find reference** (editor+, **F**): runs the lookup **outside** the git lock. It calls Crossref, arXiv, Semantic Scholar and OpenAlex (no keys). A match needs title similarity ≥ 0.85. No match → 404 and **no note created** (test `:132-139`). A hit creates or updates the single reading note: the title becomes the sentence-cased reference title, `bibtex` is written in Google Scholar style, and `bib_source` = the provider (test `:102-129`). An optional query overrides the hints.
- **Set BibTeX by hand**: it must parse with at least a title (400 otherwise). An empty string **clears** the reference but keeps the note. `bib_source = manual` (test `:142-153`).
- **Set reference fields**: the title is required (400). Authors with an empty family name are dropped. A digit-only year becomes an int. Text is written exactly as typed, with no sentence case (test `:170-197`).
- **Highlights** (`main:1358-1449`; `app/highlights.py`):
  - **Add** (editor+, **F**): `page ≥ 1`, 1–500 rects of 4 numbers each, color in `{yellow, green, blue, pink}` (400 otherwise), text capped at 2000 chars, author = actor.
  - **Update** (comment/color) and **delete**: author only (403); the actor also needs **F**.
  - Stored in `.highlights.yml` per folder, keyed by PDF filename. The PDF file itself is never modified (test `:224-270`).
- **Export** (any member): `GET …/annotated` returns a copy with standard `/Highlight` annotations (comment → `/Contents`, author → `/T`). Download name: `<stem>-annotated.pdf`.
- **[CLIENT-ONLY]** The reader is editable for any non-guest (`js:3671-3673`); F failures surface as errors. PDFs inside submodule folders open in the plain viewer. The Live/Source modes and block editing are client-only.

### UC-22 Submodule folders
- **Convert** (editor+, `main:688-757`). Refused when:
  - the project is encrypted (400),
  - the path is the root (400),
  - the folder is missing (404),
  - it is already a submodule (400),
  - the user does not own every note in the subtree (403),
  - Forgejo fails (400).
  - The Forgejo repo is created with branch protection (no force-push or delete) and seeded with one empty commit. Existing files (except `.gitkeep`, `folder.yml`, `.attachments.yml`) are pushed as the first commit. The folder becomes a gitlink and is registered in `.submodules.yml` (owner + clean URL). Collaborators are synced: read for every member, write for editor/admin. Notes that used to be there leave the index.
- **Unlink** = the delete button on a submodule folder. Any editor may do it. It removes the gitlink and the registry entry. **The Forgejo repo is never deleted** (no code path exists) (`main:773-790`).
- **Browse** (any member): syncs the checkout with Forgejo (throttled to 15 s), then lists only `.md/.markdown`, PDFs and images, plus directories that contain any of those or a `.gitkeep`. Other files are hidden. Symlinks and `.git` are skipped. Authors and dates come from the last commit. If Forgejo is unreachable, the last checkout is listed with `sync_error` (credentials scrubbed) (tests `tests/test_submodule_browse.py:62-113`).
- **Serve a file**: only the viewable kinds, never outside the checkout or through a symlink (404). Files larger than 25 MB → 413. SVGs are served with a sandboxing CSP. Markdown carries `X-Content-Version` (test `:81-94`).
- **Writes** (editor+): edit, create note or folder, upload, move/rename, delete, restore. Each one: sync → mutate → commit as the actor → push. A rejected push is rolled back locally and returns 409.
  - Create on an existing path → 400. A note must end in `.md` → 400. An upload must be a viewable kind → 400; name clashes become `name-1.ext`.
  - A move must keep the extension and may not put a folder inside itself (400).
  - Deleting a folder that holds hidden files → 400 (test `:242-250`).
  - Concurrent edits: the same merge, conflict and reload semantics as UC-8, with the base version being git's blob id (tests `:150-181`).
  - Restore validates the sha matches `[0-9a-f]{7,40}` (400) and creates a new commit (test `:273-289`).
- Workspace routes (create note or folder, upload, move a note in, reading notes, highlights, rename attachment) **refuse** to write inside a submodule folder with 400 (`main:389-396`; test `:262-270`).
- Submodule notes have no header, owner, templates, presence or transfer. **[CLIENT-ONLY]** The note filename slug comes from the title with diacritics stripped; anything non-ASCII becomes `-`; an empty result becomes `note` (`js:6124`).
- Credentials never reach `.gitmodules` or the history (test `tests/test_submodule_credentials.py`).

### UC-23 Version history / restore
- **History** (any member): the commits touching the file, newest first (sha, author display name, ISO date, message), following renames (`app/git_store.py:136-153`).
- **Restore** (owner or assignee, editor+): loads the body as of `sha` (404 if missing) and performs an ordinary **body save** with `base_version = current` (`main:1859-1874`). Consequences: it needs body permissions (409 if refused); the header is **not** restored; the result is a new commit.
- Authorship: commits are authored `<full_name or username> <username@praxis.local>`.
- Editing a file outside the app is swept into the next app commit, attributed to whoever saves next (schema:1033-1036).
- One process-wide lock serializes every read-check-write-commit (`app/git_store.py:35`).

### UC-24 Archeion mirroring
- Optional and best-effort (never raises; it does nothing when not configured).
- After project-scope mutations (create/save/header/transfer/rename/delete/move/restore, folder and attachment ops, reading and highlights, statuses, accepted requests) the server copies `tasks/` and `knowledge/` (excluding `.git`) into a mirror clone and pushes one commit authored as the actor (`app/archeion_mirror.py:96-125`). KBs are mirrored as repo `kb-<slug>`.
- Collaborators (read-only) are synced on scope creation and on every member change.
- At startup every scope is backfilled (`main:362-375`).
- Encrypted projects are **never** mirrored.
- Gaps **[SUSPECT]**:
  - KB restore does not call the mirror (`main:3362-3364`, unlike the project route at `3025-3029`).
  - Project submodule conversion does not mirror (`main:2808-2810`), unlike the KB route (`3152-3156`).
  - Statuses edited by `_apply_statuses` are mirrored for projects; the workflow toggle, color, name, archive and member changes are not content mirrors (only collaborator sync).

### UC-25 Personal project / personal tasks
- `GET /api/me/personal-project` creates `personal-<user>` lazily: name "Personal tasks", icon `person`, sole admin = user, `personal: true`, statuses `todo, done`. Then it commits (`main:2165-2174`; `cfg:575-597`).
- "+ Add personal task" on Home creates the task there. Auto-assign-to-self makes it appear in My tasks (UC-7 step 5).
- At startup, legacy personal projects without explicit statuses get `todo, done`. "done" stays done; everything else becomes `todo` (`main:2606-2618`).

---

## 4. Edge cases and exceptions (numbered)

Each entry gives the scenario, then the behavior, then where it is defined. "Test" means a test pins the behavior.

**Membership and roles**
- **E-1** Last admin removes themselves or another admin: allowed. The scope may end up with no admin, and nobody can manage members any more. There is no guard (`main:2705-2714`; `cfg:381-386`). **[SUSPECT]**
- **E-2** The last *member* is removed, so `members: {}`: the scope **reverts to "open"** and every logged-in user becomes `admin` (`cfg:313-315`). Removing everyone therefore *widens* access. **[SUSPECT, undocumented]**
- **E-3** An admin demotes themselves to guest or editor: allowed with no confirmation (`main:2682-2702`; `js:2335-2344`).
- **E-4** A removed member still owns or is assigned to items: the files are unchanged. The user loses access (403). Their items' headers cannot be edited until someone re-adds them. Their Now entries are hidden, not deleted (`main:2238-2239`). Their pending requests go stale only if they are no longer assigned.
- **E-5** Ownership is transferred to a non-member, a guest, a nonexistent user or an empty string: accepted (`main:1810-1825`). The header becomes uneditable by anyone in the app. **[SUSPECT]** The client only offers members (`js:1722-1725`) **[CLIENT-ONLY]**.
- **E-6** The first member is added to an open scope without including oneself: the actor is auto-added as admin (`main:2693-2696,3085-3088`).
- **E-7** *(fixed 2026-10-31)* At the baseline, adding a member with an `email` overwrote that username's profile email, so any project admin could re-point another user's OIDC email (`main:2697-2698`; `cfg:753-763`). Now an email only ever finds or creates the account it belongs to (UC-4).
- **E-8** A guest who is an item's owner or assignee: every write route returns 403 (schema:337-342). Exceptions: E-20, Now, status requests, unlock.
- **E-9** Dev login with an arbitrary username: accepted. That user immediately sees every open scope as admin (`main:1973-1978`; `cfg:313-315`).

**Encryption / lock**
- **E-10** Content access to a locked project → 423 `{locked:true, slug}`. The client prompts and retries once (`main:77-79`; `js:176-197`).
- **E-11** A locked project in My tasks or To-close: silently skipped (`main:2118-2121`).
- **E-12** Unlocking an already-open project with a *wrong* secret: succeeds, because the secret is not re-checked (`app/vault.py:180-187`).
- **E-13** A guest unlocks a project: allowed. Only an admin can lock (`main:2746,2761`).
- **E-14** Encrypting drops all Now entries and status requests for the project; they do not come back on unlock (`main:2741`).
- **E-15** Encrypting a project that already has submodule folders, or a personal project: neither is checked **[SUSPECT / open question]**. Converting a folder to a submodule *inside* an encrypted project → 400.
- **E-16** A server crash while unlocked: the scratch copy is in RAM and commits since the last seal are lost (`app/vault.py:53`; schema:1066-1068).
- **E-17** A lost secret: the content is unrecoverable by design.

**Status requests / Now**
- **E-20** A task owner who has been demoted to **guest** can still accept a request; the header gets written. The accept route only checks login plus ownership (`main:2388-2412`) **[SUSPECT]**. An assigned guest can also *create* requests (`main:2356`).
- **E-21** The owner changes the status directly to the requested one → the request is deleted on the next read (test `tests/test_now_and_requests.py:155-160`).
- **E-22** The target status is renamed → the request follows the new name. It is removed → the request is dropped (test `:171-186`).
- **E-23** Accepting when the target status has since disappeared → 409 and the request is deleted (`main:2393-2395`).
- **E-24** A second request from the same requester replaces the first (test `:145-152`).
- **E-25** A requester tries to accept their own request → 404 (test `:109`). A third party → 404, so the request's existence is not revealed.
- **E-26** The 21st Now entry → 409. Re-adding an existing entry → no-op with the original `started_at` (test `:57-70`).
- **E-27** A Now task is deleted → the row is purged on the next read (test `:73-78`). A task id that is later reused (E-60) would resurrect it. **[SUSPECT]**
- **E-28** Stale cleanup is a side effect of GET `/api/me/requests` and `/api/me/now`: reads delete rows.

**Folders and ACLs**
- **E-30** Writing into a non-existent folder (upload, create note, move) creates the directory implicitly, with **no `folder.yml`** (no owner). Anyone can then claim it through settings or rename it (`main:1084,498-499,1650`; `cfg:428`).
- **E-31** ACLs are not inherited. A restricted folder `a` with an unconfigured `a/b`, or a write into `a/new` by path, is open to any editor (`perm:76-78` reads only the target folder). **[SUSPECT]**
- **E-32** Creating a folder at a path that already exists overwrites its `folder.yml`. The creator becomes the owner and `users` resets to `[]`, which bypasses the previous owner's restriction. This needs only **F** on the parent (`main:468-473`). **[SUSPECT]**
- **E-33** Deleting a folder that contains other people's notes → 403 listing the ids, all-or-nothing. A folder that contains **only** other people's attachments or highlights, or is empty but owned by someone else, **can** be deleted by any editor (`main:510-522,549-557`). **[SUSPECT]**
- **E-34** Renaming a folder onto an existing name → 409 (test `tests/test_folder_rename.py:125-132`). A case-only rename is allowed. A submodule folder, or a folder containing one, → 400.
- **E-35** Folder names keep spaces; runs of whitespace collapse to one (test `:93-99`). The segments `.` and `..` become `-` and `--`. They are not dropped, despite the docstring at `main:381-382` (verified: `_sanitize_relpath('../..') == '--/--'`). No traversal is possible.
- **E-36** Moving a reading note out of its PDF's folder: the PDF no longer has a reading note (the match is by folder and `pdf:`, `main:1232-1237`), and the next "Start reading" creates a second note. Two notes with the same `pdf:` in one folder → the first index row wins.
- **E-37** Moving a note to the folder it is already in → no-op, no commit.

**Items: create, header, delete**
- **E-40** A status that is not in the project's list (create `status`, header `status`, or `null`) is accepted (`main:1631,1766`). Such a task disappears from every board, because the client renders only known statuses (`js:3391-3398`). **[SUSPECT]**
- **E-41** A parent that is not a task → 400 "Main task must be a task" (`main:1510-1511`). A non-existent parent → 400. A note's parent ("Related task") follows the same rule. In a KB every parent fails (there are no tasks).
- **E-42** A task may be its own parent, and cycles are possible (not checked). A self-parented item can never be deleted, because it has a child, itself, until its parent is cleared (`main:1840-1842`). **[SUSPECT]**
- **E-43** In a research project, a `kind: task` set to `parent: null` → 400 (test `tests/test_research_workflow.py:262-267`). Changing an investigation with tasks to an artifact → 409 (test `:268`).
- **E-44** A legacy orphan task (no parent) in a research project can still change status, because the parent rule is checked only when kind or parent changes (`main:1749-1754`; test `:271-281`).
- **E-45** A header save that omits fields clears them (full replace). This bites API clients and any UI path that rebuilds the header. Research fields are the exception (§2.3). Test `:251-259`.
- **E-46** Evidence that is not an investigation → 400 (test `:243-248`). Duplicate evidence ids are de-duplicated.
- **E-47** Workflow on → off: investigations and artifacts keep `kind` but now use the plain `statuses:` list. Their statuses (`outcome`, `drafting`…) usually do not exist there, so they disappear from the board. Every later status-list save for the task kind then fails with **409** ("N task(s) are still in 'outcome'"), because unknown current statuses are treated as removed (`main:2559-2566`). **[SUSPECT]**
- **E-48** Creating a task in a project whose members are exactly `[creator]` auto-assigns the creator. The personal project and a freshly created project before members are added both qualify (`main:1607`).
- **E-50** Deleting an item that is the `parent` of anything (a task or a note) → 409. Deleting an investigation cited only as `evidence` → allowed, leaving dangling evidence that the client shows as a raw id (`js:1463`).
- **E-51** Deleting a PDF: its highlights go too; its reading note stays, with `pdf:` pointing at nothing (`main:1123-1128`).
- **E-52** Renaming an item to an existing filename in the same directory → 409. Renaming a task is allowed by the API (UI-hidden). A case-only rename on a case-insensitive filesystem → 409 (no `samefile` check, unlike folders, `main:1800` vs `618`).
- **E-53** Moving a task to a folder by a non-owner → 403. By the owner → 400 (`main:486-489`).

**Concurrency / versioning**
- **E-55** Save with a stale `base_version`: a clean three-way merge (`merged:true`), or 409 with conflict markers on overlap, or 409 "reload" if the base blob is gone (`main:1689-1711`). Covered for submodules by tests `tests/test_submodule_browse.py:150-181`.
- **E-56** Save with **no** `base_version` → last write wins, silently (`main:193,1689`).
- **E-57** An unchanged save (identical bytes) → no commit, no event, the version returned unchanged (`main:1726`).
- **E-58** Restore is a body save: if a concurrent edit happened after the restore point it merges or conflicts. The header is not restored.
- **E-59** A submodule push rejected by Forgejo → 409; the local commit is rolled back and the checkout re-mirrors the remote (test `:184-194`).

**IDs**
- **E-60** The next id is max+1 among the currently indexed ids for that type and year. Deleting the highest id makes it **reusable**. Now rows, requests, or `[[refs]]` that pointed at the deleted item then point at the new one (`app/index.py:133-145`). **[SUSPECT]**
- **E-61** IDs are per scope. The same id can exist in two projects; Now and requests key on (project, task_id).

**Unicode and naming**
- **E-65** Project and KB slugs are ASCII-only: `"Ação Coral"`→`a-o-coral`, `"日本"`→`untitled` then `untitled-2`… The display name keeps the original (`cfg:528-530`).
- **E-66** Folder, item, attachment and template names keep Unicode letters (Python's `\w` is Unicode-aware): `"Relatório final!"`→`Relatório-final`, `"Ação final.PDF"`→`Ação-final.pdf`. Attachment links are percent-encoded when rewritten (`main:576,1174`).
- **E-67** Submodule repo names embed the folder path (spaces and `/` become `-`, Unicode kept), which Forgejo may reject (`main:655-657`). Submodule note filenames created from the UI are ASCII slugs **[CLIENT-ONLY]**. Uploads into a submodule keep Unicode and spaces (`main:1050`).
- **E-68** OIDC-provisioned usernames are ASCII (`[^a-z0-9._-]`→`-`, empty→`user`) (`cfg:775`).
- **E-69** Status names allow Unicode letters (`\w`), 1–30 chars, and are compared case-insensitively for duplicates (`cfg:44,226-229`).

**Archived and deleted scopes**
- **E-70** An archived project stays fully writable (no write guard anywhere). Its tasks are hidden from My tasks and To-close but **still shown in Now** (`main:2233-2251` does not check archived).
- **E-71** Archiving a personal project → 400.
- **E-72** Deleting a scope with the wrong name in `confirm` → 400; a guest or editor → 403; a personal project → 400 (`tests/test_scope_deletion.py`).
- **E-73** Deleting a locked encrypted project needs no password; an open one is discarded, not resealed (tests in the same file).
- **E-74** Another user viewing a scope that gets deleted is sent to Home by the `scope_deleted` event. A request already in flight from them gets 404.

**Templates / misc**
- **E-75** A template named at create time that does not exist in the kind's folder → 404 (`main:1594-1595`). A research-project task looks in `investigation/` or `artifact/` for those kinds, so a `task/` template name used with `kind: investigation` → 404.
- **E-76** Any logged-in user, guests of every scope included, can overwrite any global template (`main:2092-2099`).
- **E-77** A profile photo has no server-side size limit (the 2 MB cap is client-only, `js:330`).

---

## 5. Rules that live only in the browser (rewrite must place them)

| # | Rule | js |
|---|---|---|
| C-1 | Title required on create; investigation required for a research `kind: task` (the server also enforces the latter) | 5975-5982 |
| C-2 | Kind change resets status to the new kind's first status (the server does not check status vs kind) | 1518-1521 |
| C-3 | An artifact header save sends `parent: null` | 1615 |
| C-4 | Drag handles only on own tasks and own notes | 3499, 5825, 5106 |
| C-5 | Priority sort inside buckets (stable, none last); Now not re-sorted | 3450-3459 |
| C-6 | Home due-date buckets (today / 1-6 days / others incl. overdue); default tab | 2809-2818, 2844 |
| C-7 | "Show archived statuses" per viewer, in localStorage | 3356-3363 |
| C-8 | Now soft-limit warning (> 3) | 3036-3043, 2997 |
| C-9 | Autosave timings, conflict-marker pause, discard confirmation | 760-918 |
| C-10 | Presence heartbeat interval of 8 s | 974 |
| C-11 | Rename button only for notes | 1712 |
| C-12 | Profile photo ≤ 2 MB | 330, 363 |
| C-13 | Scope icon from a fixed list | 478 |
| C-14 | Transfer-owner candidates limited to members | 1722 |
| C-15 | Submodule note filename slug from the title | 6124 |
| C-16 | Template edit dialog disallows rename | 6028-6034 |
| C-17 | Status editor will not remove the last status | 2237 |
| C-18 | "Ask owner" control visible only to an assigned non-owner | 3185-3197 |
| C-19 | 423 → password prompt, de-duplicated per slug, retry once | 115-197 |
| C-20 | Orphan-task badge, research card lines (done/total) | 3405-3428 |
| C-21 | To-close tab hidden when empty | 2959 |

---

## 6. Doc-vs-code disagreements (summary)

1. Dev login: the docs say "dropdown"; the code takes any free-typed username with no server check (schema:372-377 vs `main:1973-1978`, `js:261-269`).
2. Archiving "changes exactly two things": it also hides the project from To-close (schema:144-157 vs `main:2140`).
3. Item rename "for knowledge": the API allows tasks too (schema:237 vs `main:1782-1807`).
4. Body-save refusal uses **409**, while the header refusal uses 403 (schema:344-352 vs `main:1682,1743`).
5. `_sanitize_relpath` docstring says `.`/`..` segments are dropped; they become `-`/`--` (`main:381-382`).
6. Schema lists 4 knowledge templates; `reading.md` is a fifth (schema:254-269 vs `templates/knowledge/reading.md`).
7. README "Implementation decisions" says standalone KBs have no membership restriction. That is outdated: KBs have the full roles model (README:210-212 vs `main:254-272`).
8. Schema §Permissions: a guest "can never write, full stop". Accepting a status request as a guest owner, unlocking, Now and requests are exceptions (`main:2388,2746,2260,2356`).
9. Schema: deleting a folder requires owning every note. Attachments, highlights and empty folders of others are not protected (`main:510-557`).
