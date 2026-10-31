# 2. Data model and storage

Scope of this document: what praxis persists, where, in what format, and with what identity rules. It is written from the code. `docs/design/schema.md` is cited only where it disagrees with the code or adds intent.

Reference convention: `file:line`. `main.py` means `app/main.py`.

---

## 0. Ground rules the current system follows

- **The files are the source of truth.** Items are `.md` files with YAML frontmatter. Config is YAML files. The SQLite index is a cache that is rebuilt on every startup (`app/storage.py:1-11`, `app/index.py:1-12`, `main.py:52`).
- **Exception: `state.db`.** The "Now" list and status-change requests live only in a second SQLite DB, outside the workspace git repo (`app/state_db.py:1-14`).
- **Every scope is its own namespace.** A scope is a project or a knowledge base (UI name: "Note base"). Item IDs and lookups never cross a scope boundary (`app/storage.py:9-11`, `app/index.py:10-11`).
- **Every write is a git commit**, authored as the acting user. One process-wide lock serializes every read-modify-write-commit sequence (`app/git_store.py:1-25`, `:35`).
- **Single process.** Events, presence, the vault registry, the git repo cache and the submodule sync throttle are all in memory (`app/events.py:1-6`, `app/vault.py:75`, `app/git_store.py:37`, `app/submodules.py:182`).

---

## 1. On-disk layout

### 1.1 Roots and environment variables

| Thing | Path / default | Where |
|---|---|---|
| Workspace root | `PRAXIS_WORKSPACE_DIR`, default `<app>/workspace`, resolved to an absolute path | `app/config.py:18` |
| Projects | `<ws>/projects/<slug>/` | `app/config.py:38`, `:111-112` |
| Knowledge bases | `<ws>/knowledge-bases/<slug>/` | `app/config.py:39`, `:115-116` |
| User profiles | `<ws>/users/<username>.yml` | `app/config.py:40`, `:739` |
| Templates (editable) | `<ws>/templates/<type>/<name>.md` | `app/config.py:25` |
| Shipped template seeds | `<app>/templates/<type>/*.md` | `app/config.py:26`, `:781-798` |
| Index cache DB | `<ws>/.praxis-index.db` (git-ignored by `<ws>/.gitignore`) | `app/index.py:21`; `workspace/.gitignore` |
| State DB | `PRAXIS_STATE_DB`, default `<ws>/../state.db` (a sibling of the workspace, outside its repo) | `app/state_db.py:24` |
| Vault scratch (decrypted projects) | `PRAXIS_SCRATCH_DIR`, default `/dev/shm/praxis`, else `$TMPDIR/praxis-scratch`; each open project gets `<scratch>/<32 random hex>/`, mode 0700 | `app/vault.py:53-57`, `:116-120` |
| Archeion mirror clones | `PRAXIS_ARCHEION_MIRRORS_DIR`, default `/data/archeion-mirrors/<repo>` | `app/archeion_mirror.py:42`, `:88-93` |
| Upload cap | `PRAXIS_MAX_UPLOAD_MB`, default 25 | `app/config.py:105` |
| Vault idle timeout | `PRAXIS_PROJECT_IDLE_TIMEOUT` seconds, default 1800 | `app/vault.py:51` |

### 1.2 Tree

```
<ws>/                                  # ONE git repo for everything except sealed projects (git_store.py:13-16)
  .git/
  .gitignore                           # ".praxis-index.db", "projects/*/vault.enc"
  .praxis-index.db                     # cache (index.py)
  .gitmodules                          # only if a submodule folder exists; paths relative to <ws>
  templates/
    task/*.md  knowledge/*.md  investigation/*.md  artifact/*.md
  users/
    <username>.yml                     # {full_name, photo, email}
  projects/
    <slug>/                            # plaintext project
      project.yml
      tasks/<file>.md                  # tasks; flat by convention (any depth is scanned)
      knowledge/                       # "notes root"
        <file>.md
        .attachments.yml               # sidecar for files uploaded into this exact folder
        .highlights.yml                # sidecar: PDF highlights for this folder
        .submodules.yml                # ONLY at the notes root: registry of submodule folders
        <attachment>.pdf|png|...
        <folder>/                      # any depth
          .gitkeep                     # written when the folder is created through the app
          folder.yml                   # {owner, type, users}
          .attachments.yml  .highlights.yml
          <file>.md  <attachment>  <subfolder>/...
        <submodule-folder>/            # a git submodule checkout (contains .git); not scanned
    <slug>/                            # encrypted project
      project.yml                      # still plaintext; carries vault_salt
      vault.enc                        # git-ignored
    personal-<username>/               # personal project, same shape as a project
  knowledge-bases/
    <slug>/
      kb.yml
      knowledge/ ...                   # same notes-root structure as a project
      <file>.md                        # legacy: notes directly in the KB root are still indexed (see 2.3.6)
<ws>/../state.db                       # private state (Now list, status requests)
```

Notes:
- `create_project` makes `tasks/` and `knowledge/` and writes `project.yml` (`app/config.py:542-556`). `create_kb` makes only `knowledge/` and writes `kb.yml` (`app/config.py:600-609`).
- The notes root is always `<content_dir>/knowledge` (`main.py:278-279`). Tasks are always written to `<content_dir>/tasks/` (`main.py:1638-1639`).
- The scan is recursive over the **whole scope dir**, not just `tasks/` and `knowledge/`. It skips any directory that has a `.git` entry directly inside it (`app/storage.py:31-53`). So any stray `.md` anywhere under the scope is treated as an item.
- Folders exist only under `knowledge/`. A folder's `folder` value is computed only for `type: knowledge` items under `knowledge/` (`app/index.py:44-51`).
- The sample workspace KB keeps a note at `knowledge-bases/example-notes/knowledge-2026-001.md`, outside `knowledge/`. It is indexed with `folder: ""`, but folder views and the archeion mirror (which copies only `tasks/` and `knowledge/`, `app/archeion_mirror.py:105-113`) do not handle it consistently.

### 1.3 Archived scopes

Archiving does not move anything on disk. It sets `archived: true` in `project.yml` or `kb.yml`. Unarchiving removes the key (`app/config.py:337-353`, `:638-650`). Effects: the sidebar lists the scope separately, and Home's `my_tasks` and `to-close` skip archived projects (`main.py:2113`, `:2140`). Personal projects can't be archived (`main.py:2673-2674`). Nothing else changes.

**Deleted scopes** (added 2026-10-31, `_delete_project` / `_delete_kb`): deleting removes `projects/<slug>/` or `knowledge-bases/<slug>/` from disk in one workspace commit, after unlinking submodule folders. It also removes the scope's index rows, including those of an open vault's scratch path, and the project's `state.db` rows. Nothing marks a deleted scope: the slug is simply free again, and the content survives only in the workspace git history (except an encrypted project's, whose history lived inside `vault.enc`).

---

## 2. Entities

### 2.1 Project (`project.yml`)

