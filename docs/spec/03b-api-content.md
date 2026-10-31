# 3b. HTTP API: content (items, folders, attachments, reader, submodules, events)

Source of truth: `app/main.py` (routes at 2768–3374, helpers at 275–1875), plus
`app/permissions.py`, `app/events.py`, `app/index.py`, `app/storage.py`,
`app/git_store.py`, `app/config.py`, `app/submodules.py`, `app/highlights.py`,
`app/bib.py`, `app/vault.py`. Line numbers refer to the current tree.
`docs/design/schema.md` was cross-checked; disagreements are listed in §12.

---

## 0. Conventions common to every content route

### 0.1 Scopes
Every content route exists twice, with identical semantics except where §11 says otherwise:

| scope | prefix | scope dir | SSE channel | auth deps |
|---|---|---|---|---|
| project | `/api/projects/{slug}` | `workspace/projects/{slug}` (`config.project_dir`) | `project:{slug}` | `require_project_access` / `require_project_editor` |
| note base ("kb") | `/api/knowledge-bases/{slug}` | `workspace/knowledge-bases/{slug}` (`config.kb_dir`) | `kb:{slug}` | `require_kb_access` / `require_kb_editor` |

Inside a scope: tasks live in `tasks/{file}.md`; notes ("knowledge") live under the
**notes root** `knowledge/` (`_notes_root`, main.py:278), possibly in nested folders.

