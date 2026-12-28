# Roadmap (from 2026-12-27)

Decided: keep the current system and improve it in place. No rewrite. The behavior spec in
[spec/](spec/README.md) is the reference; [spec/07](spec/07-issues-and-decisions.md) lists the known problems
by id (S = security, D = data integrity, C = contract, P = people/membership).

Phases run in order: 0 safety net, 1 security, 2 restructure, 3 project organization, 4 visual,
5 handwriting, 6 data model. Exception decided on 2026-12-27: Phase 2 (restructure) runs before Phase 1, so
the security fixes land in the new modules; the contract tests of Phase 0 protect both. Each phase ends with its tests green and a deploy. Estimates are in working sessions
(one session ≈ one focused afternoon with Claude Code).

## Phase 0: safety net (1 session)

- [x] Push the pending commits: praxis.md (27), metroon (6), agorae (6).
- [x] First commit in agorae-android (local; the repo has no remote yet).
- [x] Contract tests for the routes the next phases touch: [tests/test_contract_phase1.py](../tests/test_contract_phase1.py).
  Plain tests pin what must keep working; `xfail(strict=True)` tests state the intended behavior for each
  known security gap and flip to failures when a fix lands, so the marker goes in the same commit.
- [x] `pytest` as a dev dependency: `uv run pytest`.
- [x] Restructuring plan: [design/restructure.md](design/restructure.md).

**Done when:** nothing is only on the laptop; the new tests pass against the current code.

## Phase 1: security fixes — done 2026-12-27

First the ones that allow file access, takeover or script injection, then the rest. One test per fix.

| Order | Id | Fix |
|---|---|---|
| 1 | S1 | One username grammar (`^[a-z0-9][a-z0-9._-]{0,63}$`), checked at dev login, member add, profile save, OIDC provisioning. |
| 2 | S2 | Templates resolved by name inside the templates dir only; reject `/`, `..`. |
| 3 | S8 | Sanitize every rendered markdown (notes like submodule notes already are); history entries via `textContent`. |
| 4 | S9 | Same `Content-Security-Policy` and `nosniff` headers for attachments as for submodule files. |
| 5 | S4, S5 | Explicit `open: true` flag instead of "empty members = open"; refuse a change that leaves a scope without an admin. Migration: scopes with empty `members` get `open: true`. |
| 6 | S12 | Templates writable by site admins only (new `PRAXIS_SITE_ADMINS` list); listing needs login. |
| 7 | S11 | `Secure` cookie in production; refuse to start in OIDC mode with the default secret. |
| 8 | S6, S10, S13, S14 | Always verify the unlock secret; validate `sha`/`base_version` as hex; status-request accept goes through the header-save gate; authorize before revealing encryption. |
| — | S7 | Decision, not code: state in the UI that encryption protects new content only, or purge history and mirror at encryption time. Recommend stating it for now. |

**Done when:** every S item is fixed or has a written decision; spec/07 marks each one.

Result: S1–S6 and S8–S14 fixed, S7 decided (stated in the UI). Testing S8 found a wider stored XSS — titles,
names, tags and file names put into HTML unescaped across Home, lists, kanban, notes and the editor — fixed in
the same pass. Tests: `tests/test_contract_phase1.py` (no xfail left), `tests/test_security_phase1.py`, and
the S8 path in `tests/e2e/test_smoke.py`. Deployments must set `PRAXIS_SITE_ADMINS` for anyone to edit templates.

## Phase 2: restructure into modules — done 2026-12-27

Split `app/main.py`, `app/config.py`, `static/app.js` and `static/style.css` into modules, with no change in
behavior or URLs. Removes the ~70 routes duplicated between projects and note bases. Detailed plan, target
layout and order of work: [design/restructure.md](design/restructure.md).

**Done when:** no module above ~600 lines; route snapshot unchanged; browser smoke test green.

Result: `main.py` 3,553 → 96 lines, with 44 scope routes written once instead of 88; `app.js` (6,294 lines) →
57 modules under `static/js/` (largest 404); `style.css` → 16 files under `static/css/`. Splitting `config.py`
and moving the storage modules into packages is deferred to Phase 6.

## Phase 3: organizing projects — done 2026-12-28

Problem: with one project per student, the sidebar and Home are one flat alphabetical list.

- **Groups.** Optional `group:` in `project.yml` and `kb.yml` (free text, e.g. "PhD", "MSc", "Courses",
  "Collaborations"). The sidebar (`renderProjectsNav` in `static/js/views/nav.js`) and Home (`renderHome` in `static/js/views/home.js`)
  show one collapsible section per group, ungrouped last. Set in Settings by a scope admin. The group is
  shared by everyone in the scope.
- **Pin and hide, per person.** Pinned scopes go to a "Pinned" section at the top; hidden ones leave the
  sidebar and Home for that person only (still reachable from a "Hidden" list). Stored in the person's
  `users/<u>.yml`, not in the project, so it doesn't affect others. Different from archiving, which
  affects everyone.