**Identity:** `slug` = the directory name under `projects/`. It is **immutable**: no route renames it. Generation (`app/config.py:528-546`): `slugify(name)` = lowercase, every run of `[^a-z0-9]` becomes `-`, leading/trailing `-` stripped, and an empty result becomes `untitled`. If the slug is taken, `-2`, `-3`, … is appended (checked against the existing project directories only).

The file is written with `yaml.safe_dump(sort_keys=False)`, which keeps insertion order (`app/config.py:389-391`). A missing file is read as `{}` (`:119-123`).

| Key | Type | Default when absent | Notes / writers |
|---|---|---|---|
| `name` | str | the slug | `set_project_name` (`:356`). Create writes the given name (`:551`). |
| `icon` | str (Material Symbols name) | `folder` (`:87`, `:333`) | Personal projects use `person` (`:559`). Not validated server-side. |
| `members` | map username → `admin`\|`editor`\|`guest` | `{}`, meaning "open to anyone, everyone is admin" (`:292-316`) | A new project gets `{creator: admin}` (`:553`). `set_member_role` validates the role (`:370-378`). Adding the first member to an open project also adds the acting user as admin (`main.py:2693-2696`). |
| `workflow` | `research` \| `none` | absent means pre-workflow. Migrated to `research` at startup (`main.py:2621-2658`) | New projects get `research` (`:554`). Toggling off writes `none` (`:185`). |
| `statuses` | list[str] | Personal: `[todo, done]`. Research: `[backlog, in_progress, done]`. Else `[proposal, backlog, ready, in_progress, review, done]` (`:42-43`, `:59-63`, `:144-154`) | Task board (or the only board when not research). Names match `^\w[\w .\-]{0,29}$`, 1–20 entries, unique case-insensitively, at least one not archived (`:44-45`, `:212-239`). |
| `kind_statuses` | map `investigation`/`artifact` → list[str] | `DEFAULT_KIND_STATUSES[kind]` (`:59-63`, `:147-149`) | Used only when `workflow: research`. |
| `status_colors` | map status name → `#rrggbb` (lowercase) | Palette cycled by index (`:75-82`, `:262-276`) | Shared across all kinds (keyed by name). |
| `archived_statuses` | list[str] | none | Statuses hidden by default. Shared by name across kinds. Removed when empty (`:254-258`). |
| `archived` | `true` | absent = not archived | `:347-353` |
| `personal` | `true` | absent | Marks a personal project (`:566-572`, `:594`). |
| `vault_salt` | hex str (16 bytes → 32 hex chars) | absent = never encrypted | `:394-405`; written by `vault.encrypt_project` (`app/vault.py:176`). |

Role semantics (`app/config.py:306-324`):
- If `members` is empty, every user is `admin`.
- Otherwise a non-member gets `editor` from `get_role`'s fallback. Non-members are still refused at the access gate (`main.py:233-239`).
- Membership gates visibility (`main.py:2450-2452`).

### 2.2 Knowledge base / Note base (`kb.yml`)

Same slug rules as a project, checked against existing KB directories (`app/config.py:600-609`). A project and a KB can share a slug. The KB's archeion mirror repo is named `kb-<slug>` to keep them apart (`app/archeion_mirror.py:45-48`).

