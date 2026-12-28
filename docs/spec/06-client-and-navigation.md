# 6. Client: navigation, URL model and browser-side behavior

Scope: the single-page client (`static/index.html`, `static/app.js`) as of 2026-10-26. Paths are relative to the
praxis.md repo. Every claim has a `file:line` reference into that file; since 2026-12-27 it is split into
`static/js/` (see [../design/restructure.md](../design/restructure.md)) and the functions keep their names, so search by name. The browser-only business rules are listed in
[01-business-rules.md §5](01-business-rules.md#5-rules-that-live-only-in-the-browser-rewrite-must-place-them).

## 1. Headline: the URL carries no state

- The only URL interaction in the whole client is reading `?auth_error=` once and clearing it with `history.replaceState(null, "", location.pathname)` (`static/app.js:244-247`).
- There is no `pushState`, no `hashchange` or `popstate` handling, and no route parsing. A grep over `static/app.js` for `pushState`, `.hash` and `popstate` finds nothing.
- **Consequences**:
  - **No shareable deep links.** Every page load lands on Home: `checkSession` -> `onLoggedIn` -> `loadNav` -> `selectHome` (`static/app.js:298-316, 2003-2006, 2051-2063`). Startup is `checkSession()` (`static/app.js:6161`).
  - **The Back button leaves the app.** Folder drill-down, scope changes and dialogs never touch browser history. In-app "back" is only the notes breadcrumb or back arrow (`static/app.js:5045-5088`) and closing dialogs.
  - **Reload loses the current location**: scope, folder, open item, view and Home tab.
- The only URLs that can open something directly are **raw API URLs**. Examples are `/api/projects/{slug}/attachments/{file}?folder={path}` (`app/main.py:2876-2880`) and `/api/.../submodule-file?path=…` (`app/main.py:2827-2829`). They serve the bytes inline (an image or PDF in the browser's own viewer), not the app.

## 2. Client state model (in memory only)

Global variables (`static/app.js:495-515`):

- `scope`: `{type:"project"|"kb", slug}`, or null on Home.
- `contentFilter`: `"investigations"|"tasks"|"artifacts"|"knowledge"`.
- `activeNav`: a string such as `"project-tasks:<slug>"`. It is only used for highlighting.
- `currentId`: the open item id. `repoFile` (`{path}` within `activeSubmodule`) is set when a submodule note is open (`:503`, `:5206`).
- `currentVersion`, `docDirty`.
- `currentView`: `"home"|"list"|"kanban"|"notes-list"|"notes-grid"|"members"`.
- `homeBucket`: `"now"|"today"|"this_week"|"others"|"requests"|"to_close"`.
- `currentNoteFolder`: the path relative to the notes root, `""` for the root.

`selectScope(type, slug, contentType)` resets `currentId`, `currentVersion` and `currentNoteFolder` to the root and (re)connects SSE. It fetches the scope config, then shows Settings (the "members" view) or a list (`static/app.js:2065-2116`). The board defaults to List and the notes to List (`:2112`).

### Identifiers available for a future URL scheme

- **Items** (tasks and notes): the id is `{type}-{year}-{NNN}`, for example `knowledge-2026-003`, unique **per scope only** (`app/index.py:133-145`).
  - The id lives in the `id:` frontmatter, and lookups go by id, never by filename (`app/main.py:1782-1786`).
  - Renaming the file (`PUT .../filename`) or moving it to another folder (`PUT .../folder`) does **not** change the id (`app/main.py:479-500, 1782-1800`). The item id is therefore already a stable identifier within `(scope type, slug)`.
- **Folders** have no id. They are addressed only by their sanitized path (`app/main.py:378-384`). Renaming one changes its path, and so does any rename of an ancestor (`app/main.py:586-633`).
- **Attachments** have no id. They are addressed by `(scope, folder path, filename)` (`app/main.py:2876-2880`).
- **Submodule files** are addressed by `submodule path + "/" + path in repo` (`static/app.js:5208-5211`).
- **Scopes** are addressed by slug. The UI offers no slug rename (only a display-name change).

## 3. Links inside markdown

Rendering pipeline: `marked` plus KaTeX (`$$…$$` display, `$…$` inline, stashed before markdown). Image width works with the `![alt|400](…)` or `![alt|50%](…)` syntax (`static/app.js:578-617`).

| Format | Produced by | Rendered as | Click behavior | Ref |
|---|---|---|---|---|
| `[[item-id]]` (regex `[\w-]+`) | "Attach note" picker (knowledge items only, current scope) | `<a class="ref-link">` showing the item title, or `<span class="ref-broken">` if the id is not in `itemsCache` | `openItem(id)` **in the current scope** | `static/app.js:619-625, 652-656, 677-700` |
| `![file](/api/{projects\|knowledge-bases}/{slug}/attachments/{file}?folder={path})` (images) and `[file](…same…)` (PDFs) | "Attach file" picker (attachments of the note's own folder) | A normal `<img>` or `<a>` | `parseAttachmentUrl` extracts `filename` and `folder`, then opens the in-app viewer or PDF reader | `static/app.js:641-666, 724-748, 3575-3577, 3600-3613` |
| Relative links and images inside **submodule** notes, e.g. `[x](other.md)`, `![](img.png)` | Repo picker (`repoRelativeLink`) | The HTML is sanitized. Relative `src` is rewritten to the `submodule-file?path=` URL. Relative `href` becomes `data-repo-path` | Opens that repo note in the editor, or the file in the viewer. External links open in a new tab | `static/app.js:5224-5281, 5321-5352, 5448-5456` |
| `http(s)://` links in normal notes | typed by hand | Plain `<a>`. Normal notes are **not** sanitized | Normal navigation (same tab) | `static/app.js:627-635` |

Notes:

- `[[…]]` only resolves against `itemsCache`, the items of the **current scope**. There is no cross-scope syntax.
  - Opened from the Home view, a link resolves against whatever `itemsCache` was last loaded (`static/app.js:2832-2839`).
  - Inside the PDF reader's live note, ref-links close the reader and call `openItem` (`static/app.js:4160-4166`).
- An attachment URL embeds the **scope slug and an absolute folder path** (scope-relative, not relative to the note).
  - A click ignores the slug in the URL and re-resolves the attachment in the **current** scope (`static/app.js:641-650, 3575-3577`).
  - Pasting a link from another scope still renders the `<img>`, because it uses the full URL, but clicking it opens the wrong scope.
- There is no `[[wiki|alias]]`, no `[[Note title]]`, no heading anchors and no backlink index for `[[…]]`. The "related notes", "citing" and "children" lists come from `parent:` and `evidence:` frontmatter, not from body links (`static/app.js:1437-1530`).

## 4. What breaks on rename or move

| Action | Effect on links | Ref |
|---|---|---|
| Rename a note's file | Nothing. Links use the id | `app/main.py:1782-1786` |
| Move a note to another folder | Nothing for `[[id]]`. Attachment links inside it keep working, because the folder param is absolute | `app/main.py:479-500` |
| Rename a folder | The server **rewrites every `/attachments/…?folder=` link** in the whole scope that points into the renamed subtree | `app/main.py:564-583, 621-626` |
| Rename an attachment | The server rewrites the matching `(filename, folder)` links in all notes of the scope, plus the reading note's `pdf:` and the highlights key | `app/main.py:1137-1190` |
| Delete an attachment, item or folder | Links are not rewritten. `[[id]]` renders as `ref-broken`. Attachment `<img>` returns 404 | `static/app.js:621-622` |
| Rename a folder that is or contains a submodule | Refused (400) | `app/main.py:604-606` |
| Rename or move inside a submodule | Plain repo semantics. No link rewriting in other files | `app/submodules.py:460-476` |
| Copy a link to another scope | `[[id]]` is ambiguous (ids repeat per scope). An attachment link opens in the wrong scope | `app/index.py:133-145` |

The link rewriting is a regex text substitution over raw `.md` files, so it also rewrites matches inside code blocks.

## 5. Main views and screens

The shell is a sidebar plus the main area: `#main-title`, filter and toggle row, and the view containers (`static/index.html:132-163`).

- **Sidebar nav**:
  - Home.
  - Projects: collapsible groups. Children are Tasks (or Investigations, Tasks and Artifacts for research projects) plus Notes. A gear opens Settings.
  - Note Bases: Notes, plus a gear.
  - Archived: a flat list.
  - Theme toggle, user, logout.
  - Refs: `static/app.js:1809-1980`. Expanded project groups are remembered in a session-only `Set` (`:1807`).
- **Home** (`#home-view`): tabs Now, Today, This week, Others, Requests and To close (`static/index.html:132-137`; `static/app.js:2841-2900`).
  - Today, This week and Others bucket the tasks from `/api/me/tasks` by due date (`static/app.js:2809-2818`).
  - Now is the private focus list (`:3036`).
  - Requests holds status-change requests, received and sent (`:3143`).
  - To close lists investigations whose tasks are all done (`:2902`).
  - There is a "+ Add personal task" button (`:2823-2830`).
  - Clicking a task calls `openTaskInProject`, which switches `scope` in memory without changing the nav or the view, then opens the editor (`:2832-2839`).
- **Board views** for a project's Tasks, Investigations or Artifacts: **List** (`#list-view`, `renderListView`, `static/app.js:3510`) and **Kanban** (`#kanban-view`, `renderKanban`, `:5780`), with drag-to-status (`:5870`). Selected via `#view-toggle` (`static/index.html:140-141`).
- **Notes views** for a project's Notes or a note base: **List** (Drive-style rows, `renderNotesList`, `static/app.js:5630`) and **Grid** (tiles, `renderNotesGrid`, `:5682`).
  - Both show subfolders, notes and attachments of `currentNoteFolder`.
  - The breadcrumb lives in `#main-title`.
  - Notes can be dragged onto folders or breadcrumbs (`:5097-5145`).
  - Submodule folders render a repo browser with clone URLs instead (`:5545-5628`).
- **Settings / Members** (`#members-view`, `renderMembers`, `static/app.js:2274`): name, icon, statuses editor, research workflow toggle, archive, encryption and members.
- **Dialogs** (`static/index.html`):
  - login (`:16`), unlock (`:33`), vault-secret (`:50`), profile (`:61`)
  - **editor** (`:236`): CodeMirror, preview, header panel, history, export PDF, fullscreen, read mode
  - ref-picker (`:361`), status-request (`:368`), user-pick (`:383`), new item (`:395`), template editor (`:434`), folder settings (`:452`)
  - attachment viewer (`:508`), **PDF reader** (`:516`: pdf.js, highlights, reference, reading notes)
  - history (`:632`)
- The editor opens as a modal `<dialog>` over the current view. A task opens in read mode and a note opens in edit mode (`static/app.js:1776-1783`).

## 6. History and back-button behavior

- Browser history is never pushed (§1). Back or Forward leaves the app, or goes to whatever page preceded it, including the OIDC redirect chain.
- Native `<dialog>` Escape fires `cancel`. For the editor, that asks for confirmation if unsaved edits are at risk (`static/app.js:902-904`). The login dialog cannot be cancelled (`:239`). Escape inside the PDF reference form closes only the form (`:3871-3876`).
- In-app "back" exists only for notes folders: a back arrow goes up one level, and the breadcrumb segments are clickable (`static/app.js:5066-5087`).
- "Version history" (`historyDialog`) is git history for an item or repo file. Restore is offered on every entry but the newest (`static/app.js:1030-1100`). It is not navigation history.

## 7. localStorage / sessionStorage keys

No `sessionStorage` is used. localStorage keys:

| Key | Values | Meaning | Ref |
|---|---|---|---|
| `praxis_theme` | `light` / `dark` | Theme; defaults to `prefers-color-scheme` | `static/app.js:52-57` |
| `praxis-header-panel-pct` | number (percent) | Editor header panel width; default 25 | `static/app.js:1235-1266` |
| `praxis.showArchived.<slug>` | `"1"` / `"0"` | Show archived statuses on the board, per scope slug (not namespaced by scope type) | `static/app.js:2270-2272, 3356-3361` |
| `praxis_pdf_marks_open` | `"1"` / `"0"` | PDF reader highlights panel open | `static/app.js:4330, 4765-4788` |
| `praxis.nav.collapsed` | JSON list of `"<projects|kbs>:<section>"` | Sidebar sections (Pinned, a group, Other) the person collapsed | `static/js/views/nav.js` |

The key naming is inconsistent: `_`, `-` and `.` separators are all used. New keys follow
`praxis.<area>.<name>` (C14); the older ones are kept so nobody loses a setting.

## 8. Keyboard shortcuts

There are **no global shortcuts**: no document-level `keydown` listener and no CodeMirror `extraKeys`. Ctrl+S is not bound. What exists:

- **Ctrl/Cmd+F** inside the PDF reader focuses the PDF find box, unless focus is in the side panel. **Enter** finds the next match and **Shift+Enter** the previous one (`static/app.js:4463-4476`).
- **Escape**: closes any native dialog, with a confirm in the editor (`:902-904`). Closes the reference editor form only (`:3871-3876`). Cancels the PDF rename (`:4308`). Leaves a live-edited reading-note block (`:4126`).
- **Enter**: adds a tag in the header tags input (`:1374-1379`). Confirms the PDF rename (`:4307`). Opens a reading-note block for editing when it has focus (`:4079-4083`).
- **ArrowUp/ArrowDown** at the start or end of a live reading-note block moves to the previous or next block (`:4133-4140`).
- **User picker combobox**: ArrowUp/Down, Enter and Escape (`:2627-2645`).

## 9. Client save protocol

### Item / repo-note body (main editor)

- **Debounce**: `AUTOSAVE_DELAY = 1500 ms` after the last keystroke, capped at `AUTOSAVE_MAX_WAIT = 8000 ms` of continuous typing (`static/app.js:760-772`).
- The trigger is `cm.on("change")`. Loads (`origin === "setValue"`) are not treated as edits. The status text reads "Unsaved changes…" (`:1170-1183`).
- **Request**: an item save is `PUT /api/{projects|knowledge-bases}/{slug}/items/{id}` with `{body, base_version: currentVersion}`. A repo note is `PUT …/submodule-file` with `{path: "<submodule>/<path>", content, base: currentVersion}` (`:786-791`).
- **Versions**:
  - `currentVersion` comes from `GET item → version` (`:1691`) or the `X-Content-Version` header (`:5427`).
  - For an item it is the **git blob SHA of the whole file**, frontmatter included (`app/main.py:1683, 1715-1723`).
  - For a submodule file it is the blob SHA of the bytes (`app/submodules.py:282-285`).
- **One request at a time**: a save attempted while one is in flight is rescheduled instead (`static/app.js:812-817`).
- **Conflict markers block saving**: if the text contains `^<<<<<<< ` and `^>>>>>>> ` lines, it is never saved. The status says "Resolve the conflict markers to save" (`:793-796, 820, 1177-1180`).
- **Responses**:
  - 200 `{ok, merged:false, version}`: adopts the version. If the user kept typing, it reschedules. Status "Saved." (`:841-848`).
  - 200 `{merged:true, body, version}`: the server did a clean three-way merge. The editor text is replaced while keeping cursor and scroll, and an info banner says "Merged automatically with another edit made at the same time." (`:831-840`; server `app/main.py:1687-1710`).
  - 409 `{detail:{conflict:true, reason, merged_body | current_body, version}}`: the editor gets `merged_body`, which contains git conflict markers, or `current_body` if the base blob is gone. The version is adopted and an error banner shows `reason` (`static/app.js:854-865`; `app/main.py:1694-1709`). The user resolves by hand, and saving resumes automatically once the markers are gone.
  - Other errors: a red status with `detail`, and `docDirty=true` (`:866-870`). Note that a permission refusal is also **409**, with a string detail (`app/main.py:1679-1681`).
  - Network error: "Could not reach the server — will retry." and a reschedule (`:872-876`).
- After a successful item save the client calls `loadItems()` to refresh the list (`:850`).
- **Leaving a document**:
  - Opening another item or repo file first runs `readyToLeaveDoc()`. That flushes any pending autosave, then `confirm()`s if the edit could not be saved (`:881-891, 1688, 5409`).
  - The dialog `close` event flushes any pending timer (`:896-900`).
  - There is **no `beforeunload` handler**, so closing the tab within 1.5 s of typing loses the edits.
- **Header panel** (`saveHeader`): saves on every field `change`. `PUT …/items/{id}/header` sends the full header payload: tags, parent, assigned_to, status, due_date, priority, kind and research fields. There is **no version or merge**: last write wins. It is serialized through `headerSaveInFlight` and `headerSavePending` (`static/app.js:1581-1666`).

### PDF reader

- The reading note autosaves at the same 1500 ms with the same `{body, base_version}`. On `merged` it replaces the text. Errors show only status text, with no conflict-marker flow (`static/app.js:4187-4224`).
- The reference autosaves to `/reading/reference` or `/reading/bibtex` (`:3796-3845`).
- Highlight comments autosave (`:4715-4740`).
- Closing the reader awaits all three flushes (`:4240-4243`).

## 10. Global fetch wrapper (vault unlock)

`window.fetch` is wrapped (`static/app.js:176-188`). On a 423 `{locked, slug}` the wrapper:

1. Shows one shared unlock dialog per slug (`:113-174`).
2. POSTs `/api/projects/{slug}/unlock {secret}`.
3. Retries the original request once.

If the user cancels, the caller still sees the 423.

## 11. SSE live-update client

- **One `EventSource` per selected scope**, opened in `selectScope` and closed in `selectHome` (`static/app.js:921-953, 2052, 2067`). There is no `onerror` handler, so it relies on the browser's automatic reconnect. Events missed while disconnected are not replayed. There is no `Last-Event-ID`.
- **`item_changed`**:
  - If `by === currentUser()`, it is ignored. This means the same user's **other tabs also ignore it**.
  - Otherwise the client calls `loadItems()` to refresh the list or board. If `id === currentId`, it shows the banner "Someone else just updated this item." with **Reload** (re-runs `openItem`, which discards any local unsaved text) and **Dismiss** (`:937-940, 1013-1018`).
- **`presence`** for the open item renders "X is also here" (`:941-943, 985-993`).
- **`scope_deleted`** (added 2026-10-31): ignored when `by` is the current user (that tab already went to Home). Otherwise the client closes the editor, goes to Home, refreshes the sidebar and shows "<name> was deleted by <user>."
- **Presence heartbeat**: `POST …/items/{id}/presence` every 8 s while an item is open, stopped when the editor closes. Repo files have no presence (`:955-983, 5418-5419`).
- **Home** has no live channel. It re-renders on `visibilitychange` when it becomes visible (`:3229-3231`).
- `openTaskInProject` (from Home) changes `scope` **without** calling `connectScopeEvents`. Items opened from Home therefore get no live updates for that project, although they do get presence heartbeats (`:2832-2839`).
