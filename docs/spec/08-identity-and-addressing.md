# 8. Identity and addressing

The rewrite's first stated goal is links that carry a folder or file identifier, so that navigation can be
shared and survives renames. This document gathers what exists today, why it falls short, and the requirements
a new scheme has to meet. The last section sketches options; none of it is decided.

## 8.1 What identifies things today

| Thing | Identifier | Unique within | Survives rename / move? | Persisted where |
|---|---|---|---|---|
| Project, note base | slug (`[a-z0-9-]+`, `personal-<user>`) | its kind (a project and a note base can share a slug) | The app never renames a slug; a manual directory rename breaks state.db rows, embed URLs, mirror and submodule repo names | directory name |
| Item (task, note) | `id`: `task-2026-004`, `knowledge-2026-003` | **one scope**; reused after the newest is deleted | Yes: file rename, move, folder rename, owner transfer | frontmatter `id:` |
| Item file | filename stem (default = id) | its directory | No | file name |
| Folder | path under `knowledge/` (`Lab meetings/2026`) | scope | **No**: its own rename and any ancestor's rename change it | directory path |
| Attachment | `(scope, folder path, filename)` | scope | **No** | file name + `.attachments.yml` key |
| Highlight | 8 hex chars | `(folder, PDF filename)` | Re-keyed by server code when the PDF is renamed | `.highlights.yml` |
| Reading note ↔ PDF | `pdf: <filename>` + same folder | folder | Breaks when the note alone is moved | frontmatter |
| Submodule file | `<submodule folder>/<path in repo>` | scope | No | the repo |
| Version | git blob sha of the whole file | — | changes on every write | git |

Full detail: [2 §3.2](02-data-model.md#32-identifier-stability-important-for-the-rewrite).

## 8.2 How things are addressed today

- **The browser URL carries no state.** No route, no hash, no history entries. Reload returns to Home; Back
  leaves the app ([6 §1](06-client-and-navigation.md#1-headline-the-url-carries-no-state)).
- **Inside notes** there are two link forms ([6 §3](06-client-and-navigation.md#3-links-inside-markdown)):
  - `[[knowledge-2026-003]]`: resolved against the items of the **current scope** in the browser. The same id
    exists in other scopes, so a link copied across scopes silently points at another item; a deleted id can be
    reused by a new item.
  - `/api/projects/<slug>/attachments/<file>?folder=<path>`: an absolute API URL. It works as an `<img>` source,
    but a click re-resolves the file in the current scope, ignoring the slug. It stays correct only because the
    server rewrites every matching string in every file of the scope when a folder or attachment is renamed
    ([3b §2.7](03b-api-content.md#27-attachment-link-rewriting)).
- **Relationships** (`parent`, `evidence`, Now, status requests) use item ids, scoped by project slug where they
  leave the scope.

## 8.3 Requirements for v2

Collected from the user's goal and from the failure modes above.

1. **Every navigable thing has a URL**: Home tabs, a scope's views, a folder, an item (with its view mode), an
   attachment in the viewer or PDF reader (optionally a page or highlight), a submodule file. Opening the URL
   in a new tab restores that view, after login if needed. Back and Forward move between views.
2. **Stable identity for folders and attachments**, not only items: a link keeps working after the target is
   renamed or moved, without rewriting the documents that contain it.
3. **Identifiers are never reused** and are unique beyond one scope, so that a link copied anywhere means one
   thing. Scope-local display ids (`task-2026-004`) can stay as a human label.
4. **Identity lives in the files.** The files plus git are the source of truth today, and the index is rebuilt
   from them, so an id that exists only in a database would be lost on rebuild. Folder and attachment ids
   therefore belong in `folder.yml` and `.attachments.yml` (or their v2 equivalents), item ids in frontmatter.
5. **Old links keep resolving**: existing `[[id]]` links and `/attachments/<file>?folder=` URLs inside notes,
   and any v1 URL someone saved, map to the new addresses (by lookup or redirect) during and after migration.
6. **Readable URLs are optional, stable ids are not.** A URL may carry a readable slug for humans, but it is
   resolved by the id, so a stale slug still works.
7. **Authorization is unchanged by addressing**: an id never grants access; a URL to a scope the viewer can't
   see answers like today (403/404 without revealing more).

## 8.4 Options (to discuss, not decided)

**A. Keep paths, add aliases.** Folders and attachments stay path-addressed. Every rename records
`old path → new path` in a redirect table that the resolver follows. This is the smallest change, but chains of
renames, deletes then re-creates at the same path, and cross-scope copies stay ambiguous, and the link
rewriting has to stay.

**B. Opaque ids in the sidecars (suggested).** Every folder gets `id:` in `folder.yml`; every attachment gets
an `id` in its `.attachments.yml` entry; every item gets a global `uid` beside its display `id`. Use a sortable
random id (ULID or UUIDv7) so ids are never reused and never collide across scopes. Markdown links refer to
ids, for example `[[n:01J…]]` for a note, `![](att:01J…)` for an attachment, `[[f:01J…]]` for a folder,
rendered with the current title. A rename touches only the sidecar entry, and nothing else needs rewriting. The
reading note points at its PDF by attachment id, which removes D10. Browser routes take the form
`/s/<scope-slug>/f/<folder-id>/<readable-path>` and `/s/<scope-slug>/i/<uid>/<readable-title>`, where only the
ids are authoritative. The migration assigns ids to everything once and rewrites the existing links one time.

**C. Content addressing.** Address by content hash. This doesn't fit editable notes, whose content changes
on every save, so it isn't pursued.

Whatever the choice, the open questions are these:
- Should ids be global or scope-qualified in URLs, given that an item can't move between scopes today?
- Should a link to a deleted item show a tombstone ("deleted by X on …"), which needs a record of deletions?
- What about addressing inside a PDF (page, highlight) and inside a note (heading anchors)?
