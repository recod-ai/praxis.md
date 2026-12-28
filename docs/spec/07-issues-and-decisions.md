# 7. Known issues and decisions for v2

Everything the survey found that a rewrite should **decide on purpose** rather than copy. Each entry says what
happens today and where it is specified in detail; the last column is a suggestion, not a decision. Items are
deduplicated across the other documents, which keep the full evidence (`file:line`, tests, probes).

Severity: **S** security, **D** data integrity or data loss, **C** consistency / contract design.

## 7.1 Security

| # | Today | Detail | Suggestion for v2 |
|---|---|---|---|
| S1 | *(fixed 2026-12-27: one grammar, `config.USERNAME_RE`, at dev login, member add and OIDC provisioning; profile save only writes the session's own, already valid, user)* *(partly fixed 2026-10-31: member add validates new usernames)* Usernames are never validated (dev login, member add, profile save) and are used in file paths (`users/<u>.yml`, `projects/personal-<u>`). `../` reaches outside the intended directory. An empty username "logs in" and then gets 401 everywhere. | [3a §1.5, §1.9, §5.7](03a-api-identity-and-admin.md#15-post-apilogin-mainpy1973-1978) | One username grammar (e.g. `^[a-z0-9][a-z0-9._-]{0,63}$`), enforced at every entry point. |
| S2 | *(fixed 2026-12-27: `config.get_template` looks a name up among its folder's files, never joins it into a path)* The `template` name on item create is not sanitized: `../../…` reads any server file into a new item's body. | [3b §3.4](03b-api-content.md#34-post-items--create-project-2978-kb-3313) | Resolve templates by name inside the templates dir only. |
| S3 | *(fixed 2026-10-31, see UC-4)* Adding a member with `email` overwrote that user's login email. Any scope admin can re-point another person's OIDC sign-in. | [01 E-7](01-business-rules.md#4-edge-cases-and-exceptions-numbered) | The email belongs to the identity provider; scope admins invite, they don't edit identities. |
| S4 | *(fixed 2026-12-27: `open: true` in project.yml/kb.yml; existing memberless scopes get it once at startup; adding the first member closes the scope)* Removing the last member writes `members: {}`, which means "open": every logged-in user becomes admin. | [01 E-2](01-business-rules.md#4-edge-cases-and-exceptions-numbered), [3a §5.8](03a-api-identity-and-admin.md#58-delete-apiprojectsslugmembersusername-mainpy2705-2714) | Make "open" an explicit flag; never derive it from an empty map. |
| S5 | *(fixed 2026-12-27: removing or demoting the last admin answers 409)* Nothing stops removing or demoting the last admin, oneself included. | [01 E-1, E-3](01-business-rules.md#4-edge-cases-and-exceptions-numbered) | Refuse the change that leaves a scope without an admin. |
| S6 | *(fixed 2026-12-27: the secret is checked even when the project is already open. Decision: any member, guests included, may unlock — reading needs it; only admins lock)* Unlocking an already-open project accepts any secret. Any member, guests included, can unlock; only admins can lock. | [01 E-12, E-13](01-business-rules.md#4-edge-cases-and-exceptions-numbered) | Always verify the secret; decide who may unlock. |
| S7 | *(decided 2026-12-27: state it. Settings and the encrypt confirmation say that earlier versions stay in the server's history and the archeion mirror. Purging is not done)* Encrypting a project leaves its plaintext in the workspace git history, in `.praxis-index.db` (rows of every unlock accumulate) and in the archeion mirror. | [2 §4, §6](02-data-model.md#6-encryption-appvaultpy) | Either purge history and mirror at encryption time or state plainly that encryption protects only new content. |
| S8 | *(fixed 2026-12-27: every Markdown surface goes through `core/sanitize.js`; history entries use `textContent`; titles, names, tags and file names are escaped wherever the client builds HTML — that last part was a wider stored XSS, found while testing S8)* Normal notes render markdown as raw HTML without sanitizing (submodule notes are sanitized). History entries render commit messages, which contain user-supplied names, with `innerHTML`. | [6 §3](06-client-and-navigation.md#3-links-inside-markdown), [5 open questions](05-external-dependencies.md#open-questions-and-inconsistencies) | Sanitize all rendered user content. |
| S9 | *(fixed 2026-12-27: `nosniff` on every user file, and a sandboxing CSP on all but PDFs, for attachments and submodule files alike)* Uploaded SVG attachments are served inline without CSP or `nosniff` (submodule files get both). | [3b §4.3](03b-api-content.md#43-get-attachmentsfilenamefolder-project-2876-kb-3218) | Same headers for every user-supplied file. |
| S10 | *(fixed 2026-12-27: restore `sha` and save `base_version` must be hex, else 400)* Item restore `sha` and save `base_version` go to git unvalidated (the submodule variants validate). | [3b §12](03b-api-content.md#12-open-questions--inconsistencies--code-vs-doc-disagreements) | Validate as hex object ids. |
| S11 | *(fixed 2026-12-27: `Secure` cookie by default in OIDC mode, `PRAXIS_SECURE_COOKIE` overrides; the server refuses to start in OIDC mode with the default or an empty secret)* Session cookie is not `Secure`; the secret defaults to `dev-only-insecure-secret`. | [3a §0.2](03a-api-identity-and-admin.md#02-session-and-cookie-mainpy63-74) | `Secure` in production; refuse to start in OIDC mode with the default secret. |
| S12 | *(fixed 2026-12-27: templates are changed by site admins only, `PRAXIS_SITE_ADMINS`; listing needs login)* Any logged-in user, guests of every scope included, can overwrite the global templates. Listing templates needs no login. | [3a §2](03a-api-identity-and-admin.md#2-templates) | Decide who owns templates (per scope? site admins?). |
| S13 | *(fixed 2026-12-27: accepting needs edit access to the project, as a header save does)* A task owner demoted to guest can still accept a status request, which writes the header. | [01 E-20](01-business-rules.md#4-edge-cases-and-exceptions-numbered) | Accept goes through the same role gate as a header save. |
| S14 | *(fixed 2026-12-27: membership is checked first; outsiders get 404)* `POST /api/me/now` answers 400 "encrypted" before checking membership, revealing the project to non-members. | [3a §3.4](03a-api-identity-and-admin.md#34-now-private-focus-list) | Authorize first. |

## 7.2 Data integrity

| # | Today | Detail | Suggestion for v2 |
|---|---|---|---|
| D1 | Item ids are `max + 1` over the index, so deleting the newest item frees its id. Now entries, requests, `[[id]]` links and `evidence` then point at the new item. | [2 §2.3.4](02-data-model.md#234-id-generation-appindexpy133-145) | Ids are never reused (stored counter or random ids). See [8](08-identity-and-addressing.md). |
| D2 | Two files with the same `id`, or a `.md` without `id`, make the startup index rebuild raise. | [2 §2.3.6](02-data-model.md#236-invariants-and-failure-modes) | Index what it can, report the rest. |
| D3 | `status` is never validated against the board (null and unknown names accepted); such tasks vanish from every board. `parent` can point at itself or form cycles (a self-parented item can't be deleted). `new_owner`, `assigned_to` and folder `users` are not checked against members. | [01 E-40, E-42, E-5](01-business-rules.md#4-edge-cases-and-exceptions-numbered) | Validate on write. |
| D4 | Turning the research workflow off leaves investigations and artifacts in statuses the plain board lacks; every later task-status save then fails with 409. | [01 E-47](01-business-rules.md#4-edge-cases-and-exceptions-numbered) | Define what happens to kinds when the workflow is switched off. |
| D5 | Saving one research kind's status list deletes pending requests that target the other kinds' statuses. | [3a §5.3](03a-api-identity-and-admin.md#53-put-apiprojectsslugstatuses-mainpy2585-2591-logic-in-_apply_statuses-mainpy2537-2582) | Remap per kind. |
| D6 | Restore overwrites edits made after the restore point (it saves with base = current), restores the body only, cannot reach versions from before a rename or move, and commits as `Edit <id>`. | [3b §3.13](03b-api-content.md#313-post-itemsitem_idhistorysharestore-project-3025-kb-3362) | Decide: restore = new version of body + header, followed across renames, with its own commit message. |
| D7 | Creating a folder at an existing path re-owns it and resets its write list. | [01 E-32](01-business-rules.md#4-edge-cases-and-exceptions-numbered) | 409 when it exists. |
| D8 | Deleting a folder needs ownership of every *note* inside, but silently deletes other people's attachments, highlights and subfolders, and breaks a nested submodule. | [01 E-33](01-business-rules.md#4-edge-cases-and-exceptions-numbered), [3b §2.3a](03b-api-content.md#23-delete-foldersfolder_pathpath--delete-or-unlink-project-2785-kb-3131) | One ownership rule covering everything the delete removes. |
| D9 | Folder write lists are not inherited; writing into a missing folder creates it with no owner, which anyone can then claim. | [01 E-30, E-31](01-business-rules.md#4-edge-cases-and-exceptions-numbered) | Inherit from the nearest configured ancestor; implicit folders inherit too. |
| D10 | A reading note finds its PDF by `pdf:` filename **and** same folder. Moving the note alone breaks the link silently and the next "Start reading" makes a second note. Deleting the PDF leaves the note with a dangling `pdf:`. | [01 E-36, E-51](01-business-rules.md#4-edge-cases-and-exceptions-numbered) | Link by attachment id (see [8](08-identity-and-addressing.md)). |
| D11 | A regular project named "Personal Bob" takes the slug `personal-bob`, which Bob's personal project then resolves to. | [3a §3.3](03a-api-identity-and-admin.md#33-get-apimepersonal-project-mainpy2165-2174) | Reserve the namespace or flag personal projects outside the slug. |
| D12 | Every commit runs `git add -A` on the whole workspace, sweeping hand edits anywhere into the next app commit, attributed to whoever saved. | [2 §5.2](02-data-model.md#52-commit-mechanics) | Stage only the paths the operation wrote. |
| D13 | Unlocked vaults live in RAM (`/dev/shm`, 64 MB by default in Docker); commits since the last seal are lost on a crash. | [2 §6](02-data-model.md#6-encryption-appvaultpy), [5 §10](05-external-dependencies.md#10-deployment-agorae) | Reseal periodically, or seal per commit. |
| D14 | No backups: agorae provisions a `praxis-workspace` repo and a push token that praxis never uses. `state.db` and the vaults are not backed up at all. | [5 §10](05-external-dependencies.md#10-deployment-agorae) | Make backup a first-class job. |
| D15 | `updated` is not bumped on file rename, move, status remap or reference `pdf:` rewrite. | [2 §2.3.3](02-data-model.md#233-frontmatter-keys) | Decide what `updated` means. |
| D16 | Attachment-link rewriting is a regex over raw text of every file in the scope: it ignores the URL's scope, and edits code blocks and frontmatter. | [3b §2.7](03b-api-content.md#27-attachment-link-rewriting) | Links by id need no rewriting (see [8](08-identity-and-addressing.md)). |
| D17 | Moving a file to another submodule silently moves it inside the source repo instead. | [3b §7.6](03b-api-content.md#76-post-submodule-entriesmove--renamemove-project-2847-kb-3189) | Refuse cross-repo moves or implement them. |
| D18 | Legacy note-base notes outside `knowledge/` are indexed but not mirrored and not handled by folder views. | [2 §1.2](02-data-model.md#12-tree) | Migrate them into `knowledge/`. |

## 7.3 Contract consistency

| # | Today | Detail | Suggestion for v2 |
|---|---|---|---|
| C1 | A body save the user may not make returns **409** (string detail), the same status as a merge conflict (object detail); the header save uses 403. | [3b §3.5](03b-api-content.md#35-put-itemsitem_id--body-save-project-2985-kb-3322) | 403 for permissions, 409 only for conflicts. |
| C2 | 401 means both "not logged in" and "wrong project password". | [3a §5.9](03a-api-identity-and-admin.md#59-encryption) | Distinct codes (e.g. 403 or 422 for the password). |
| C3 | The version token is the blob of the **whole file**, so a header-only change makes the next body save take the merge path and report `merged: true` (spurious banner); header saves are last-write-wins with no version at all. | [3b §3.6](03b-api-content.md#36-what-version-is), [2 §2.18](02-data-model.md#218-version-token-git-blob-sha) | Version body and header separately, or version the header too. |
| C4 | The header save is a full replace (omitted fields are cleared) except the research fields, where omitted means unchanged. | [01 §2.3](01-business-rules.md#23-header-vs-body-save-rules-the-central-split) | One rule: PATCH semantics for every field. |
| C5 | `item_changed` is not published for folder settings, highlights or any submodule write; a user's other tabs ignore their own events; an item opened from Home gets no live updates. | [3b §8](03b-api-content.md#8-events-sse), [6 §11](06-client-and-navigation.md#11-sse-live-update-client) | Every committed change publishes; events carry a client/session id, not just the username. |
| C6 | The archeion mirror runs synchronously inside the request, with no lock on the shared clone. Gaps: project submodule conversion and note-base restore don't mirror *(both fixed 2026-12-27: one route implementation for both kinds, app/api/scope_*.py)*. | [5 §4](05-external-dependencies.md#4-archeion-read-only-mirror-apparcheion_mirrorpy) | A background queue, one worker per repo. |
| C7 | *(fixed 2026-12-27: `app/settings.py` loads `.env` and reads every variable)* `archeion_mirror` and `submodules` read their env vars before `config` loads `.env`. | [5 open questions](05-external-dependencies.md#open-questions-and-inconsistencies) | Load configuration once, first. |
| C8 | OIDC callback failures are 500; logout doesn't end the OIDC session. | [5 §1](05-external-dependencies.md#1-oidc-login-via-metroon) | Handle provider errors; RP-initiated logout. |
| C9 | Presence has no leave call; an entry expires only when someone else touches the same item. | [3b §3.14](03b-api-content.md#314-post-itemsitem_idpresence-project-3032-kb-3367) | Expire on read; leave on editor close. |
| C10 | Create routes return 200, not 201. | [3a §8](03a-api-identity-and-admin.md#8-open-questions-and-inconsistencies-for-the-rewrite) | Keep 200 if the old client must work against v2. |
| C11 | The URL never reflects state: no deep links, Back leaves the app, reload returns to Home; no `beforeunload` guard. | [6 §1](06-client-and-navigation.md#1-headline-the-url-carries-no-state) | See [8](08-identity-and-addressing.md). |
| C12 | `[[id]]` resolves only in the current scope; attachment URLs carry a scope slug that the client ignores on click. | [6 §3](06-client-and-navigation.md#3-links-inside-markdown) | See [8](08-identity-and-addressing.md). |
| C13 | Workspace commits are authored with the profile's full name; submodule and mirror commits with the bare username. | [3b §12](03b-api-content.md#12-open-questions--inconsistencies--code-vs-doc-disagreements) | One author identity. |
| C14 | localStorage keys mix `_`, `-` and `.` separators, and `praxis.showArchived.<slug>` is not namespaced by scope type. | [6 §7](06-client-and-navigation.md#7-localstorage--sessionstorage-keys) | One prefix and scheme. |
| C15 | 21 rules are enforced only in the browser (title required, status reset on kind change, drag handles, priority sort, Home buckets, photo size, …). | [01 §5](01-business-rules.md#5-rules-that-live-only-in-the-browser-rewrite-must-place-them) | Decide, rule by rule, which ones become server rules. |
| C16 | The single global `threading.Lock` and in-memory event bus, presence and vault registry assume one process with one worker. | [2 §0](02-data-model.md#0-ground-rules-the-current-system-follows) | Decide whether v2 must scale beyond one process. |

## 7.4 People, names and membership: plan for v2

Adding people to a project works, but it was bumpy. Names often showed as bare usernames. The picker listed some
people twice. It guessed usernames in the browser. And it reported errors with `alert()`. The fixes of 2026-10-31
(UC-4) smooth the current version. These are the underlying causes v2 should remove:

| # | Today | Why it hurts | Direction for v2 |
|---|---|---|---|
| P1 | A person's name and photo live in up to three places: praxis's `users/<u>.yml`, metroon's profile, and the signup request. praxis learns them only through `profile-sync` (when someone saves their metroon profile *and* already has a praxis account), at sign-in (since 2026-10-31), or from the directory at read time. | Names go missing or stale, depending on the order things happened. | metroon (the identity provider) is the single source of name and photo. praxis keeps only a cache keyed by the person's id, refreshed on sign-in and on a short TTL, and never treats its copy as authoritative. |
| P2 | Identity is a praxis username derived from the email's local part (`ana`, then `ana-2`, …). The email is the only link to metroon, and a scope admin could edit it (S3). | Two systems guess the same name independently. A changed email orphans the account. | Key people by the OIDC `sub` (stable, issued by metroon). The username becomes a display handle. The email is read from the identity provider, never written by praxis. |
| P3 | Adding someone who never signed in creates their account on the spot (provisioning), so praxis accumulates accounts for people who may never come. | Many dormant accounts; the picker can't tell "invited" from "active". | Membership by **invitation**: a pending membership keyed by email or `sub`, turned into a real one at first sign-in, visible as "invited" in Settings and revocable. |
| P4 | The picker loads every person in the client (`/api/people`) and filters there. Photos are data URIs inside YAML in git. | Doesn't scale past a lab; the git history carries every photo ever set. | Server-side search (`GET /people?q=`) returning `{id, name, photo_url, handle, state: member \| account \| invitable}`. Photos are served by URL, out of git. |
| P5 | Membership rules have gaps: removing the last member opens the scope to everyone (S4), the last admin can leave (S5), and roles change with no confirmation. | Accidental lock-outs or accidental openness. | An explicit "open" flag. Refuse the change that leaves no admin. Confirm demoting or removing yourself. |
| P6 | Every place that shows a person builds its own label (`displayNameFor`, `avatarHTML`, picker rows, member rows). | Inconsistent names and photos across views. | One person component (avatar, name, handle, hover card) used everywhere. |
| P7 | Member changes publish no live event; other admins' Settings and pickers go stale. | Two admins editing members at once see old lists. | Publish `members_changed` and refresh pickers on it. |

## 7.5 Where `docs/design/schema.md` disagrees with the code

The code is right about what happens; the design doc is out of date on these points.

1. The version token is the blob of the whole file, not of the body.
2. Restore does not merge with later edits; it overwrites them.
3. The vault stores only a salt, not "a salt and a hash"; there is no password rotation route; logout does not lock.
4. Item lookup and tags read the SQLite index; they don't scan files.
5. Archiving changes three things (sidebar, My tasks, To close), not two.
6. Dev login takes any typed username; it isn't a dropdown of known users.
7. File rename works for tasks too, not only notes.
8. `item_changed` is not published for every committing request (C5).
9. A guest *can* change state: status requests, accepting as a demoted owner, Now, unlock.
10. Deleting a folder doesn't protect other people's attachments, highlights or empty subfolders.
11. `templates/knowledge/reading.md` exists (five knowledge templates, not four).
12. New projects use the research workflow, whose task board has three statuses, not six.
13. The README says note bases have no membership; they have the full role model.
14. The archeion mirror exists, although the design doc's open items say there is no remote.