Keys: `name` (default: the slug), `icon` (default `menu_book`), `members` (same semantics as a project's), `archived` (`app/config.py:621-712`). A KB has no statuses, no workflow and no encryption. KBs hold only `type: knowledge` items: creating anything else is refused (`main.py:3315-3316`).

### 2.3 Item (`.md` file with frontmatter)

#### 2.3.1 File format

- The file is `---\n<YAML>\n---\n\n<body>`, parsed and written with python-frontmatter (`app/storage.py:56-57`; writes at `main.py:1652` and elsewhere).
- The YAML is dumped with **keys sorted alphabetically** (python-frontmatter's default; verified against the sample `workspace/projects/example-project/tasks/task-2026-001.md`).
- A string containing `\n` is written as a YAML block scalar (`|` / `|-`) (`app/storage.py:21-28`).
- The app writes dates as ISO strings (`datetime.date.today().isoformat()`), so YAML shows them quoted (`'2026-09-08'`). A hand-written unquoted date loads as a `date`, which the index serializes with `str()` (`app/index.py:72`).
- python-frontmatter **strips leading and trailing whitespace** from the body on load, and the file is written **without a trailing newline**. Verified: `dumps(Post('# T\n\nbody\n\n'))` ends in `body`.
- The body's first non-empty line, with leading `#` stripped, is the **title** (`app/storage.py:60-65`). Create always writes an explicit H1 (`main.py:1566-1575`, `:1604`). If no title is given, the H1 is the item id.
- Excerpt: a derived plain-text preview made from the lines after the title, with markdown markers stripped, capped at 160 characters (`app/storage.py:68-79`).

#### 2.3.2 Types

`type` is the discriminator: `task` | `knowledge` (`main.py:171`). Research-workflow sub-kinds are **not types**. They are `kind:` on a `type: task`: `investigation` | `task` | `artifact` (`app/config.py:51-58`). A task without `kind` counts as a plain `task` (`app/config.py:130-134`). Outside a research project every task uses the plain `statuses` list, whatever `kind` it carries (`app/config.py:137-141`).

| Concept (UI) | On disk |
|---|---|
| Task | `type: task`, no `kind` (or `kind: task` in a research project) |
| Investigation | `type: task`, `kind: investigation` |
| Engineering task (research) | `type: task`, `kind: task`, `parent:` → an investigation |
| Artifact | `type: task`, `kind: artifact`, `artifact_type`, `evidence` |
| Note | `type: knowledge` |
| Reading note | `type: knowledge` + `pdf:` (+ `bibtex:`, `bib_source:`) |

#### 2.3.3 Frontmatter keys

Common keys (written by `_create_item`, `main.py:1615-1626`):

| Key | Type | Req. | Default at create | Rules |
|---|---|---|---|---|
| `id` | str `<type>-<YYYY>-<NNN>` | yes (the index crashes without it, see 2.3.6) | generated (2.3.4) | Never changed by any route. |
| `type` | `task`\|`knowledge` | yes in practice. Readers default a missing value to `knowledge` (`main.py:1474`, `:1679`) | from the request | Never changed by any route. |
| `parent` | str id \| null | key always written | `req.parent` or null | Must be an existing item of `type: task` in the same scope (`main.py:1501-1511`). In research projects a `kind: task` must have a parent that is an investigation (`main.py:1524-1533`). No cycle check: a task can be its own parent. |
| `owner` | username | yes | the creator | Only the owner may change the header, rename, move, transfer or delete (`app/permissions.py:49-53`; `main.py:486`, `:1793`, `:1817`, `:1835`). Transfer accepts any string, unvalidated (`main.py:1819`). |
| `assigned_to` | list[username] | yes | `req.assigned_to`. In a solo project (members == `[owner]`) a task defaults to `[owner]` (`main.py:1606-1613`) | Task: the owner plus this list may edit the body. Note: an empty list means anyone with scope access may edit, a non-empty list narrows it (`app/permissions.py:28-46`). |
| `tags` | list[str] | yes | `req.tags` | Free-form; not normalized. |
| `created` | ISO date str | yes | today | Never changed. |
| `updated` | ISO date str | yes | today | Bumped on body save, header save, owner transfer and reading-note writes (`main.py:1714`, `:1774`, `:1820`, `:1310`). **Not** bumped by file rename, move, status remap, research migration or attachment-link rewrites. |

Task-only keys (`main.py:1629-1635`, `:1765-1772`):

| Key | Type | Default | Rules |
|---|---|---|---|
| `status` | str \| null | `req.status` or the first status of the applicable list | **Not validated** against the status list, on create or on header save. A header save can write `null`. |
| `due_date` | str \| null | `req.due_date`. The key is always written | Free text; no format check. |
| `priority` | `urgent`\|`high`\|`normal`\|`low` | absent | Validated (`main.py:219-223`, `app/config.py:67`). The key is **dropped** when cleared. |

Research-workflow keys (only on tasks in a research project; `main.py:1536-1563`, `:1627-1628`):

| Key | Type | Rules |
|---|---|---|
| `kind` | `investigation`\|`task`\|`artifact` | Always written at create in a research project (default `task`). Changing kind away from investigation is refused while child `kind: task` items exist (`main.py:1755-1759`). |
| `hypothesis`, `proof_criterion` | str (may be multi-line) | Trimmed. The key is dropped when empty. |
| `artifact_type` | `paper`\|`patent`\|`release` | Validated. The key is dropped when empty (`app/config.py:58`). |
| `evidence` | list[id] | Deduplicated, order kept. Every id must be an investigation in the same scope. Written only when sent; `null` in a header request means "leave as is" (`main.py:208-216`). |

Note-only keys (reading notes, `main.py:1272-1314`):

| Key | Type | Rules |
|---|---|---|
| `pdf` | str (attachment **filename**, no folder) | Links the note to the PDF of that name **in the same folder** as the note (`main.py:1232-1237`). |
| `bibtex` | str (multi-line BibTeX, Google Scholar layout) | Removed together with `bib_source` when cleared. |
| `bib_source` | `Crossref`\|`arXiv`\|`Semantic Scholar`\|`OpenAlex`\|`manual` | `app/bib.py:157,189,236,288,614`. A raw BibTeX set via `PUT .../reading/bibtex` writes `manual` (`main.py:1306`). |

Knowledge items never get `status`, `due_date`, `priority` or research keys. A header save on a note writes only `tags`, `parent`, `assigned_to` and `updated` (`main.py:1762-1774`).

Unknown keys are preserved: every write path does load → mutate → dump, so hand-added keys survive.

Example of a file written by the app (a research project task):

```yaml
---
assigned_to: []
created: '2026-09-08'
due_date: null
id: task-2026-001
kind: investigation
owner: admin
parent: null
status: proposal
tags:
- example
type: task
updated: '2026-09-08'
---

# Welcome — this is an example task
...
```

#### 2.3.4 ID generation (`app/index.py:133-145`)

- Format: `f"{type}-{year}-{seq:03d}"`, where `type` is `task` or `knowledge` and `year` is the **server's current calendar year at creation**. `seq` is zero-padded to at least 3 digits; there is no upper bound, so the 1000th becomes `task-2026-1000`.
- Counter: **there is no stored counter.** The next seq is `max(seq of ids in the index for this scope with that prefix) + 1`. So:
  - Each counter is per scope, per type, per year. Investigations, artifacts and plain tasks share the `task-` sequence.
  - **IDs can be reused.** Deleting the highest-numbered item lets its ID be handed out again. A stale `[[id]]`, `parent`, `evidence`, Now entry or status request would then point at the new item, and `git log --follow` on the new file can pick up the old history.
  - The counter depends on the **index**, not the files. A file that is on disk but not yet indexed (edited outside the app since startup) is invisible to it.
- Reading notes get their ID the same way (`main.py:1295`).
- The type is in the ID, and the type is never changed, so prefix and type stay consistent.

#### 2.3.5 Filename vs ID

- New files are named `<id>.md` (`main.py:1651`, `:1301`).
- The owner can rename the file to any `[\w-]` basename (other characters become `-`; leading/trailing `-` stripped). The new name must be unique in the same directory (`main.py:1782-1807`).
- Lookup is **always by the `id:` frontmatter value through the index**, never by filename (`app/index.py:119-123`). The API returns `filename` (the stem) separately from `id` (`main.py:1480`).

#### 2.3.6 Invariants and failure modes

- Index key: `(scope_dir, id)` (`app/index.py:31-39`). `rebuild_scope` uses a plain `INSERT` (`app/index.py:89-94`). So **two files with the same `id` in a scope, or any `.md` without `id`, make the rebuild raise** (IntegrityError or KeyError on `data["id"]`), and the rebuild runs at startup. Per-write `reindex_item` upserts, so the last file written wins.
- Deleting an item is refused while any item has `parent == id` (`main.py:1840-1842`). `evidence` references and `[[id]]` links are **not** checked.
- Notes must stay outside submodule folders (`main.py:389-396`).

### 2.4 Folder (notes only)

- **Identity:** its path relative to the notes root, `/`-joined, for example `meetings/2026`. The root is `""`. Sanitizing (`main.py:378-386`): each segment has whitespace runs collapsed to one space, then every character outside `[\w\- ]` becomes `-`; empty, `.` and `..` segments are dropped.
- **There is no folder ID.** The path *is* the identity, and it changes on rename. Rename changes only the last segment and keeps the parent (`main.py:586-626`).
- `folder.yml` (`app/config.py:99`, `:408-432`; written at create `main.py:473`):

  | Key | Type | Default | Meaning |
  |---|---|---|---|
  | `owner` | username | (none: the folder is unowned) | Set once, at create or at the first settings edit (`setdefault`). |
  | `type` | `normal`\|`submodule` | `normal` | In practice only `normal` is written here. Submodule folders are described in `.submodules.yml` instead. |
  | `users` | list[username] | `[]` | Write ACL. Empty means any editor. Admins always pass (`app/permissions.py:56-82`). |
  | `remote` | str | — | Read by `_folder_info` (`main.py:422`) but never written by current code (legacy). |

- `.gitkeep` is created with the folder so git tracks an empty folder (`main.py:472`).
- A folder with no `folder.yml` (created by hand, or the root) counts as unowned and unrestricted. Its rename and settings are open to anyone with edit access (`main.py:613-615`, `:646-649`).
- Folder listing is derived by walking directories and does not descend into submodules (`main.py:426-451`).
- **Delete** removes the whole subtree. It requires the acting user to own every indexed note inside (`main.py:510-561`). Attachments inside are deleted whatever their owner.
- **Rename** moves notes, attachments and sidecars with the folder. It rewrites the `?folder=` query in every attachment URL in every `.md` of the scope (`main.py:564-583`) and rebuilds the index. It is refused if the folder is or contains a submodule (`main.py:608-611`).

### 2.5 Submodule folder

- A notes folder can be replaced by a real git submodule pointing to a Forgejo repo. Its metadata is kept **outside** the folder, in `<notes_root>/.submodules.yml` (`app/config.py:101`, `:435-463`):

  ```yaml
  <folder path relative to notes root>:
    owner: <username>
    remote: https://<PUBLIC_URL>/<SUBMODULES_ORG>/<repo>.git
  ```

- Repo name at creation: `{project|kb}-{scope slug}-{folder path with "/" and " " replaced by "-"}` (`main.py:655-657`). Afterwards the name is read back from the recorded `remote` (`main.py:847-852`).
- The gitlink and `.gitmodules` entry live in the **workspace** repo, keyed by the path relative to the git root, e.g. `projects/<slug>/knowledge/<path>` (`main.py:746-749`; `app/git_store.py:156-177`). The credentialed URL is rewritten to the clean public URL before anything is committed.
- The folder's existing content is pushed as the repo's first commit: `"Initial content from <path>"`, author `<user>@praxis.local` (`main.py:727-744`). Then it is `git rm`'d from the workspace (`main.py:748`).
- Not allowed in encrypted projects (`main.py:697-702`). Unlinking removes the gitlink, the `.gitmodules` entry, the checkout and the registry entry, but never the Forgejo repo (`main.py:773-790`; `app/git_store.py:179-198`).
- Files inside a submodule are **not items**. They have no frontmatter requirement, no ID and no index entry (`app/storage.py:31-38`). Shown kinds: `.md`/`.markdown`, `.pdf`, images. A directory is shown if it holds one of these or a `.gitkeep` (`app/submodules.py:261-279`).
- Their "version" is the git blob sha of the current bytes (`app/submodules.py:282-285`), sent in the `X-Content-Version` header (`main.py:939-940`). Their identity is a path inside the repo, which changes on move or rename.

### 2.6 Attachment

- A file with an extension in `{.pdf, .png, .jpg, .jpeg, .gif, .webp, .svg}`, at most 25 MB by default (`app/config.py:105-108`). It is stored **directly in the folder** it was uploaded to, next to the notes (`main.py:1069-1098`).
- **Identity:** `(scope, folder path, filename)`. There is no ID. The filename is sanitized: in the stem, every character outside `[\w-]` becomes `-`, and the extension is lowercased (`main.py:793-800`). On collision, `-2`, `-3`, … is inserted before the extension (`main.py:803-810`).
- Sidecar `.attachments.yml` in the same folder (`app/config.py:100`, `:466-479`):

  ```yaml
  <filename>:
    owner: <username>
    uploaded: 'YYYY-MM-DD'
  ```

  A file that is on disk but not in the sidecar is **not served** (404, `main.py:1101-1108`) and not listed (`main.py:813-826`). A sidecar entry whose file is missing is hidden.
- Delete: only the uploader can delete. It also removes the file's highlights (`main.py:1111-1131`). Rename: same write gate as upload. It keeps the extension and moves the sidecar entry and highlights. It rewrites `/attachments/<old>?folder=<path>` links in every `.md` of the scope and the `pdf:` of the reading note (`main.py:1137-1191`).
- **Embed URL** (written into note bodies by the client, `static/app.js:3570-3577`):
  `/api/projects/<slug>/attachments/<urlencoded filename>?folder=<urlencoded folder path>`
  (or `/api/knowledge-bases/<slug>/...`). This is an **absolute, scope-qualified, path-based** URL. It survives moving the *note* (the URL names the attachment's folder, not the note's). It breaks if the attachment is moved (there is no move route for attachments) or if anything outside the server-side rewrite changes the path. The server rewrite regexes are at `main.py:564` and `:1134`.

### 2.7 Highlight (PDF annotation)

Stored in `<folder>/.highlights.yml`, keyed by PDF filename (`app/highlights.py:29`, `:40-55`). The file is deleted when no highlights remain.

```yaml
<pdf filename>:
- id: 1a2b3c4d          # secrets.token_hex(4): 8 hex chars, unique only by chance
  page: 3               # 1-based
  rects: [[x1, y1, x2, y2], ...]   # PDF points, origin bottom-left, rounded to 2 decimals; 1..500 rects
  text: "..."           # trimmed, max 2000 chars
  comment: "..."
  color: yellow         # yellow|green|blue|pink
  author: <username>
  created: 'YYYY-MM-DD'
```

Sources: `main.py:1414-1429`, color set at `app/highlights.py:32-37`. Anyone allowed to write in the folder may add. Only the `author` may change `comment`/`color` or delete (`main.py:1405-1449`). Export bakes the highlights into a PDF copy and never modifies the stored PDF (`app/highlights.py:62`).

### 2.8 Reading note ↔ PDF

- At most one reading note per PDF, found by a scan: the first indexed `type: knowledge` item with `pdf == filename` **and** `folder == the PDF's folder` (`main.py:1232-1237`).
- The note is created lazily, from `templates/knowledge/reading.md` if present, else from the default body, with the title set to the reference title or the PDF's stem. It is owned by the acting user. Fields: `id, type, parent: null, owner, assigned_to: [], tags: [], created, updated, pdf` (`main.py:1295-1302`).
- Setting the reference (`bibtex`, `bib_source`) bypasses the owner-only header rule: any folder writer may do it (`main.py:1196-1202`).
- **The link breaks if the note is moved to another folder.** `_move_item` does not update `pdf:` or move the PDF (`main.py:479-507`). Folder rename keeps them together.

### 2.9 Template

- `<ws>/templates/<task|knowledge|investigation|artifact>/<name>.md`. It is plain markdown with no frontmatter (`app/config.py:49`, `:810-837`).
- Name sanitizing: every character outside `[\w.-]` becomes `-`, and the name always ends in `.md` (`app/config.py:801-807`).
- Templates are seeded once from the app's shipped copies and never overwritten (`app/config.py:781-798`). They are global (not per scope), editable by any logged-in user, and each save is committed as `Save template <type>/<name>` (`main.py:2092-2099`).
- Folder chosen at item creation: `investigation/` or `artifact/` for those kinds, else the item type (`app/config.py:810-813`).
- Created items keep **no record** of the template they came from.
- Shipped set: `task/{research_question,engineering}`, `knowledge/{experiment,lit_review,paper_draft,reading,report}`, `investigation/investigation`, `artifact/{paper,patent,release}`. Each starts with a `# {placeholder}` H1, which `_apply_title` replaces.
- Default body when no template is picked: `"# {Untitled}\n\n## Summary\n\n## Notes\n"` (`app/config.py:36`). Its H1 is always replaced by the title or the ID.

### 2.10 Member / Role

There is no separate entity: membership is the `members` map inside `project.yml`/`kb.yml` (2.1). Roles: `admin`, `editor`, `guest` (`app/config.py:84-85`). A personal project can't gain or lose members (`main.py:2684-2685`, `:2707-2708`).

### 2.11 User / profile

- **Identity:** `username`, a free string. It is the key everywhere: `owner`, `assigned_to`, `members`, git author email, state.db.
- A user is "known" if they appear in any `members` map or have `users/<username>.yml` (`app/config.py:715-730`). In dev mode, logging in as any string works and creates no file (`main.py:1973-1978`).
- `users/<username>.yml` (`app/config.py:733-763`):

  | Key | Type | Notes |
  |---|---|---|
  | `full_name` | str \| null | Used as the git author name (`app/git_store.py:61-63`). |
  | `photo` | str \| null | Data URI (client caps it at ~2 MB). |
  | `email` | str \| null, lowercased | Used to map an OIDC login to the user (`app/config.py:840-853`). Profile saves keep it (`:747-748`). |

  `set_user_profile` always writes all three keys, so `email: null` can appear.
- OIDC auto-provision (`app/config.py:766-778`): username = email local part, lowercased, with runs of `[^a-z0-9._-]` becoming `-` and `-`/`.` stripped (fallback `user`), plus `-N` if taken. Committed as `Provision <username>` (`main.py:2018-2020`).

### 2.12 Personal project

- Slug `personal-<username>` (`app/config.py:562-563`). It is created lazily by `GET /api/me/personal-project` (`main.py:2165-2174`).
- `project.yml`: `{name: "Personal tasks", icon: person, members: {u: admin}, personal: true, statuses: [todo, done]}`. There is no `workflow` key, and personal projects are exempt from the research migration (`app/config.py:575-597`, `:195`).
- Hidden from the project list (`main.py:2448`).
- Startup migration (`main.py:2606-2618`): any personal project without explicit `statuses` gets `[todo, done]`. Tasks in `done` stay; every other status becomes `todo`.

### 2.13 Now-list entry (state.db)

Table `now_items` (`app/state_db.py:35-42`):

| Column | Type | Notes |
|---|---|---|
| `username` | TEXT NOT NULL | PK part |
| `project` | TEXT NOT NULL | project **slug** (KBs are never used); PK part |
| `task_id` | TEXT NOT NULL | item `id`; PK part |
| `position` | INTEGER NOT NULL | 0-based order. New entries go to `max+1` (`:119`). Reorder rewrites all positions (`:134-147`). |
| `started_at` | TEXT NOT NULL | UTC ISO-8601 to the second, `+00:00` suffix (`:62-63`) |

PK `(username, project, task_id)`. Limits: soft 3 (enforced by the UI only), hard 20 (the server refuses; `:26-27`, `:117-118`). Add is idempotent (`:106-127`). Only for tasks in non-encrypted projects the user can see (`main.py:2260-2272`).

Self-healing on read: if the project directory or the task is gone, the row is deleted. If access is lost, the row is hidden but kept (`main.py:2233-2251`).

### 2.14 Status request (state.db)

Table `status_requests` (`app/state_db.py:45-57`):

| Column | Type | Default |
|---|---|---|
| `id` | INTEGER PK AUTOINCREMENT | |
| `project` | TEXT (slug) | |
| `task_id` | TEXT | |
| `requester` | TEXT (username) | |
| `from_status` | TEXT | the task's status at request time, or `""` |
| `to_status` | TEXT | |
| `note` | TEXT | `''`; trimmed, max 200 chars (`:28`, `:164`) |
| `state` | TEXT | `'pending'` \| `'rejected'` (accepted rows are **deleted**, not stored, `main.py:2411`) |
| `decision_note` | TEXT | `''`; max 200 chars |
| `created_at` | TEXT | UTC ISO-8601 |

- Unique partial index `one_pending_request` on `(project, task_id, requester) WHERE state='pending'` (`:58`). A new request first deletes any earlier row from the same requester for the same task, pending or rejected (`:153-166`).
- The owner is never stored: it is read from the task each time (`main.py:2325-2347`).
- Rows are deleted on read when stale: the task or project is gone, `to_status` no longer exists or is already reached, or the requester is no longer assigned or is the owner (`main.py:2287-2322`).
- Status-list edits remap or drop rows (`app/state_db.py:193-207`; `main.py:2570`).
- Encrypting a project deletes all its rows (`app/state_db.py:210-214`; `main.py:2741`).
- Schema version is tracked in `PRAGMA user_version` = 2. Upgrading from v1 dropped `now_items.note` (`app/state_db.py:72-81`).

### 2.15 Status / workflow configuration

This is all inside `project.yml` (2.1). Status identity is its **name**: colors, archived flags and tasks' `status:` all refer to it by name.

Editing a list (`main.py:2537-2582`):
- Each entry has `{name, original?, color?, archived?}`.
- A rename (`original` ≠ `name`) rewrites `status:` in every task of that kind and remaps state.db requests.
- Removing a status that still has tasks is refused (409). The only exception is a migration path that remaps those tasks.
- Status remaps do **not** bump `updated`.

Turning the workflow on keeps existing columns: if any task uses a status the research default lacks, the old implicit list is written out first (`app/config.py:174-186`).

### 2.16 Presence (in memory only)

`(channel, item_id) → {username: last_seen_epoch}`, where channel is `project:<slug>` or `kb:<slug>`. TTL 20 s. A heartbeat refreshes it and the server broadcasts `{"type":"presence","item_id","users"}` (`app/events.py:12`, `:36-49`; `main.py:3032-3034`). Nothing is persisted.

### 2.17 Events (in memory only)

SSE per channel. `{"type":"item_changed","id":<id or null>,"by":<username>}` is published after a write that produced a commit (`main.py:318-326`). Folder, attachment and status-list operations publish with `id: null`. Folder-settings updates and highlight changes publish nothing (`main.py:651`, `:1401`).

### 2.18 Version token (git blob sha)

- The `version` returned by `GET .../items/{id}` is `git rev-parse HEAD:<relpath>`: the blob sha of the **whole file** (frontmatter + body) as **last committed**, not the working tree (`app/git_store.py:109-120`; `main.py:1483`).
- It is `null` if the file is not tracked at HEAD or the repo has no commits.
- `docs/design/schema.md:1002` says "blob sha of its body". That is wrong: it covers the whole file. A header save therefore changes the version, and the next body save goes through the 3-way merge path. The merge itself is over bodies only (`main.py:1689-1711`).
- After a save, the response's `version` is the **new blob sha**, not the commit sha. The doc notes this was a past bug (`main.py:1719-1726`).
- Submodule notes use the same blob-sha algorithm over the bytes on disk (`app/submodules.py:282-285`).

---

## 3. Relationships and identity

### 3.1 Relationships

| Relationship | Stored as | Cardinality | Enforced |
|---|---|---|---|
| Scope contains items | directory containment | 1–N | by layout |
| Item → parent task ("Main task" / "Related task") | `parent: <id>` on the child | N–1, same scope | Target exists and is `type: task` (`main.py:1501-1511`). Research `kind: task` → investigation (`:1524-1533`). Delete refused while children exist (`:1840-1842`). No cycle check. |
| Subtasks / related notes | **derived**: the inverse of `parent`, computed client-side | — | — |
| Investigation ↔ tasks | `parent` on the `kind: task` | 1–N | as above |
| Artifact → investigations | `evidence: [ids]` on the artifact | N–M | Each id must be an investigation at write time (`main.py:1557-1563`). Not checked on delete. |
| Item → owner | `owner: <username>` | N–1 | — |
| Item → assignees / note users | `assigned_to: [usernames]` | N–M | Not validated against members. |
| Note → folder | the file's directory | N–1 | Owner-only move (`main.py:479-507`) |
| Folder → owner / write users | `folder.yml` | — | — |
| Folder → submodule repo | `.submodules.yml` + `.gitmodules` | 1–1 | — |
| Attachment → folder | the file's directory + `.attachments.yml` key | N–1 | — |
| Attachment → uploader | `.attachments.yml[filename].owner` | N–1 | — |
| Highlight → PDF | key in the same folder's `.highlights.yml` | N–1 | — |
| Reading note → PDF | `pdf: <filename>` + **same folder** | 1–1 (first match wins) | scan only |
| Note body → item link | `[[<id>]]` in the body. Resolved client-side against the **current scope's** item list. An unknown id renders as a broken reference (`static/app.js:616-624`) | N–M | Not tracked. Never rewritten. |
| Note body → attachment | markdown `![..](/api/<scope-kind>/<slug>/attachments/<file>?folder=<path>)` | N–M | Rewritten on attachment rename and folder rename (2.6) |
| Now entry → task | `(project slug, task_id)` | — | Self-healing on read |
| Status request → task | `(project slug, task_id)` | — | Self-healing on read |
| User → login email | `users/<u>.yml:email` | 1–1 (first match wins) | — |

### 3.2 Identifier stability (important for the rewrite)

| Identifier | Format | Stable across… | Changes on… |
|---|---|---|---|
| Project / KB slug | `[a-z0-9-]+`; personal: `personal-<username>` | name change, archive, encrypt | Never changed by the app. A manual directory rename breaks everything that refers to it: state.db rows, embed URLs, archeion repo, submodule repo names. |
| Item `id` | `task-YYYY-NNN` / `knowledge-YYYY-NNN` | file rename, move between folders, folder rename, owner transfer, edits | Never changed by the app. **Can be reused after delete** (2.3.4). Unique only within its scope. |
| Item filename | `<id>.md` by default, owner-renamable | id-based lookups | rename |
| Item path (relpath in scope) | `tasks/<file>.md`, `knowledge/<folder>/<file>.md` | — | file rename, move, folder rename. The index `path` field and the git history path change; history is followed with `--follow` (`app/git_store.py:136-153`). |
| Folder | path relative to `knowledge/` | — | Folder rename (and a parent folder's rename). **There is no stable folder ID.** |
| Attachment | `(folder path, filename)` | note moves | Attachment rename, folder rename (links are rewritten by regex). **There is no stable attachment ID.** |
| Highlight id | 8 hex chars, scoped to `(folder, pdf filename)` | comment and color edits | Never changed. Its key changes when the PDF is renamed. |
| Reading-note ↔ PDF link | `pdf:` filename + folder equality | PDF rename (rewritten), folder rename | The note being moved alone (the link silently breaks) |
| Submodule folder | path relative to the notes root, plus a Forgejo repo name | — | Rename is blocked. Unlink and relink. |
| Version | git blob sha of the whole committed file | — | any commit that touches the file |
| History entry | git commit sha | — | — |
| State-db request id | SQLite autoincrement int | — | — |

A rewrite that wants links with stable folder/file identifiers has nothing to build on today. Folder and attachment identity is purely path-based, and `[[id]]` is the only stable cross-reference (item id). It too is scope-local and reusable after delete.

---

## 4. Indexes and caches (`app/index.py`)

**Source of truth:** the `.md` files. **Derived:** `.praxis-index.db`, table `items(scope_dir TEXT, id TEXT, path TEXT, data_json TEXT, PK(scope_dir,id))` (`app/index.py:31-39`).

- `scope_dir` is the **absolute content dir** as a string: the project or KB dir, or, for an unlocked encrypted project, the **scratch dir path** (`main.py:399-400`).
- `data_json` holds all frontmatter keys plus derived `path` (relative to the content dir), `title`, `excerpt` and `folder` (`app/index.py:54-61`).
- The API's item list is exactly `data_json` (`main.py:2968-2970`).

When the index is written:

| Trigger | Action | Where |
|---|---|---|
| App startup | `rebuild_all`: for every project and KB dir, delete its rows and rescan | `main.py:52`; `app/index.py:86-102` |
| Create, body save, header save, file rename, move, owner transfer, reading-note write, status remap, research migration | `reindex_item(content_dir, path)` (upsert) | e.g. `main.py:1654`, `:1716`, `:1776`, `:1804`, `:504`, `:1822`, `:1312`, `:2578`, `:2643` |
| Item delete | `remove_item` | `main.py:1844` |
| Folder delete, folder rename, submodule conversion, attachment rename, encrypt, unlock | `rebuild_scope` | `main.py:558`, `:623`, `:754`, `:1188`, `:2740`, `:2756` |

Not covered by any trigger:
- Edits made outside the app are not seen until a restart, or until a `rebuild_scope` of that scope.
- Index rows for an unlocked encrypted project are keyed by the random scratch path. They are **never deleted on lock**, and `rebuild_all` only clears known scope dirs. So **plaintext frontmatter, titles and excerpts of encrypted projects persist in `.praxis-index.db` on disk** (git-ignored, but on the disk) and accumulate across unlocks.

Other in-memory caches:
- `git_store._repos`: GitPython repo handles per root (`app/git_store.py:37-56`).
- `vault._registry` (`app/vault.py:75`).
- `submodules._last_sync`: fetch throttle, default 15 s (`app/submodules.py:50`, `:182-215`).

---

## 5. Git usage

### 5.1 Repositories

| Repo | Root | Tracks |
|---|---|---|
| Workspace repo | `<ws>` (created or opened at startup, `main.py:49`; `app/git_store.py:40-50`) | Everything under `<ws>` except `.praxis-index.db` and `projects/*/vault.enc`: all plaintext projects (incl. `project.yml` of encrypted ones), KBs, users, templates, sidecars, `.gitmodules` and gitlinks. |
| Encrypted project repo | the scratch dir while unlocked; sealed inside `vault.enc` otherwise | That project's `tasks/` and `knowledge/`. `info/exclude` lists `project.yml`, `vault.enc`, `.seal-staging-*` (`main.py:2737`; `app/git_store.py:79-93`). |
| Submodule repos | the checkout at `<notes_root>/<path>`, remote on Forgejo `PRAXIS_SUBMODULES_ORG` | Repo content. Commits are made by shelling out to `git` and are pushed immediately (`app/submodules.py:306-349`). |
| Archeion mirror repos | `PRAXIS_ARCHEION_MIRRORS_DIR/<slug or kb-slug>` | A copy of `tasks/` + `knowledge/` (without `.git`), with its **own** commits. Not workspace history (`app/archeion_mirror.py:96-125`). |

`resolve_scope(scope_dir) → (content_dir, git_root)` (`app/config.py:482-509`):
- KB, or a project that was never encrypted: `(scope_dir, <ws>)`.
- Encrypted and unlocked: `(scratch, scratch)`.
- Encrypted and locked: raises `ProjectLocked`.

### 5.2 Commit mechanics

- `commit_all(root, message, username)` runs `git add -A` on the **whole root**. If nothing is staged it returns `None` and no event is published. Otherwise it commits with author = committer = `Actor(full_name or username, "<username>@praxis.local")` and returns the commit sha (`app/git_store.py:61-63`, `:96-106`).
- Because of `add -A`, uncommitted hand edits anywhere in the workspace get swept into the next app commit.
- Bootstrap: if the repo has no HEAD, the app commits `"Initial import"` as user `system` (`app/git_store.py:66-76`).
- System user names: `system` (bootstrap), `praxis` (migrations, `main.py:2616`, `:2646`). Mirror commits use `Actor(username, username@praxis.local)` without the full name (`app/archeion_mirror.py:121`). Submodule commits likewise use the bare username (`app/submodules.py:316-319`).
- A sealed project's `project.yml` changes (statuses, members, …) are committed to the **workspace** repo. Its content changes go to the inner repo. Status edits commit to both (`main.py:2579-2581`, `:2646-2648`).

### 5.3 Commit message catalogue (workspace / inner repos)

| Action | Message | Ref |
|---|---|---|
| Create item | `Create task <id>` / `Create knowledge <id>` | `main.py:1655` |
| Body save | `Edit <id>`; `Merge concurrent edits to <id>` when merged | `:1717` |
| Header save | `Update <id> header` | `:1777` |
| File rename | `Rename <id> to <newstem>` | `:1805` |
| Owner transfer | `Transfer <id> to <user>` | `:1823` |
| Delete item | `Delete <id>` | `:1845` |
| Move note | `Move <id> to <folder or (root)>` (uses the raw request folder) | `:505` |
| Folder create / delete / rename / settings | `Create folder <p>` / `Delete folder <p>` / `Rename folder <a> to <b>` / `Update settings for folder <p>` | `:474`, `:559`, `:624`, `:651` |
| Submodule | `Convert folder <p> to a submodule` / `Unlink submodule folder <p> (repo kept on Forgejo)` | `:755`, `:788` |
| Attachment | `Upload <f> to <p or (root)>` / `Delete <f> from …` / `Rename <a> to <b> in …` | `:1096`, `:1129`, `:1189` |
| Reading note | `Start reading notes for <f>` / `Update the reference of <f>` | `:1293`, `:1302` |
| Highlights | `Highlight page <n> of <f>` / `Comment on a highlight in <f>` / `Remove a highlight from <f>` | `:1429`, `:1442`, `:1449` |
| Scope settings | `Create project <slug>`, `Create note base <slug>`, `Update <slug> settings`, `Archive <slug>`/`Unarchive <slug>`, `Add <u> to <slug>`, `Remove <u> from <slug>`, `Set <slug>'s <status> color`, `Update <slug> statuses`, `Enable/Disable research workflow in <slug>`, `Encrypt project <slug>`, `Delete project <slug>`, `Delete note base <slug>` | `:2438`, `:2470`, `:2667`, `:2678`, `:2699`, `:2711`, `:2533`, `:2579`, `:2601`, `:2742`, `:3065-3101` |
| Users / templates | `Provision <u>`, `Update <u> profile`, `Update <u> profile (via metroon)`, `Ensure personal project for <u>`, `Save template <type>/<name>` | `:2020`, `:2034`, `:2060`, `:2173`, `:2098` |
| Migrations | `Move <slug> to the research workflow: existing tasks become investigations` (user `praxis`) | `:2645` |

### 5.4 History and restore

- History: `git log --follow --date=iso-strict` on the item's current relpath, returning `[{sha, author (name), date, message}]` newest first (`app/git_store.py:136-153`; `main.py:1850-1856`).
- Restore: reads the **body** at `<sha>:<current relpath>` and saves it as an ordinary body save, with the current version as base (`main.py:1859-1874`).
  - Header fields are never restored.
  - Using the *current* relpath means restoring a commit made before a rename or move fails with 404 ("version could not be found").
  - Restore on a KB does not trigger the archeion mirror, while the project route does (`main.py:3362-3364` vs `:3025-3029`).

### 5.5 Concurrency

- `git_store.LOCK` is one `threading.Lock` for all repos (`app/git_store.py:35`). Every mutating helper holds it for its full read-check-write-commit sequence. The vault idle sweep and shutdown also take it (`main.py:43-44`, `:61-62`).
- Body save is optimistic: if `base_version` ≠ the current blob, a 3-way `git merge-file` over bodies runs. A clean merge is committed. A conflict returns 409 with the conflict markers and writes nothing. If the base blob is unreadable, the save returns 409 with the current body (`main.py:1661-1730`; `app/git_store.py:201-222`).
- A missing or omitted `base_version` means last write wins.
- Header saves have no version check (last write wins).
- state.db has its own `RLock` (`app/state_db.py:30`).

---

## 6. Encryption (`app/vault.py`)

- **Unit:** a whole project. KBs can't be encrypted.
- **Sealed state** on disk: `projects/<slug>/project.yml` (plaintext, includes `vault_salt`) + `vault.enc`. `vault.enc` is `nonce(12 bytes) || AES-256-GCM(key, tar)`, no AAD. The tar is uncompressed (`mode "w"`) and holds `tasks/`, `knowledge/` and `.git/` at the top level (`app/vault.py:41-49`, `:123-133`). Writes are atomic: `vault.tmp` then `replace` (`:131-133`).
- **Key:** `scrypt(secret, salt, n=2^14, r=8, p=1, len=32)` (`:47-49`, `:86-88`).
  - `secret` = `secrets.token_urlsafe(24)` (32 characters), generated by the server, shown once, never stored (`:79-83`).
  - The salt is 16 random bytes, stored as hex in `project.yml` (`:43`, `:175-176`).
  - Nothing stored verifies the secret. A wrong secret is detected only by the GCM tag failing (`:136-145`). `schema.md:1058-1059` mentions "a hash to check a re-entered one". No such hash exists.
- **Encrypt** (admin, `main.py:2726-2743`; `app/vault.py:148-177`):
  1. Init a standalone git repo at `projects/<slug>/` and give it an "Initial import" baseline commit.
  2. Move `tasks`, `knowledge` and `.git` into a staging dir, seal it, and delete the plaintext.
  3. Save the salt.
  4. Rebuild the (now empty) index scope.
  5. Drop the project's state.db rows.
  6. Commit `Encrypt project <slug>` in the workspace repo, which records the deletions.
  - **The plaintext history stays in the workspace repo's past commits.** Encryption protects only new content.
- **Unlock** (any member, `main.py:2746-2758`; `app/vault.py:180-205`):
  1. Decrypt into a new random scratch dir (tar `filter="data"`).
  2. Register `{path, last_used, secret}` in memory.
  3. Open the inner repo, rebuild the index for the scratch path, and run the pending research migration.
  - Unlock is idempotent: a second unlock returns the open path without checking the secret.
  - The open state is **shared by all users**, not per session.
- **Lock** (admin `POST .../lock`, idle sweep every 60 s after `IDLE_TIMEOUT` of inactivity, or app shutdown; `main.py:37-45`, `:2761-2765`, `:61-62`; `app/vault.py:208-245`): re-tar the scratch dir (including new commits), reseal with the stored secret and the same salt (fresh nonce), then wipe the scratch dir and forget the repo handle.
  - Logout does **not** lock, even though the docstring at `app/vault.py:209` says it does (`main.py:1981-1984`).
  - Activity means any `resolve_scope`/`active_dir` call (`app/vault.py:104-113`).
- **Locked project, as seen by the API:**
  - Every content route goes through `resolve_scope`, which raises `ProjectLocked`. The response is HTTP **423** `{"locked": true, "slug", "detail"}` (`main.py:77-79`).
  - Config, member and lock-status routes keep working. `GET .../lock-status` returns `{encrypted, open}` (`main.py:2721-2723`).
  - Home aggregations skip locked projects silently (`main.py:2120-2121`).
  - Encrypted projects are excluded from: Now, status requests (`main.py:2207-2213`, `:2262-2263`, `:2357-2358`), archeion mirroring (`main.py:329-336`) and submodule folders (`main.py:697-702`).
- **A crash loses unsealed changes** made since the last lock: the scratch copy lives in RAM-backed `/dev/shm`, and resealing happens only on lock.

---

## 7. Entity-relationship diagram

```mermaid
erDiagram
    WORKSPACE ||--o{ PROJECT : "projects/<slug>/"
    WORKSPACE ||--o{ KNOWLEDGE_BASE : "knowledge-bases/<slug>/"
    WORKSPACE ||--o{ USER_PROFILE : "users/<username>.yml"
    WORKSPACE ||--o{ TEMPLATE : "templates/<type>/<name>.md"

    PROJECT {
        string slug PK "dir name, immutable"
        string name
        string icon
        map members "username->role"
        string workflow "research|none|absent"
        list statuses
        map kind_statuses
        map status_colors
        list archived_statuses
        bool archived
        bool personal
        string vault_salt "hex; present => encrypted"
    }
    KNOWLEDGE_BASE {
        string slug PK "dir name, immutable"
        string name
        string icon
        map members
        bool archived
    }
    USER_PROFILE {
        string username PK
        string full_name
        string photo "data URI"
        string email "OIDC link"
    }
    TEMPLATE {
        string type "task|knowledge|investigation|artifact"
        string name PK "sanitized .md"
    }

    PROJECT ||--o| VAULT : "vault.enc when encrypted"
    PROJECT ||--o{ ITEM : "contains (scope)"
    KNOWLEDGE_BASE ||--o{ ITEM : "contains (knowledge only)"
    PROJECT ||--o{ FOLDER : "knowledge/<path>"
    KNOWLEDGE_BASE ||--o{ FOLDER : "knowledge/<path>"

    ITEM {
        string id PK "type-YYYY-NNN, unique per scope"
        string type "task|knowledge"
        string parent FK "-> ITEM(type=task)"
        string owner FK "-> username"
        list assigned_to "usernames"
        list tags
        date created
        date updated
        string status "task"
        string due_date "task"
        string priority "task, optional"
        string kind "investigation|task|artifact"
        string hypothesis
        string proof_criterion
        string artifact_type "paper|patent|release"
        list evidence "-> ITEM ids (investigations)"
        string pdf "reading note -> ATTACHMENT filename, same folder"
        string bibtex
        string bib_source
        string filename "default <id>.md, renamable"
    }
    ITEM }o--o| ITEM : "parent (must be task)"
    ITEM }o--o{ ITEM : "evidence (artifact->investigation)"
    ITEM }o--o{ ITEM : "[[id]] body links (untracked)"
    ITEM }o--o| FOLDER : "lives in (notes only)"
    ITEM |o--o| ATTACHMENT : "reading note via pdf: + same folder"
    ITEM }o--o{ ATTACHMENT : "embed URL in body"

    FOLDER {
        string path PK "relative to knowledge/, changes on rename"
        string owner "folder.yml"
        string type "normal"
        list users "write ACL"
    }
    FOLDER ||--o{ FOLDER : "subfolder"
    FOLDER ||--o{ ATTACHMENT : "file + .attachments.yml"
    FOLDER |o--o| SUBMODULE : ".submodules.yml at notes root"

    SUBMODULE {
        string path PK
        string owner
        string remote "Forgejo clone URL"
    }
    ATTACHMENT {
        string folder PK
        string filename PK
        string owner
        date uploaded
    }
    ATTACHMENT ||--o{ HIGHLIGHT : ".highlights.yml[filename]"
    HIGHLIGHT {
        string id "8 hex"
        int page
        list rects
        string text
        string comment
        string color
        string author
        date created
    }

    NOW_ITEM {
        string username PK
        string project PK "slug"
        string task_id PK
        int position
        string started_at
    }
    STATUS_REQUEST {
        int id PK
        string project
        string task_id
        string requester
        string from_status
        string to_status
        string note
        string state "pending|rejected"
        string decision_note
        string created_at
    }
    NOW_ITEM }o--|| ITEM : "points at task (state.db)"
    STATUS_REQUEST }o--|| ITEM : "about task (state.db)"
    INDEX_ROW {
        string scope_dir PK "abs content dir"
        string id PK
        string path
        json data_json "derived"
    }
    INDEX_ROW |o--|| ITEM : "cache of"
```

---

## 8. Disagreements between `docs/design/schema.md` and the code

1. **Version token.** The doc says the "blob sha of its body" (`schema.md:1002`). The code uses the blob of the whole file (`app/git_store.py:109-120`).
2. **Vault secret check.** The doc mentions "a salt and a hash" (`schema.md:1058`). Only the salt is stored; the GCM tag is the check.
3. **Logout locking.** `vault.lock_project`'s docstring lists logout as a trigger (`app/vault.py:209`). Logout only clears the session (`main.py:1981-1984`).
4. **ID scan.** The doc says `find_path_by_id` "scans for the `id:` field inside each file" (`schema.md:240`). It queries the SQLite index (`app/index.py:119-123`). The same section says `GET .../tags` scans files (`schema.md:942-944`); it uses the index too (`app/index.py:126-130`).
5. **Templates.** The doc's workspace layout and template list omit `knowledge/reading.md` (`schema.md:253-269`), which ships and is used by reading notes.
6. **Project.yml example.** The example omits `workflow`, `kind_statuses`, `archived_statuses`, `archived`, `personal` and `vault_salt` (`schema.md:52-68`).
7. **Encryption and history.** The doc presents encryption as keeping a project "off any second copy". Plaintext history stays in the workspace repo, and index rows of unlocked projects stay in `.praxis-index.db` (section 4).
8. **Deleting a note.** The doc says deleting a note has no "still referenced elsewhere" case (`schema.md:543-545`). True for `parent`, but `[[id]]` links, `evidence` and reading-note links are not checked either way.
9. **`sync_checkout` docstring.** It says praxis never commits inside a submodule checkout (`app/submodules.py:188`). `commit_changes` does commit there, then pushes immediately (`app/submodules.py:306-349`).