- Collapsed groups remembered per person (localStorage, one key scheme, see C14).

**Done when:** a person with 15 projects can see only the 3–4 they follow, grouped, without touching the others'
view.

Result: `group:` is set next to the name in Settings (admins; suggestions from the groups already in use).
Sidebar and Home show Pinned, then one section per group, then "Other"; with no pins and no groups the list
looks as before. Pin and Hide sit in a "Your sidebar" section of Settings, open to every member, guests
included (`PUT /api/me/scope-view/{project|kb}/{slug}`); pinning unhides and hiding unpins. Hidden scopes are
listed under "Hidden" at the bottom of the sidebar. Decision: tasks *assigned to you* in a hidden project still
show in Home's task tabs — hiding is about following, and must not make anyone miss their own work.
Collapsed sections live in one key, `praxis.nav.collapsed`.

## Phase 4: visual improvements (2 sessions)

- **Status labels.** Show "In progress", not `in_progress`. Optional `label` per status in the statuses
  editor; default derived from the name.
- **Consistency.** One icon per scope type in sidebar and Home (today: folder vs flask). Chevrons aligned
  right. Icons for Investigations / Tasks / Artifacts / Notes.
- **Empty states.** An empty board shows one line and one button, not three tall colored bands with "(0)".
- **Tablet layout.** Below ~1024 px the sidebar becomes an overlay opened by the menu button; the board and
  editor use the full width. Touch targets ≥ 44 px. Prerequisite for Phase 5.
- **Dark mode** already exists (the switch in Settings; the system preference on first visit). Check every
  element this phase adds in both themes.

**Done when:** screenshots at 1440 px and 820 px reviewed; no raw status names visible anywhere.

## Phase 5: handwriting with a pen (3–4 sessions)

- **Sketch in a note.** A "Draw" button inserts a sketch. The canvas takes Pointer Events and draws only when
  `pointerType === "pen"`; touch and palm contacts are ignored while the pen is active (palm rejection), and a
  finger still scrolls outside the canvas. `touch-action: none` on the canvas. Pressure sets stroke width.
- Strokes rendered with [perfect-freehand](https://github.com/steveruizok/perfect-freehand) (small, MIT).
- Stored as an SVG attachment beside the note and embedded as `![](sketch-…svg)`: visible in the markdown
  preview, in git and in the archeion mirror. Stroke data kept inside the SVG so it can be reopened and
  continued. Served with the Phase 1 attachment headers.
- Tools: pen, highlighter, eraser (by stroke), undo/redo, 3–4 colors. Nothing more in the first version.
- **Then: ink on PDFs** in the existing reader, stored beside the PDF like the highlights
  (`app/highlights.py`).
- Tested on iPad + Apple Pencil (Safari) and Android + S Pen (Chrome); Wacom on Linux if available.

**Done when:** a page of handwritten notes on the iPad, with the hand resting on the screen, has no stray strokes.

## Phase 6: data model (later, as needed)

From spec/07, not urgent for daily use: ids never reused (D1); people keyed by OIDC `sub` with invitations (P1–P3);
state in the URL (C11); stage only written paths (D12); workspace backup to the Forgejo repo agorae already
provisions (D14).

---

## Not planned now: a portfolio view, in industry terms

A metrics dashboard was rejected. If oversight of many projects is wanted later, the industrial pattern fits
better than a dashboard.

**Who has many projects in industry.** A product owner usually owns one product, sometimes two or three, with
one backlog. Someone responsible for ten or more streams of work at once is a *portfolio* or *program* manager,
or an engineering manager with several direct reports. They don't watch every task. They use three tools:

1. **Portfolio kanban.** Each project is one card, moving through stages of its life, not through tasks.
   For a lab: Proposal → Exploration → Experiments → Writing → Under review → Done (or Paused). A WIP limit
   per stage shows overload (e.g. too many students in Writing at the same time).
2. **Status reports.** Each owner (the student) writes a short periodic update: done, next, blocked, and a
   RAG status (green / amber / red). The manager reads updates, not boards.
3. **Management by exception.** The manager acts on red and amber, on blocked items, and on stage changes.
   Green projects stay out of the way.

**How it would map onto praxis.**

- Phase 3's `group:` becomes the portfolio (one portfolio per group, or one for all).
- A `stage:` field in `project.yml` with the lab's stage list, editable like statuses; a portfolio board
  shows one card per project in its stage column, with the latest RAG color and the date of the last update.
- A new item kind, `update`, in each project: fields `rag`, `done`, `next`, `blocked`, written by the student
  weekly or before a 1:1. It is an ordinary markdown file, so it lives in git, history and mirror like the rest.
- The advisor's Home gets an "Exceptions" list: projects whose last update is red or amber, has something
  blocked, changed stage, or is overdue for an update. Nothing else.
- Nothing is computed from task activity; the student states the status. That is the main difference from
  the rejected dashboard.

This builds on Phase 3 and needs no change to tasks, notes or permissions.