### 0.2 Auth dependencies (main.py:226–272)
- `get_current_user` (226): session cookie `user` (Starlette `SessionMiddleware`, signed, `same_site=lax`). Missing → **401** `{"detail":"Not logged in"}`.
- `require_project_access` (233): **404** `"Project not found"` if slug not a directory under `projects/`; **403** if the project has a non-empty `members:` map and the user is not in it. Empty members = open to every logged-in user.
- `require_project_editor` (248): access + role ∈ {admin, editor}; otherwise **403** `"'{user}' has guest (read-only) access to project '{slug}'"`.
- KB equivalents (254–272): same, messages say "Note base not found" / "note base".
- Role resolution (`config.get_role`, config.py:306): no members configured → everyone is `admin`; member → their role; (non-member can't get past access check).
- "Access" below = any member incl. guest. "Editor" = editor or admin.

### 0.3 Locked (encrypted) projects
Any helper that calls `config.resolve_scope`/`resolve_content_dir` on an encrypted project with no open decrypted copy raises `vault.ProjectLocked` → global handler (main.py:77) returns **423** `{"locked": true, "slug": "<slug>", "detail": "Project '<slug>' is locked."}`. Never applies to note bases. Routes that never resolve the scope (presence, events) do **not** return 423. Touching content bumps the project's idle timer (`vault.active_dir`, vault.py:104).

### 0.4 Error body format
FastAPI default: `{"detail": <string or object>}`. Pydantic body/param validation failures → **422** (FastAPI default) — e.g. `CreateRequest.type` not in `task|knowledge`, missing required fields, wrong types.

### 0.5 Write serialization and git
- Every mutating helper holds one process-wide `threading.Lock` (`git_store.LOCK`, git_store.py:35) across read→check→write→commit.
- Commit = `git add -A` of the **whole git root** + commit (git_store.py:96). Git root = `workspace/` for note bases and unencrypted projects; the live decrypted dir for an unlocked encrypted project (config.py:482).
- Author/committer = `Actor(full_name or username, "{username}@praxis.local")` (git_store.py:61) — display name from the user's profile at commit time.
- `commit_all` returns `None` when nothing changed; most routes publish SSE only when a commit was actually created.

### 0.6 Archeion mirror side effect
After the helper returns successfully, most mutating **project** routes call `_mirror_project_to_archeion(slug, user, message)` (main.py:329; no-op for encrypted projects or when env not configured) and **kb** routes call `_mirror_kb_to_archeion` (347; mirror repo name `kb-{slug}`). It runs synchronously inside the request, outside `LOCK`, best-effort (never raises). The mirror message per route is listed in each route's table. Exceptions (no mirror) are called out explicitly.

### 0.7 SSE `item_changed` event
`_publish_item_changed(scope_dir, item_id, by)` (main.py:318) publishes `{"type":"item_changed","id":<item id or null>,"by":<username>}` on the scope channel. See §8.

### 0.8 Sanitizers (exact behavior, verified empirically)
- **`_sanitize_relpath(raw)`** (main.py:378) — folder paths. Split on `/`; per segment: collapse whitespace runs to one space, strip, then replace every char not in `[\w\- ]` (Unicode `\w`) with `-`; drop empty segments; join with `/`. Spaces are kept. Examples: `"a//b/"→"a/b"`, `"Lab  meetings/2026 Q1"→"Lab meetings/2026 Q1"`, `"ação/b"→"ação/b"`, `"../x"→"--/x"`, `"a/./b"→"a/-/b"`. **Note:** the `p != "." and p != ".."` filter is dead code — dots are already replaced by `-` before the check, so `..` becomes a folder literally named `--` (no traversal possible, but the docstring's "dropped" claim is false).
- **`_sanitize_filename(raw)`** (main.py:793) — attachment names. `stem, _, ext = raw.rpartition(".")`; stem = `re.sub(r"[^\w-]", "-", (stem or raw).strip()) or "file"`; result `f"{stem}.{ext.lower()}"`. Examples: `"Vaswani 2017.pdf"→"Vaswani-2017.pdf"`, `"a.b.PDF"→"a-b.pdf"`, `".pdf"→"-pdf.pdf"`. Bug: a name with no dot yields `"noext.noext"` (unreachable via upload because extension is allowlisted; rename always appends ext).
- **Item file rename** (main.py:1796): `re.sub(r"[^\w-]", "-", filename.strip()).strip("-")`, then `+ ".md"`. `"foo.md"` → `foo-md.md`.
- **Submodule upload name** (main.py:1050): `re.sub(r"[^\w.\- ]", "-", basename).strip(" .")` (spaces and dots kept).
- **`_refuse_inside_submodule(root, safe_path)`** (main.py:389): **400** `"That folder is a git repository — add to it from its own folder view."` if `safe_path` equals a registered submodule path or starts with `key + "/"`. Registry = `knowledge/.submodules.yml` (config.py:435).

### 0.9 Permission rules (permissions.py)
- `check_body_save(meta, type, user)` (28): owner → allowed. Task: only users in `assigned_to`. Knowledge: if `assigned_to` empty → anyone (who passed the editor gate); else only listed users.
- `check_header_save(meta, user)` (49): owner only.
- `check_folder_write(folder_meta, role, user)` (56): admin → allowed; `users` empty/missing (incl. no `folder.yml`) → allowed; else allowed iff user is folder `owner` or in `users`. Denial reason: `"Only {owner} and {users} can write in this folder."`. Only the **immediate** target folder's `folder.yml` is consulted — not ancestors.

---

## 1. Tags

### GET `/api/projects/{slug}/tags` (main.py:2768) · GET `/api/knowledge-bases/{slug}/tags` (3107)
- Auth: access (guest OK).
- Response: sorted array of unique strings — union of `tags` of every indexed item (tasks and notes) in the scope (`index.list_tags`, index.py:126). Example `["ml","nlp"]`.
- Errors: 401/403/404 (auth), 423 (locked project).
- Side effects: none.

---

## 2. Folders

Folder metadata:
- Normal folder: `knowledge/<path>/folder.yml` `{owner, type: "normal", users: [...]}` (config.py:408–432). May be absent (legacy / auto-created dirs) → treated as `{}`.
- Submodule folder: entry in `knowledge/.submodules.yml` `{<path>: {owner, remote}}` (config.py:435–463); nothing praxis-owned inside the folder.

Folder entry shape (`_folder_info`, main.py:403):
```json
// normal
{"path": "drafts/old", "owner": "owen", "type": "normal", "users": [], "remote": null}
// submodule
{"path": "repo", "owner": "owen", "type": "submodule", "users": [],
 "remote": "https://archeion.example/org/project-x-repo.git",
 "remote_ssh": "git@archeion.example:org/project-x-repo.git"}
```
(`owner` null and `type` "normal" when no folder.yml; `remote_ssh` key only on submodule entries.)

### 2.1 GET `.../folders` (project 2773, kb 3112)
- Auth: access.
- Response: flat array of folder entries for **every directory** under `knowledge/` (recursive, sorted by path), including empty dirs and dot-dirs; does not descend into a directory containing `.git` (a submodule checkout), but lists the submodule folder itself (`_list_folders`, 426). `[]` if `knowledge/` missing.
- Errors: auth, 423.

### 2.2 POST `.../folders` — create (project 2778, kb 3117)
- Auth: editor.
- Body `FolderRequest` (106): `{"path": str}` relative to notes root, may be nested.
- Behavior (`_create_folder`, 454):
  1. `safe_path = _sanitize_relpath(path)`; empty → **400** `"Invalid folder path."`.
  2. 423 if locked.
  3. `_refuse_inside_submodule` → **400**.
  4. `check_folder_write` against the **immediate parent's** `folder.yml` (root → `{}` → always allowed) → **403** with reason.
  5. `mkdir -p`, touch `.gitkeep`, **overwrite** `folder.yml` with `{owner: acting_user, type: "normal", users: []}`.
  6. Commit `"Create folder {safe_path}"`; SSE `item_changed` id=null if committed.
- Response: folder entry of `safe_path` (200).
- Mirror: `"Create folder {req.path}"` (raw path).
- Notes: **POSTing an existing folder path silently re-owns it and resets its `users` ACL** (no 409). Intermediate parents created by `mkdir -p` get no `folder.yml`. Test: `test_folder_names_keep_their_spaces` (tests/test_folder_rename.py:18); refusal inside submodule `test_workspace_routes_refuse_to_write_inside_a_submodule_folder` (test_submodule_browse.py:262).

### 2.3 DELETE `.../folders/{folder_path:path}` — delete or unlink (project 2785, kb 3131)
- Auth: editor.
- Dispatch (`_delete_folder_or_unlink`, 760): if sanitized path is a registered submodule → **unlink** (§2.3b); else **delete** (§2.3a).
- Mirror: `"Delete folder {folder_path}"` in both cases.

**2.3a Delete normal folder** (`_delete_folder`, 525):
1. empty path → **400** `"Invalid folder path."`; 423.
2. not a directory → **404** `"Folder not found."`.
3. Every **note** in the subtree (index items with `folder == path` or starting `path/`) must be owned by the actor; else **403** `"Can only delete a folder if you own every note inside it — not the owner of: id1, id2."` (sorted ids). All-or-nothing, checked up front.
4. `rmtree` the folder (notes, subfolders, attachments, `.attachments.yml`, `.highlights.yml`, `folder.yml`), `index.rebuild_scope`, commit `"Delete folder {safe_path}"`, SSE id=null if committed.
- Response `{"path": safe_path}`.
- Not checked: ownership of **attachments**, **highlights**, or **subfolders** (folder.yml owner) inside — those of other users are deleted silently. No `_refuse_inside_submodule`: a path *inside* a submodule checkout (e.g. `repo/sub`) is rmtree'd locally (restored on next sync_checkout hard reset); a folder that *contains* a nested submodule loses its checkout and gitlink but its `.submodules.yml`/`.gitmodules` entries remain (inconsistent state).
- No test covers delete folder.

**2.3b Unlink submodule folder** (`_unlink_submodule_folder`, 773):
- Any editor (no ownership rule). 404 `"This isn't a submodule folder."` if not registered (unreachable through dispatch).
- `git submodule deinit -f`, `git rm -f`, rmtree checkout, drop empty `.gitmodules` (git_store.py:179); remove registry entry; commit `"Unlink submodule folder {p} (repo kept on Forgejo)"`; SSE id=null **unconditionally**. Forgejo repo never deleted.
- Response `{"path": safe_path}`.

### 2.4 PUT `.../folders/{folder_path:path}/settings` — write ACL (project 2792, kb 3138)
- Auth: editor.
- Body `FolderSettingsRequest` (110): `{"users": [str]}` default `[]` — full replace.
- Behavior (`_update_folder_settings`, 629): path sanitized (empty → notes root itself, reachable as `.../folders//settings` since Starlette `path` converter matches `.*`); 423; not a dir → **404** `"Folder not found."`; registered submodule → **400** `"A submodule folder has no write-user list — anyone with editor access can push."`; folder has an `owner` and actor is neither owner nor scope admin → **403** `"Only {owner} (or an admin) can change this folder's settings."`. Then `set_folder_users` (config.py:423): `owner` set to actor if absent (first configurer becomes owner, even an admin), `type` default "normal", `users` replaced (no membership validation, no dedupe). Commit `"Update settings for folder {p}"`.
- **No SSE event** published.
- Response: folder entry.
- Mirror: `"Update settings for folder {folder_path}"`.
- No test.

### 2.5 PUT `.../folders/{folder_path:path}/name` — rename in place (project 2801, kb 3145)
- Auth: editor.
- Body `FolderRenameRequest` (118): `{"name": str}` — new last segment only (any `/` replaced by space before sanitizing; never moves to another parent).
- Behavior (`_rename_folder`, 586), in order:
  1. `safe_path`, `new_name = _sanitize_relpath(name.replace("/", " "))`; either empty → **400** `"Invalid folder name."`. `new_path = parent + "/" + new_name`.
  2. 423; not a dir → **404** `"Folder not found."`.
  3. `new_path == safe_path` → 200 with current entry, no write.
  4. Folder is or is inside a submodule → **400** (refuse_inside_submodule); folder **contains** a submodule → **400** `"This folder holds a git repository folder — it can't be renamed."`.
  5. Folder `owner` set and actor not owner and not admin → **403** `"Only {owner} (or an admin) can rename this folder."` (no folder.yml → anyone with editor).
  6. Target exists and is not the same dir (case-only rename allowed on case-insensitive FS) → **409** `"A folder named {new_name} already exists there."`.
  7. Rename dir (notes, attachments, sidecars, subfolders move with it); **rewrite attachment links** in every `.md` of the scope (§2.7); `index.rebuild_scope`; commit `"Rename folder {old} to {new}"`; SSE id=null if committed.
- Response: folder entry for `new_path`.
- Mirror: `"Rename folder {folder_path}"`.
- Tests: tests/test_folder_rename.py:27 (notes/subfolders move, link rewrite to `folder=Final%20papers%2Fold`, item `folder` updated), :50 (409), :60 (403 non-owner editor).

### 2.6 POST `.../folders/{folder_path:path}/submodule` — convert to git submodule (project 2808, kb 3152)
- Auth: editor. No body.
- Behavior (`_convert_folder_to_submodule`, 688), in order:
  1. empty path → **400** `"The notes root itself can't become a submodule."`.
  2. Project with a vault (encrypted, locked or not) → **400** `"Submodule folders aren't supported in an encrypted project."`.
  3. not a dir → **404**; already registered → **400** `"This folder is already a submodule."`.
  4. Any note in subtree not owned by actor → **403** `"Can only convert a folder to a submodule if you own every note inside it — not the owner of: …"`.
  5. `submodules.create_submodule_repo(repo_name)` — repo name `"{project|kb}-{slug}-{path with '/' and ' ' → '-'}"` (655); private repo in `PRAXIS_SUBMODULES_ORG`, seeded with one empty commit, default branch protected. Not configured / Forgejo error → **400** with the SubmoduleError message.
  6. Existing children except `.gitkeep`, `folder.yml`, `.attachments.yml` are copied into a temp clone and pushed as `"Initial content from {path}"` authored `Actor(username, username@praxis.local)` (note: `.md` notes with their frontmatter, PDFs/images and `.highlights.yml` all go into the repo; attachment ownership index is dropped).
  7. `git rm -r` folder, `git submodule add --force <admin url>` then rewrite recorded URL to the public clean URL (credentials never committed — test_submodule_credentials.py:11), register in `.submodules.yml` `{owner: actor, remote: public_url}`, sync Forgejo collaborators (read for all members, write for editor/admin), `index.rebuild_scope`, commit `"Convert folder {p} to a submodule"`, SSE id=null **unconditionally**.
- Response: submodule folder entry.
- Mirror: **project route: none**; kb route: `"Convert folder {folder_path} to submodule"`.
- Failures in steps 6–7 (git errors) are uncaught → **500**, possibly leaving a half-converted folder. Does not refuse converting a subfolder of an existing submodule checkout or a folder that contains a submodule.

### 2.7 Attachment-link rewriting
- Folder rename (`_rewrite_attachment_links`, 564–583): regex `(/attachments/[^?\s)"']+\?folder=)([^)\s"'&#]*)` over the raw text (frontmatter included) of **every** `.md` in the scope (`storage.all_files`, skipping submodule checkouts). The `folder` value is percent-decoded; if it equals the old path or starts with `old/`, it is replaced by `quote(new + rest, safe="")` (so `/`→`%2F`, space→`%20`). Rewrites files owned by anyone, in tasks too; the URL's scope prefix/slug is **not** checked, so a link to another scope's attachment with a matching folder name is also rewritten.
- Attachment rename (main.py:1134–1181): regex `(/attachments/)([^/?\s)"']+)(\?folder=)([^)\s"'&#]*)`; rewritten when decoded filename == old name **and** decoded folder == the attachment's sanitized folder. New name is `quote(new_name, safe="")`; folder part kept verbatim.
- Only links in the form `/attachments/{file}?folder={path}` (as the client builds them, app.js:3575 `attachmentUrl`) are recognized; `?folder=` must be the first query param.

---

## 3. Items

Item file: YAML frontmatter + markdown body (python-frontmatter). Item identity = frontmatter `id`, looked up via the SQLite index (`index.find_path_by_id`, index.py:119) — never by filename.

### 3.1 Item list entry shape (`index._item_data`, index.py:54)
Every frontmatter key, as stored, plus four computed keys:
- `path`: relative to the scope's content dir, e.g. `"knowledge/drafts/knowledge-2026-003.md"`, `"tasks/task-2026-001.md"`.
- `title`: first non-empty body line with leading `#`s stripped (fallback: id) (storage.py:59).
- `excerpt`: ≤160 chars of the body after the title line with `#`, `**`, `__`, `*`, `_`, `` ` `` removed, `…` appended when truncated (storage.py:67).
- `folder`: for `type: knowledge` the dir relative to `knowledge/` (`""` = root); always `""` for tasks.
Dates are serialized as strings (`json.dumps(default=str)` → `"2026-10-26"`).

Example:
```json
{"id":"task-2026-004","type":"task","parent":null,"owner":"owen","tags":["ml"],
 "assigned_to":["ana"],"created":"2026-10-20","updated":"2026-10-26",
 "status":"in_progress","due_date":null,"priority":"high",
 "kind":"task","path":"tasks/task-2026-004.md","title":"Train baseline",
 "excerpt":"Summary Notes …","folder":""}
```
Reading notes additionally carry `pdf`, `bibtex`, `bib_source`; research items `kind`, `hypothesis`, `proof_criterion`, `artifact_type`, `evidence`.

### 3.2 GET `.../items` (project 2968, kb 3303)
- Auth: access. Response: array of list entries for every indexed `.md` in the scope (all of `tasks/` and `knowledge/`, recursively, excluding submodule checkouts). **Order unspecified** (SQLite row order). Errors: auth, 423.

### 3.3 GET `.../items/{item_id}` (project 2973, kb 3308)
- Auth: access.
- Response (`_get_item`, 1467):
```json
{"id":"knowledge-2026-003",
 "metadata": { ...all frontmatter... },
 "body":"# Plan\n\n## Summary\n…",
 "filename":"knowledge-2026-003",          // file stem (may differ from id after rename)
 "version":"9f2c…",                         // see 3.6; null if file not committed at HEAD
 "permissions":{"can_edit_body":true,"can_edit_header":true,"can_rename":true,
                "can_transfer_owner":true,"can_move":true,"can_delete":true}}
```
- `permissions` = scope editor-or-admin AND: body → `check_body_save`; header → owner; rename/transfer/delete → owner; move → owner and `type == knowledge`.
- Errors: **404** `"Item not found"`, auth, 423.

### 3.4 POST `.../items` — create (project 2978, kb 3313)
- Auth: editor. KB route first rejects `type != "knowledge"` → **400** `"Standalone knowledge bases only hold knowledge items, not tasks"` (3315).
- Body `CreateRequest` (170):

| field | type | default | notes |
|---|---|---|---|
| `type` | `"task"\|"knowledge"` | required | 422 otherwise |
| `title` | str | `""` | becomes body H1; blank → item id |
| `template` | str\|null | null | file name under `templates/{dir}/` |
| `assigned_to` | [str] | `[]` | not validated against members |
| `tags` | [str] | `[]` | free strings |
| `due_date` | str\|null | null | tasks only, not validated |
| `priority` | str\|null | null | tasks only; `urgent\|high\|normal\|low` (case-insensitive, trimmed) |
| `status` | str\|null | null | tasks only; **not validated** against the board |
| `parent` | str\|null | null | must be an existing **task** |
| `folder` | str\|null | null | notes only — folder under `knowledge/` |
| `kind` | `investigation\|task\|artifact`\|null | null | research projects, tasks only |
| `hypothesis`, `proof_criterion` | str\|null | null | research |
| `artifact_type` | str\|null | null | `paper\|patent\|release` |
| `evidence` | [str]\|null | null | ids of investigations |

- Behavior (`_create_item`, 1578), under LOCK, in order:
  1. `parent` given → must exist (**400** `"Main task '{id}' not found."`) and be `type: task` (**400** `"Main task must be a task, not a knowledge item."`) (`_check_parent_is_task`, 1501).
  2. Research mode = project scope AND `type == task` AND project `workflow: research`. Then `kind = req.kind or "task"`; a `kind: task` needs `parent` (**400** `"A task must belong to an investigation — pick one."`) which must be an investigation (**400** `"A task's parent must be an investigation."`) (1524).
  3. **ID generation** (`index.next_id`, index.py:133): `"{type}-{YYYY}-{NNN}"` — type is `task` or `knowledge` (research kinds still `task-`), YYYY = server's current year, NNN = (max numeric suffix among indexed ids in this scope with that prefix) + 1, zero-padded to ≥3 digits. Per scope, per type, per year. Ids of a deleted highest item are **reused**.
  4. Body: `template` → `templates/{config.template_dir_for(type, kind)}/{template}` (`investigation`/`artifact` for those research kinds, else `task`/`knowledge`); missing → **404** `"Template not found: {dir}/{name}"`. The name is **not sanitized** (path traversal: `../../…` reads arbitrary files into the body). No template → `"# {Untitled}\n\n## Summary\n\n## Notes\n"` (config.py:36).
  5. `_apply_title` (1566): if the body's first line starts with `#`, it becomes `# {title}`; else `# {title}\n\n` is prepended (`# {title}\n` for an empty body). Title = `req.title.strip() or item_id`.
  6. Solo-project default: task with empty `assigned_to` in a project whose members are exactly `[owner]` → `assigned_to = [owner]`.
  7. Metadata: `id, type, parent, owner=actor, tags, assigned_to, created=today, updated=today`; research fields via `_apply_research_fields` (1536): `kind`; `hypothesis`/`proof_criterion` trimmed, dropped when blank; `artifact_type` lower-cased, must be in ARTIFACT_TYPES (**400** `"Invalid artifact type: …"`), dropped when blank; `evidence` deduped, each must be an investigation task (**400** `"Evidence must be an investigation: …"`). Tasks also get `status = req.status or first status of the board` (project: `config.get_statuses(slug, kind or "task")`; no project: `DEFAULT_STATUSES[0]`="proposal"), `due_date`, and `priority` if given (invalid → **400** `"Invalid priority: …"`). Knowledge never gets status/due_date/priority; research fields are ignored for knowledge and for non-research projects.
  8. Destination: tasks → `tasks/` (`folder` ignored). Knowledge → `knowledge/` or, when `folder` given, `knowledge/{_sanitize_relpath(folder)}` after `_refuse_inside_submodule` (**400**) and `check_folder_write` on that folder's `folder.yml` (**403**); the folder is created (`mkdir -p`, no `folder.yml`) if missing. Root placement is never folder-checked.
  9. Write `{id}.md`, reindex, commit `"Create {type} {id}"` authored by owner; SSE id=item id if committed.
- Response 200: `{"id":"task-2026-005","path":"tasks/task-2026-005.md"}` (path relative to content dir).
- Mirror: `"Create {id}"`.
- Tests: test_item_creation.py:20/28/37/55 (title H1, default body, template placeholder replaced, missing title → id); test_priority.py:28/48 (priority set / 400); test_research_workflow.py:35/45/57 (parent rules, per-kind first status, evidence 400); test_submodule_browse.py:262 (folder inside submodule → 400).

### 3.5 PUT `.../items/{item_id}` — body save (project 2985, kb 3322)
- Auth: editor.
- Body `SaveRequest` (189): `{"body": str, "base_version": str|null}`. Carries **no header**; frontmatter is never changed except `updated`.
- Behavior (`_save_item`, 1661), under LOCK:
  1. not found → **404** `"Item not found"`.
  2. `check_body_save` fails → **409** (not 403!) with **string** detail, e.g. `"You're neither the owner nor in assigned_to for this task (owen/['ana'])."`.
  3. `current_version` = blob sha at HEAD of the file (3.6).
  4. **3-way merge** iff `base_version` truthy AND `current_version` not null AND they differ:
     - base body = body of blob `base_version`, ours = body of blob `current_version`, theirs = request body; merge via `git merge-file -p` (labels "current version" / "base version" / "your edit").
     - base blob unreadable (gone/garbage) → **409** `{"detail":{"conflict":true,"reason":"Someone else saved this note and the version you started from is gone — reload to see the latest.","current_body":"<on-disk body>","version":"<current>"}}`; nothing written.
     - overlapping hunks → **409** `{"detail":{"conflict":true,"reason":"Someone else edited this note at the same time. Resolve the conflict markers below and save again.","merged_body":"<text with <<<<<<< current version / ======= / >>>>>>> your edit markers>","version":"<current>"}}`; nothing written.
     - clean → body = merged text, `merged=true`.
     - `base_version` omitted/null, or file not committed → **last-write-wins**, no merge.
  5. Write body, `updated = today`, reindex (title/excerpt recomputed from new body), commit `"Merge concurrent edits to {id}"` or `"Edit {id}"`; SSE id if committed.
- Response 200: `{"ok":true,"merged":false,"body":null,"version":"<new blob sha>"}`; when merged `{"ok":true,"merged":true,"body":"<merged body>","version":"…"}`. If nothing changed (identical bytes) `version` = previous version.
- Clients distinguish permission-409 (string detail) from conflict-409 (object with `conflict:true`) — app.js:854.
- Mirror: `"Save {id}"`.
- Caveats: version covers the whole file, so a concurrent **header-only** change forces the merge path; it merges trivially but reports `merged:true` (spurious "merged" banner). `git merge-file` output via GitPython loses the trailing newline. `base_version` passed unvalidated to `git cat-file -p`. No test covers workspace-item merge/conflict (only the submodule variant, §7.3).

### 3.6 What "version" is
`git rev-parse HEAD:<relpath>` in the scope's git root (git_store.py:109) — the **blob sha of the whole committed file** (frontmatter + body), not the body alone, and not a commit sha. `null` when the repo has no HEAD or the file isn't tracked. Because every app write commits, it changes on any body save, header save, owner transfer, reading-note reference update, or link rewrite; it does **not** change on file rename/move (same content blob). Returned by GET item, body save, reading view (`note_version`).

### 3.7 PUT `.../items/{item_id}/header` (project 2992, kb 3329)
- Auth: editor; item-level: owner only.
- Body `HeaderUpdateRequest` (196) — **full replace** of: `tags` ([str], default []), `parent` (str|null), `assigned_to` ([str], default []), and for tasks `status` (str|null), `due_date` (str|null), `priority` (str|null; null/blank removes the key). Research fields `kind`, `hypothesis`, `proof_criterion`, `artifact_type`, `evidence` default null = **leave unchanged**.
- Behavior (`_save_header`, 1733), in order:
  1. **404**; not owner → **403** `"Only the owner ({owner}) can edit the header."`.
  2. `parent` truthy → `_check_parent_is_task` (**400**). (No self-parent / cycle check.)
  3. Task in a research project: `new_kind = req.kind or old_kind`; only if kind or parent changed → `_check_task_parent` (**400**); turning an investigation into another kind while it has child `kind: task` items → **409** `"{n} task(s) belong to this investigation — move them first."`; then `_apply_research_fields` (**400** artifact_type/evidence).
  4. Overwrite `tags`, `parent`, `assigned_to`; tasks: `status` (no validation, `null` accepted and written), `due_date`, priority (**400** invalid). Knowledge silently ignores status/due_date/priority and research fields.
  5. `updated = today`, write, reindex, commit `"Update {id} header"`, SSE if committed.
- Response `{"ok": true}`.
- Mirror: `"Update {id} header"`.
- Tests: test_priority.py:36/48; test_research_workflow.py:65 (None keeps research fields), :76 (400 parent removal, 409 kind change), :85 (legacy task status change).

### 3.8 PUT `.../items/{item_id}/owner` — transfer (project 2999, kb 3336)
- Auth: editor; owner only → **403** `"Only the current owner can transfer ownership."`; **404**.
- Body `TransferOwnerRequest` (92): `{"new_owner": str}` — not validated (any string, non-member, same owner).
- Effect: `owner = new_owner`, `updated = today`, commit `"Transfer {id} to {new_owner}"`, SSE. Response `{"ok":true}`. Mirror `"Transfer {id} to {new_owner}"`. No test.

### 3.9 PUT `.../items/{item_id}/filename` — rename file (project 3006, kb 3343)
- Auth: editor; owner only → **403** `"Only the owner can rename this file."`; **404**.
- Body `RenameRequest` (96): `{"filename": str}` — basename without extension.
- Rule (`_rename_item_file`, 1782): `safe = re.sub(r"[^\w-]","-",filename.strip()).strip("-")`; empty → **400** `"Invalid filename."`; new path = same dir + `{safe}.md`; another file with that name exists → **409** `"A file named {name}.md already exists."`. Works for tasks and notes (id unchanged; links by id unaffected). Commit `"Rename {id} to {safe}"`, SSE if committed.
- Response `{"filename": "<new stem>"}`. Mirror `"Rename {id} to {req.filename}"` (raw). No test.

### 3.10 PUT `.../items/{item_id}/folder` — move note (project 2961, kb 3124)
- Auth: editor.
- Body `MoveRequest` (122): `{"folder": str}` — `""` = notes root.
- Behavior (`_move_item`, 479), in order: **404**; not owner → **403** `"Only the owner can move this note."`; not knowledge → **400** `"Only notes can be organized into folders."`; dest = `_sanitize_relpath(folder)`; inside submodule → **400**; `check_folder_write` on destination's `folder.yml` (root → `{}`) → **403** (source folder's ACL not checked); dest dir created if missing (no `folder.yml`); file with same name already in dest → **409** `"A file named {name} already exists there."`; rename file, reindex, commit `"Move {id} to {req.folder or '(root)'}"` (raw value), SSE if committed. Moving to the current folder is a no-op 200.
- Response `{"path": "knowledge/<dest>/<file>.md"}`. Mirror `"Move {id}"`. Test: only refusal (test_submodule_browse.py:262).

### 3.11 DELETE `.../items/{item_id}` (project 3013, kb 3350)
- Auth: editor; owner only → **403** `"Only the owner can delete this item."`; **404**.
- Any indexed item with `parent == id` → **409** `"Can't delete: {n} item(s) still have this as their main task."`. Not checked: `evidence` references, `[[id]]` links, a reading note's PDF.
- Effect: unlink file, drop from index, commit `"Delete {id}"`, SSE. Response `{"ok":true}`. Mirror `"Delete {id}"`. Test: tests/test_now_and_requests.py:73 (delete happy path).

### 3.12 GET `.../items/{item_id}/history` (project 3020, kb 3357)
- Auth: access. **404** if unknown.
- Response: newest-first array from `git log --follow` on the file (git_store.py:136): `[{"sha":"<40 hex commit>","author":"<git author name = full name or username>","date":"2026-10-26T14:03:11+00:00","message":"Edit task-2026-004"}]`. `[]` if no HEAD. Covers header and body commits (whole file). No test.

### 3.13 POST `.../items/{item_id}/history/{sha}/restore` (project 3025, kb 3362)
- Auth: editor.
- `_restore_item` (1859): **404** item; read file at `{sha}:{relpath}` (current path — fails if the file had a different path at that commit) → any error **404** `"That version could not be found."`. `sha` not validated (passed to `git show`). Then `_save_item(body=old body, base_version=current_version)` — so all of §3.5 applies (409 for non-body-editors), but since base == current there is **never** a merge: later edits are overwritten. Restores **body only**; header untouched; commit message is `"Edit {id}"`.
- Response: same as body save.
- Mirror: project `"Restore {id} to {sha[:8]}"`; **kb route: no mirror**. No test.

### 3.14 POST `.../items/{item_id}/presence` (project 3032, kb 3367)
- Auth: access (guests too). No body required (client sends `{}`).
- `events.touch_presence("{project|kb}:{slug}", item_id, user)` (events.py:39): record `now` for the user on that item; drop users whose last heartbeat is older than `PRESENCE_TTL = 20` s; publish `{"type":"presence","item_id":id,"users":[sorted, incl. caller]}` on the scope channel.
- Response `{"users": [sorted other users currently present]}`.
- Semantics: in-memory, per process; item existence not checked; no leave/unregister endpoint — a user disappears only after 20 s without heartbeat **and** someone else touching that item; never 423. Client heartbeats every 8 s while the editor is open (app.js:957–976). No test.

---

## 4. Attachments (PDF and images in normal folders)

Storage: file directly in `knowledge/<folder>/`; ownership sidecar `knowledge/<folder>/.attachments.yml` `{filename: {owner, uploaded: "YYYY-MM-DD"}}` (config.py:466). Folder is a **query/form param** `folder` (default `""` = notes root), always passed through `_sanitize_relpath`. Allowed extensions: `.pdf .png .jpg .jpeg .gif .webp .svg` (config.py:108). Max size `PRAXIS_MAX_UPLOAD_MB` (default 25 MiB) (config.py:105).

### 4.1 GET `.../attachments?folder=` (project 2813, kb 3159)
- Auth: access. Response: `[{"folder":"papers","filename":"attention.pdf","owner":"lia","uploaded":"2026-10-26"}]` — entries of that folder's index whose file still exists (not recursive). Unknown folder → `[]`. 423.

### 4.2 POST `.../attachments` — upload (project 2867, kb 3209)
- Auth: editor. `multipart/form-data`: `folder` (form, default ""), `file` (required).
- `_save_attachment` (1069), in order: extension (lower-cased `Path(filename).suffix`) not allowed → **400** `"Unsupported file type: {ext or '(none)'}. Allowed: PDF and images only."`; 423; inside submodule → **400**; `check_folder_write` on the folder's `folder.yml` (root uses a root `folder.yml` if one exists) → **403**; `mkdir -p` folder; body > max → **413** `"File too large (max 25 MB)."`; name = `_sanitize_filename(original or "upload")`, de-duplicated as `stem-2.ext`, `stem-3.ext`…; write file; index entry `{owner: actor, uploaded: today}`; commit `"Upload {filename} to {folder or '(root)'}"`; SSE id=null.
- Response `{"folder":"papers","filename":"attention.pdf"}`. Mirror `"Upload {filename}"`.
- Content is not sniffed/validated (extension only). Whole upload is read into memory. Tests: test_reading.py helper `_project_with_pdf`, test_submodule_browse.py:262 (400 in submodule).

### 4.3 GET `.../attachments/{filename}?folder=` (project 2876, kb 3218)
- Auth: access. `_attachment_disk_path` (1101): **404** `"Attachment not found."` unless the filename is in that folder's `.attachments.yml` **and** exists on disk.
- Response: the file, `Content-Type` from `mimetypes.guess_type` (fallback `application/octet-stream`), `Content-Disposition: inline`. No CSP / nosniff (unlike submodule-file — an uploaded SVG opened directly can run script).

### 4.4 PUT `.../attachments/{filename}/filename?folder=` — rename (project 2947, kb 3289)
- Auth: editor + `check_folder_write` (not owner-only).
- Body `RenameRequest`: `{"filename": str}`.
- `_rename_attachment` (1137), in order: 423; inside submodule → **400**; not indexed or missing → **404**; folder write → **403**; ext = original's lower-cased suffix; stem = trimmed input minus that ext if the input ends with it (case-insensitive); `new = _sanitize_filename(f"{stem or 'file'}{ext}")`; same as old → 200 no-op; exists in index or on disk → **409** `"A file named {new} already exists here."`. Then rename file, re-key `.attachments.yml` (owner/uploaded kept), re-key `.highlights.yml`, rewrite embed links in every scope `.md` (§2.7), set the reading note's `pdf:` to the new name (direct file write, bypassing header ownership; `updated` not bumped), rebuild index, commit `"Rename {old} to {new} in {folder or '(root)'}"`, SSE id = reading note id or null.
- Response `{"folder":…, "filename":"<new>"}`. Mirror `"Rename {old} to {new}"`.
- Test: test_reading.py:200 (`"Vaswani 2017.pdf"`→`Vaswani-2017.pdf`, old 404, reading note follows, embed rewritten, 409 on clash); :224 (highlights follow).

### 4.5 DELETE `.../attachments/{filename}?folder=` (project 2954, kb 3296)
- Auth: editor; uploader only.
- `_delete_attachment` (1111): 423; not indexed/missing → **404**; `owner != actor` → **403** `"Only whoever uploaded this file can delete it."` (admins too; no folder-write check; not refused inside submodule but unreachable there). Effect: delete file, index entry, its highlights (file removed when empty); commit `"Delete {f} from {folder or '(root)'}"`; SSE id=null. Reading note is **kept** with a dangling `pdf:`; embed links are not touched.
- Response `{"folder":…, "filename":…}`. Mirror `"Delete {filename}"`. Test: test_reading.py:224 (highlights file removed).

---

## 5. Reading a PDF (reference + reading note)

A **reading note** = the first indexed `type: knowledge` item in the same folder whose `pdf:` equals the attachment's filename (`_reading_note`, 1232). Any user who passes `check_folder_write` for the folder may create it or change its `bibtex`/`bib_source` — this bypasses the item's owner-only header rule by design.

Common precondition (`_pdf_path`, 1240): attachment must exist (§4.3 → **404**) and end in `.pdf` → else **400** `"Only a PDF has a reference and reading notes."`.

Reading view shape (`_reading_view`, 1253):
```json
{"folder":"papers","filename":"attention.pdf",
 "note_id":"knowledge-2026-007"|null, "note_version":"<blob sha>"|null,
 "bibtex":"@inproceedings{vaswani2017attention,\n  title={…},…}" | "",
 "bib_source":"Semantic Scholar"|"manual"|null,
 "record":{type,title,authors:[{given,family}],venue,volume,number,pages,year,publisher,doi,arxiv,key,source}|null,
 "citation":{"before":"Vaswani, A. … (2017). Attention is all you need. ","venue":"…","after":"."}|null,
 "hints":{"doi":…, "arxiv":"1706.03762", "title":…}}
```
(`record` = `bib.parse_bibtex(bibtex)`, `citation` = `bib.citation(record, exact=True)`, `hints` = `bib.extract_hints(pdf)` read from the PDF's first page on every call.)

`_write_reading_note` (1272) (used by all writes below): validate PDF; 423; inside submodule → **400**; folder write → **403**; if no note: new id via `next_id(…,"knowledge")`, body from `templates/knowledge/reading.md` (else default body) with `_apply_title(title or pdf stem)`, metadata `{id, type: knowledge, parent: null, owner: actor, assigned_to: [], tags: [], created, updated, pdf}` at `knowledge/<folder>/{id}.md`, message `"Start reading notes for {f}"`; else message `"Update the reference of {f}"`. If `bibtex` given: non-blank → `bibtex` (trimmed, written as YAML block `|`) + `bib_source` (given or `"manual"`); blank → both keys removed. Always `updated = today`; reindex; commit; SSE id=note id if committed.

| method + path (project line / kb line) | auth | body | behavior | errors | mirror msg |
|---|---|---|---|---|---|
| GET `.../attachments/{f}/reading?folder=` (2883/3225) | access | — | reading view | 404, 400 non-PDF, 423 | — |
| POST `.../attachments/{f}/reading?folder=` (2888/3230) | editor | — | create note if missing (idempotent), return view | 404, 400, 403 | `Start reading notes for {f}` |
| POST `.../reading/lookup?folder=` (2895/3237) | editor | `BibLookupRequest` (1204) `{"query": str\|null}` — DOI / arXiv id / title; empty = use PDF hints | network lookup outside LOCK (`bib.lookup`); no match → **404** `"No match found. Try the DOI, the arXiv id or the exact title."` (nothing created); else write note with title = `bib.sentence_case(record.title)` (only used on creation), `bibtex = bib.format_bibtex(record)`, `bib_source = record.source` | 404, 400, 403 | `Update the reference of {f}` |
| PUT `.../reading/bibtex?folder=` (2902/3244) | editor | `BibtexRequest` (1208) `{"bibtex": str}` ("" clears) | non-blank must parse (`@type{key, … title={…}`) else **400** `"Couldn't read that BibTeX — it needs at least @type{key, title={…}}."`; stored verbatim (trimmed), `bib_source="manual"`; clearing keeps the note | 400, 404, 403 | same |
| PUT `.../reading/reference?folder=` (2909/3251) | editor | `ReferenceRequest` (1217): `type` `inproceedings\|article\|preprint` (default article), `title` (required), `authors` `[{family, given=""}]`, `venue, volume, number, pages, year, publisher, doi, arxiv` (str, default "") | blank title → **400** `"A reference needs a title."`; authors with blank family dropped; digit-only year → int; bibtex = `bib.format_bibtex(record, exact=True)` (no sentence-casing), `bib_source="manual"` | 400, 404, 403 | same |

Tests: test_reading.py:102 (lookup creates note with template + `bibtex: |` block; second lookup updates same note), :132 (no match 404, nothing created), :142 (typed/cleared bibtex; 400 garbage), :156 (start idempotent; PNG → 400), :170 (fields written exactly; 400 blank title).

---

## 6. Highlights and annotated export

Storage: `knowledge/<folder>/.highlights.yml` keyed by PDF filename → list of marks in creation order; file deleted when it becomes empty (highlights.py:40-55). Colors: `yellow, green, blue, pink` (highlights.py:32-37). Coordinates: PDF points, origin bottom-left.

Mark shape (as returned, with computed `mine`):
```json
{"id":"a1b2c3d4","page":1,"rects":[[72.0,700.0,300.0,724.0]],"text":"Attention Is All You Need",
 "comment":"","color":"yellow","author":"lia","created":"2026-10-26","mine":true}
```

| route (project / kb) | auth | body | behavior / errors | mirror |
|---|---|---|---|---|
| GET `.../attachments/{f}/highlights?folder=` (2916/3258) | access | — | list for that PDF (404/400 via `_pdf_path`) | — |
| POST `.../attachments/{f}/highlights?folder=` (2921/3263) | editor + folder write | `HighlightRequest` (1358): `page` int, `rects` [[float×4]], `text`="", `comment`="", `color`="yellow" | color not in set → **400** `"Unknown color: {c}."`; `page<1`, rects empty or >500, any rect not 4 numbers → **400** `"A highlight needs a page and the rectangles it covers."`; then 404/400 PDF, 400 submodule, 403 folder write. Mark: id = 8 hex (`secrets.token_hex(4)`), rects rounded to 2 dp, text trimmed ≤2000 chars, comment trimmed, author = actor, created = today. Commit `"Highlight page {n} of {f}"`. Returns full list. | `Highlight {f}` |
| PUT `.../attachments/{f}/highlights/{id}?folder=` (2928/3270) | editor + folder write + author | `HighlightUpdate` (1366): `comment` str\|null, `color` str\|null (null = unchanged) | 400 color; 404/400 PDF; 403 folder; **404** `"Highlight not found."`; **403** `"Only whoever made this highlight can change it."`. Commit `"Comment on a highlight in {f}"`. Returns full list. | `Comment on a highlight in {f}` |
| DELETE `.../attachments/{f}/highlights/{id}?folder=` (2935/3277) | same | — | same 404/403; removes mark. Commit `"Remove a highlight from {f}"`. Returns full list. | `Remove a highlight from {f}` |
| GET `.../attachments/{f}/annotated?folder=` (2942/3284) | access | — | 404/400 PDF. Returns a copy of the PDF (`application/pdf`, `Content-Disposition: attachment; filename="{stem}-annotated.pdf"; filename*=UTF-8''…`) with one `/Highlight` annotation per mark: `/Rect` = bbox of rects, `/QuadPoints` 8 numbers per rect, `/C` color, `/F 4`, `/NM` id, `/Contents` comment (if any), `/T` author, own `/AP` appearance (multiply blend). Marks with out-of-range page or no rects skipped. Original PDF untouched. | — |

Highlight writes **do not publish SSE**. Highlights follow attachment rename (§4.4) and are removed on attachment delete (§4.5). Test: test_reading.py:224 (400 bad color / empty rects; mine flag; another editor gets `mine:false` and 403 on PUT/DELETE; export annotation fields; follow rename; removed with PDF).

---

## 7. Submodule folders (files inside a registered submodule's checkout)

Paths: every `path`/`folder` here is **full**: `<submodule folder>/<path inside repo>`. Resolution (`_resolve_submodule_path`, 829): split on `/`, drop empty, `.` and `..` segments; the submodule = the registry key whose segments prefix the path; none → **404** `"This isn't a submodule folder."`; checkout lacks `.git` → **404** `"This submodule isn't checked out on the server."`. 423 for locked projects. Allowed kinds (submodules.py:261): `.md/.markdown`→`md`, `.pdf`→`pdf`, `.png .jpg .jpeg .gif .webp .svg`→`image`; everything else hidden and never touched.

Write path (`_submodule_write`, 944 + `submodules.commit_changes`, submodules.py:306): `need_sub` and the path is the submodule root → **400** `"That's the submodule folder itself."`; under LOCK: force-sync checkout with Forgejo (fetch default branch + `reset --hard`), mutate, `git add -A`, commit **authored and committed as `{username} <{username}@praxis.local>`** (username, not full name), push `HEAD:refs/heads/{branch}` with the admin URL (never force). Errors: `SubmoduleConflict` → **409** with payload object as `detail`; `SubmoduleInvalid` → **400** (message); other `SubmoduleError` (not configured, Forgejo unreachable, git failure) → **502**. A rejected push resets the local commit (`HEAD~1`) and returns **409** `{"conflict":true,"reason":"The repository didn't accept the change: …"}` (password scrubbed). No-op mutations make no commit. Paths inside the repo are validated by `submodules._target` (no `.`/`..`/`.git` segments, no symlinks, must stay inside checkout → 400 `"Invalid path."`). Commit messages use the path **inside the repo** (without the submodule folder prefix).

**None of the submodule routes publish SSE or call the archeion mirror.**

### 7.1 GET `.../submodule-files?folder=` (project 2822, kb 3164)
- Auth: access. `folder` default "" (→ 404, the root is never a submodule).
- Best-effort `sync_checkout` (throttled: at most every `PRAXIS_SUBMODULES_SYNC_SECONDS`, default 15 s); failure → listing still served with `sync_error` message (credentials scrubbed).
- Target must be a dir inside the checkout → else **404** `"No such folder in this repository."`.
- Response:
```json
{"submodule":"repo","subpath":"notes","remote":"https://…/project-x-repo.git","remote_ssh":"git@host:org/project-x-repo.git",
 "branch":"main","sync_error":null,
 "entries":[{"name":"fig","kind":"dir","size":null,"author":"t","modified":"2026-10-26"},
            {"name":"README.md","kind":"md","size":5,"author":"owen","modified":"2026-10-26"}]}
```
  Entries: directories first then files, each group by lower-cased name; skips `.git`, symlinks, non-viewable files, and directories that hold nothing viewable (recursively) and no `.gitkeep`. `author`/`modified` (YYYY-MM-DD) from last commit touching the entry, computed only for the first 200 entries (null after). `branch` "" if sync failed.
- Tests: test_submodule_browse.py:62, :97, :106, :253.

### 7.2 GET `.../submodule-file?path=` (project 2827, kb 3169)
- Auth: access. For `md`, best-effort sync first.
- **404** `"File not found."` if empty sub-path, non-viewable kind, symlink, not a file, or resolves outside checkout; **413** `"This file is too large to open here."` if > MAX_UPLOAD_BYTES.
- Response: raw file, inline; `text/markdown; charset=utf-8` for md, else guessed mime; headers `X-Content-Type-Options: nosniff`; SVG adds `Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; sandbox`; md adds `X-Content-Version: <git blob sha of the bytes>` (`submodules.blob_version`).
- Test: :81.

### 7.3 PUT `.../submodule-file` — save note (project 2832, kb 3174)
- Auth: editor. Body `SubmoduleFileSave` (100): `{"path": str, "content": str, "base": str}` (base = `X-Content-Version` the edit started from; required).
- content > max bytes → **413** `"This note is too large to save here."`; root → 400; not an existing md file (checked on the local checkout **before** sync) → **404** `"Only existing notes (.md) can be edited here."`.
- `submodules.save_note` (359): after sync, file gone → 409 `{"conflict":true,"reason":"This note no longer exists on the repository."}`; `base != current blob` → 3-way merge using base blob from the repo: base unreadable → **409** `{conflict, reason:"…version you started from is gone — reload…", current_body, version}`; overlap → **409** `{conflict, reason, merged_body, version}`; clean → merged (trailing newline restored if either side had it). Commit `"Edit {sub}"` / `"Merge concurrent edits to {sub}"`.
- Response `{"ok":true,"merged":bool,"body":str|null,"version":"<blob sha of new bytes>"}`.
- Tests: :136, :150, :163, :176, :184, :197.

### 7.4 POST `.../submodule-entries` — new note or folder (project 2837, kb 3179)
- Auth: editor. Body `SubmoduleEntryRequest` (980): `path` (full), `kind` `"note"|"folder"` (default note), `content` (default ""), `to` (unused here).
- note: name must be a `md` kind → **400** `"A note's name must end in .md."`; exists → **400** `"{name} already exists here."`; parents created; commit `"Add {sub}"`. folder: exists → 400; creates dir with `.gitkeep`; commit `"Add folder {sub}"`.
- Response `{"path": "<path inside repo>"}`. Test: :211.

### 7.5 DELETE `.../submodule-entries?path=` (project 2842, kb 3184)
- Auth: editor. File: non-viewable → **400** `"praxis.md only manages notes, PDFs and images."`; dir: any non-viewable, non-`.gitkeep` file anywhere inside → **400** `"This folder also holds files praxis.md doesn't show (like X) — delete it from git instead."`; nothing there → **400** `"Nothing to delete there."`. Commit `"Delete {sub}"`. Response `{"ok":true}`. Tests: :211, :242.

### 7.6 POST `.../submodule-entries/move` — rename/move (project 2847, kb 3189)
- Auth: editor. Body `SubmoduleEntryRequest`: `path` (source, full), `to` (destination, full).
- missing `to` → **400** `"Missing destination."`; `to` resolved via §7 rules (404 if not in a submodule); `to` = submodule root → **400** `"Invalid destination."`. **Only the sub-path of `to` is used, applied to the source's checkout** — a `to` in a different submodule silently moves within the source repo.
- `move_entry`: source missing → 400; file of non-viewable kind → 400; extension change → **400** `"Keep the file's extension."`; target exists → 400; folder into itself → **400** `"A folder can't go inside itself."`; parents created. Commit `"Move {src} to {dst}"`. Response `{"ok":true}`. Test: :211.

### 7.7 GET `.../submodule-history?path=` (project 2852, kb 3194)
- Auth: access. Not an existing `md` file → **404** `"File not found."`. No sync. Response: `git log --follow` of the file in the checkout, same shape as §3.12 (`author` = git author name, i.e. username for praxis commits). Test: :273.

### 7.8 POST `.../submodule-history/restore` (project 2857, kb 3199)
- Auth: editor. Body `SubmoduleRestoreRequest` (1025): `{"path": str, "sha": str}`.
- `sha` must match `[0-9a-f]{7,40}` → else **400** `"Invalid version."`; not an md file → **404**; `git show sha:sub` fails → **404** `"That version could not be found."`; then `save_note(old text, base = blob of the local file)` → new commit `"Edit {sub}"` (merge rules of §7.3 apply against remote changes made since the last local sync).
- Response `{"ok":true,"merged":…,"body":…,"version":…}`. Test: :273.

### 7.9 POST `.../submodule-upload` (project 2862, kb 3204)
- Auth: editor. Multipart: `folder` (form, full path; may be the submodule root), `file`.
- Name = sanitized basename (0.8); empty or non-viewable → **400** `"Only notes, PDFs and images can be added here."`; > max → **413** `"That file is larger than 25 MB."`; folder resolution 404; de-duplication `stem-1.ext`, `stem-2.ext`… (checked locally before sync; a race yields 400 "already exists"). Commit `"Add {relpath}"`.
- Response `{"name": "<final name>"}`. Test: :211 (`"a b.pdf"` kept, then `"a b-1.pdf"`, `.sh` → 400).

### 7.10 Workspace routes refusing submodule paths
`_refuse_inside_submodule` (400) is applied by: create folder, create note with `folder`, move note, upload attachment, rename attachment, reading-note writes, highlight writes, rename folder. **Not** applied by: delete folder (path inside a submodule), folder settings on a sub-path of a checkout, submodule conversion of a nested path. Test: test_submodule_browse.py:262.

---

## 8. Events (SSE)

### GET `/api/projects/{slug}/events` (3037) · GET `/api/knowledge-bases/{slug}/events` (3372)
- Auth: access (checked once at connect; later membership changes don't close the stream). No 423.
- Response: `StreamingResponse`, `Content-Type: text/event-stream`. Each event is a single unnamed message: `data: <json>\n\n` (no `event:`/`id:` lines → client uses `onmessage`; no replay / `Last-Event-ID`). After 15 s without an event, a comment line `: keep-alive\n\n` is sent. Disconnect is detected between events/keepalives (main.py:303).
- Bus: in-process, per-channel set of unbounded `asyncio.Queue`s (events.py:17-32); single-process only.
- Payloads:
  - `{"type":"item_changed","id":"<item id>"|null,"by":"<username>"}` — `id` null for folder/attachment-level changes. Clients ignore events with `by == self`; others reload the list and, if `id` is open, show a "remote update" banner (app.js:937).
  - `{"type":"presence","item_id":"<id>","users":["ana","owen"]}` — full sorted roster including the heartbeating user.
  - `{"type":"scope_deleted","by":"<username>"}` — the scope itself was deleted ([3a §5.6b](03a-api-identity-and-admin.md#56b-delete-apiprojectsslug-project_delete-_delete_project); added 2026-10-31).
- Emitters of `item_changed` in this document (only when a commit was made unless marked †): create folder (null), delete folder (null), rename folder (null), convert to submodule (null)†, unlink submodule (null)†, move note (id), upload attachment (null), delete attachment (null), rename attachment (reading-note id or null), reading-note write (note id), create item (id), body save / restore (id), header save (id), file rename (id), owner transfer (id), delete item (id). Outside this document but same channel: project status edits and workflow toggle (main.py:2582, 2602).
- **Not** emitted: folder settings, highlight add/update/delete, all §7 submodule writes.

---

## 9. Concurrency model summary
- One global lock serializes all writes in all scopes; reads (list/get/history) don't take it.
- Body edits: optimistic concurrency with `base_version` + git 3-way merge (§3.5); conflicts return markers, never auto-pick.
- Header edits: owner-only, full replace, **last-write-wins** (no version check). Two owner tabs can clobber each other.
- Other item mutations (rename/move/transfer/delete), folder ops, attachments, highlights: last-write-wins under the lock; no versioning.
- Same-user concurrent saves (two tabs) also go through merge.
- `git add -A` sweeps any uncommitted external edits under the git root into whatever commit happens next (attributed to that actor).

## 10. Test coverage map
| test file | covers |
|---|---|
| tests/test_folder_rename.py | folder create sanitizing (spaces), rename (+notes/subfolders/link rewrite/index folder), 409 clash, 403 non-owner |
| tests/test_item_creation.py | create: title→H1, default body, template placeholder, missing title→id |
| tests/test_priority.py | priority on create/header, clear by null, 400 invalid; header full-replace payload |
| tests/test_research_workflow.py | research create/header rules (parent, kinds, first status, evidence, 409 kind change, None keeps fields) |
| tests/test_reading.py | reading view, start (idempotent, PDF-only), lookup (+404), bibtex/reference, attachment rename (links, reading note, 409), highlights CRUD/ownership/export, attachment delete removes highlights |
| tests/test_submodule_browse.py | all §7 routes + workspace refusals inside submodules |
| tests/test_submodule_credentials.py | `git_store.add_submodule` never records the credentialed URL |
| tests/test_now_and_requests.py:73 | item delete by owner |
| **untested** | workspace body-save merge/conflict, header 403, permission-409 on body save, transfer owner, item file rename, move note happy path, delete item 409, history/restore, delete folder, folder settings, convert/unlink submodule, presence, SSE, tags, attachments list, all kb-scope routes |

## 11. Project vs note-base differences (exhaustive)
1. **Auth**: project deps read `project.yml` members; kb deps read the kb config (`require_kb_*`). Same semantics/messages modulo wording.
2. **Create item**: kb rejects `type: task` with 400 before anything else (3315) and calls `_create_item(project_slug=None)` → no research workflow, no solo-project auto-assignment, no project statuses (irrelevant for notes). Project allows tasks and notes.
3. **Research-workflow header rules** apply only to project scope (`_research_slug`, 1518).
4. **Encryption**: only projects can be encrypted → 423 when locked; git root becomes the vault's live dir; submodule conversion refused (400); archeion mirror skipped. Note bases always use the shared workspace repo.
5. **Archeion mirror**: project → repo `{slug}` (unless encrypted); kb → repo `kb-{slug}`. Route-level gaps: **project** `POST .../folders/{p}/submodule` has no mirror call (kb does: `"Convert folder {p} to submodule"`); **kb** `POST .../history/{sha}/restore` has no mirror call (project does: `"Restore {id} to {sha[:8]}"`).
6. **SSE/presence channel**: `project:{slug}` vs `kb:{slug}`.
7. **Submodule repo names**: `project-{slug}-…` vs `kb-{slug}-…`.
8. Route declaration order differs (kb `PUT items/{id}/folder` is declared among folder routes, 3124) — no behavioral effect.
Everything else (folders, attachments, reading, highlights, submodule browsing, item CRUD, history, presence) is shared helper code with identical behavior.

## 12. Open questions / inconsistencies / code-vs-doc disagreements
1. **Body-save permission denial is 409**, header denial is 403 (main.py:1682 vs 1743). Same 409 status as a merge conflict, distinguishable only by detail type. Schema.md says header save is "rejected outright (403)" (true) but doesn't mention body-save 409.
2. **"version" is the blob sha of the whole file**, not of the body (schema.md:1001 says "blob sha of its body"). Header-only changes force a spurious `merged:true`.
3. **Restore never merges**: it uses the current version as base, so edits made after the restored commit are overwritten. Schema.md (1135–1140) claims later edits "still merge or conflict normally". Restore commit message is `"Edit {id}"`, not "Restore".
4. **POST existing folder re-owns it** and resets its `users` ACL (no 409) — likely a bug.
5. **Template path traversal** in create (`req.template` unsanitized, main.py:1593) — arbitrary file read into an item body.
6. `sha` (item restore) and `base_version` are passed to git unvalidated (submodule restore validates with a regex).
7. **Delete folder** doesn't check ownership of attachments/highlights/subfolders, doesn't refuse paths inside a submodule checkout, and breaks a nested submodule's registry/gitmodules.
8. `_sanitize_relpath`'s `.`/`..` filter is dead code (`..` → folder `--`); `_sanitize_filename("noext")` → `noext.noext`.
9. Attachment-link rewriting ignores the URL's scope/slug and rewrites any file (incl. other owners' notes, tasks, frontmatter).
10. Uploaded SVG attachments are served inline without CSP/nosniff (submodule files get both).
11. Header save accepts any `status` string (or null) without checking the board; create too. `parent` may be the item itself (no cycle check). `new_owner`, `assigned_to`, folder `users` are never validated against members.
12. Item ids are reused after the highest-numbered item is deleted (max+1 from the index).
13. Folder settings and highlight writes and all submodule writes publish no SSE; schema.md says `item_changed` fires "whenever a mutating request actually commits".
14. Schema.md says file rename is for knowledge; code allows tasks too. Schema says tags/lookup "scan the files"; code reads the SQLite index.
15. Folder ACL is checked only on the immediate folder, not ancestors; notes created at root are never folder-checked, while uploads at root honor a root `folder.yml` (creatable via `PUT .../folders//settings`). Moving a note checks only the destination ACL; moving/creating into a non-existent folder silently creates it without `folder.yml`.
16. Submodule move: destination's submodule is ignored (cross-submodule move becomes an in-repo move).
17. Async upload handler acquires the threading `LOCK` on the event-loop thread (main.py:1076) and submodule writes do blocking network git under it — implementation hazard, not contract, but the rewrite should avoid it.
18. Commit-author naming differs: workspace commits use the profile full name; submodule commits and conversion pushes use the raw username.
19. Reading-note writes (`pdf:` on attachment rename, `bibtex`) bypass the owner-only header rule by design; attachment rename doesn't bump the note's `updated`.
20. Presence entries are only expired when the same item is touched again; there is no leave endpoint.
