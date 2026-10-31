# praxis.md — behavior and contract specification

This specification describes **what praxis.md does**: its rules, data, interfaces and dependencies. It is
written so that a new version can be built from scratch and run **in parallel** with the current one for
testing. It records behavior, not the current implementation. Where the implementation matters to the
contract (git blob shas as versions, files as the source of truth), it is described as a contract.

- **Baseline**: commit `f56496f` (2026-10-26). Every `file:line` reference points at that commit.
- **Later additions** are folded in and marked with their date, referenced by function name instead of line:
  - 2026-10-31: deleting a project or note base ([1 UC-5b](01-business-rules.md#uc-5b-delete-a-scope), [3a §5.6b](03a-api-identity-and-admin.md#56b-delete-apiprojectsslug-project_delete-_delete_project)).
  - 2026-10-31: names from metroon and a reworked add-member flow ([1 UC-4](01-business-rules.md#uc-4-manage-members), [3a §1.2b](03a-api-identity-and-admin.md#12b-people-and-names--changes-of-2026-10-31)); the plan for people and membership in v2 is [7 §7.4](07-issues-and-decisions.md#74-people-names-and-membership-plan-for-v2).
- **Method**: the code was read in full and the test suite was used as evidence. Some behaviors were also
  confirmed by running the app against a throwaway workspace (marked "probed"). Where the code and
  `docs/design/schema.md` disagree, **the code is described** and the disagreement is noted.

## How to read it

| Document | Answers |
|---|---|
| [1. Business rules and use cases](01-business-rules.md) | Who can do what, the 25 use cases, and the 70+ numbered edge cases (`E-n`), plus the rules that live only in the browser (`C-n`) |
| [2. Data model and storage](02-data-model.md) | The workspace layout on disk, every entity and field, relationships, identifiers, index, git usage, encryption, and an ER diagram |
| [3. API route index](03-api-index.md) | All 137 HTTP routes in one table, with their auth requirement |
| [3a. API: identity and administration](03a-api-identity-and-admin.md) | Login and session, profiles, templates, Home (`/api/me`: My tasks, To close, Now, status requests), projects and note bases, members, statuses, workflow, archive, encryption |
| [3b. API: content](03b-api-content.md) | Items, the save and merge protocol, folders, attachments, PDF reading notes, highlights, submodule folders, SSE events and presence |
| [5. External dependencies](05-external-dependencies.md) | metroon (OIDC, directory, profile sync), archeion/Forgejo (mirror, submodule repos), bibliographic APIs, CDN libraries, deployment, environment variables, and the lack of background jobs |
| [6. Client and navigation](06-client-and-navigation.md) | Views, link formats inside notes, the URL model (none today), the client save protocol, live updates, local storage keys and shortcuts |
| [7. Known issues and decisions](07-issues-and-decisions.md) | Security, data-integrity and consistency problems, each with a suggestion, the plan for people and membership, plus where the design doc is out of date |
| [8. Identity and addressing](08-identity-and-addressing.md) | The identifiers that exist today, why links break, and requirements and options for stable folder and file ids in v2 |

There is no document 4: events and concurrency are specified where they are used, in
[3b §3.5–3.6, §8–9](03b-api-content.md#8-events-sse) and [6 §9–11](06-client-and-navigation.md#9-client-save-protocol).

**Markers** used throughout:
- **[SUSPECT]** / **[BUG?]**: looks unintended. Decide on purpose whether v2 keeps it ([7](07-issues-and-decisions.md) collects them).
- **[DECIDE]**: a design choice the rewrite has to make.
- **[CLIENT-ONLY]**: enforced only in the browser. v2 must decide where the rule lives.
- **[DOC≠CODE]** / **[DOC DRIFT]**: `docs/design/schema.md` or the README says otherwise.

## The system in one page

praxis.md is a task and knowledge manager for a research lab. Everything a user writes is a **markdown file
with a YAML header**, kept in **one git repository** (the workspace). Every change is a commit authored by the
person who made it.

- **Scopes**:
  - **Projects** hold tasks (on Kanban/List boards with configurable statuses, optionally the *research
    workflow*: investigations → tasks → artifacts) and notes.
  - **Note bases** hold notes only.
  - Each user also has a hidden **personal project**.
- **Members** have one of three roles, `admin`, `editor` or `guest`. On top of that:
  - each item has an **owner**, who alone edits its header;
  - **assignees** may edit its body;
  - folders can restrict who writes in them.
- **Notes** live in folders, embed **attachments** (PDFs and images), and link to each other with `[[id]]`.
- **PDFs** open in a reader that finds the paper's **reference** (Crossref, arXiv, Semantic Scholar, OpenAlex)
  and keeps a **reading note** and **highlights** next to the PDF.
- **Editing is collaborative.** Body saves carry the version they started from, and the server does a three-way
  merge or returns a conflict. Presence and change events reach other users over SSE.
- **Home** gathers a user's assigned tasks across projects, their private **Now** focus list, and **status
  requests** (an assignee asks the owner to move a task).
- **Projects can be encrypted.** The project is then sealed into an AES-GCM vault and unlocked on demand with a
  secret shown once.
- **Folders can become git submodules** backed by Forgejo repos that students push to directly.
- **Every project and note base** is copied to a read-only Forgejo mirror (archeion).
- **Sign-in** is OIDC through metroon in production, or a free-typed username in dev mode.

```mermaid
flowchart LR
  B[Browser SPA<br/>static/app.js] -- REST JSON + SSE --> S[praxis server<br/>FastAPI, 1 process]
  S -- read/write .md + YAML, git commit --> W[(workspace git repo<br/>projects/, knowledge-bases/, users/, templates/)]
  S -- rebuild on start --> I[(.praxis-index.db<br/>cache)]
  S -- Now, status requests --> D[(state.db<br/>not rebuildable)]
  S -- decrypt / seal --> V[(vault.enc per encrypted project<br/>open copy in /dev/shm)]
  S -- OIDC, directory --> M[metroon]
  M -- profile sync --> S
  S -- mirror push, collaborators --> F[archeion / Forgejo]
  S -- submodule fetch/push --> F
  S -- reference lookup --> X[Crossref, arXiv,<br/>Semantic Scholar, OpenAlex]
  B -- libraries --> CDN[jsDelivr, Google Fonts]
```

## Running a new version in parallel

The current server assumes it is the only writer. It has one process-wide lock, an index rebuilt only at
startup, `git add -A` on every commit, and vault and presence state held in memory. **Two servers must never
write the same workspace directory.** The safe ways to run v2 beside v1:

1. **On a copy of the data.** Snapshot `/praxis/data/workspace` and `/praxis/data/state` from the server and
   point v2 at the copy, on its own subdomain and its own OIDC client.
   - Encrypted projects need their secret to be unlocked.
   - Mirror and submodule integrations should point at a separate Forgejo org, or stay disabled, so v2 never
     pushes to the real repos.
2. **Read-only first.** v2 serves views over a periodically refreshed copy, so navigation and the new link
   scheme can be tested with real data before v2 accepts writes.
3. **Choose the compatibility level up front**:
   - *Data-compatible.* v2 reads and writes the same file formats ([2](02-data-model.md)), so data can move back
     and forth. This requires keeping the frontmatter keys, the sidecar files and the git history semantics.
   - *Import-only.* v2 has its own storage and migrates from v1 once. This frees the data model (for example
     stable ids, [8](08-identity-and-addressing.md)), but there is no going back without an exporter.
   - *API-compatible.* Only needed if the current client should run against v2. Then [3a](03a-api-identity-and-admin.md)
     and [3b](03b-api-content.md) are binding, including status codes and error shapes the client relies on:
     423 `{locked, slug}`, 409 conflict objects, and `merged`/`version` on saves.
4. **Reuse the tests as an acceptance suite.** `tests/` exercises the HTTP API through FastAPI's test client.
   Ported to plain HTTP, those tests check v2 against the behaviors listed here. The "untested" list in
   [3b §10](03b-api-content.md#10-test-coverage-map) shows where to add tests first.
