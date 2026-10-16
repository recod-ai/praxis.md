# Tutorial: running the research protocol in praxis.md

This guide shows how to follow the lab's two protocols — the **Investigation
protocol** (hypothesis-driven R&D) and the **Artifact protocol**
(consolidating findings) — inside praxis.md. It doesn't repeat *why* the
protocol works the way it does; read those two documents first. This is the
*where to click* part.

## The short version

| Protocol concept | In praxis.md |
|---|---|
| Investigation card | An item on the **Investigations** board |
| Task card | An item on the **Tasks** board — must belong to an investigation |
| Outcome report | The last section of the investigation's body |
| Technical evidence | A **note** with your plots/logs, cited from the investigation |
| Artifact | An item on the **Artifacts** board, with investigations as **Evidence** |

The one rule the app enforces: **no orphan tasks.** You can't create a task
without picking the investigation it serves.

## 1. Find your project

In the sidebar, click your project's name to expand it. A research project
shows four entries:

- **Investigations** — the research questions
- **Tasks** — the engineering work behind them
- **Artifacts** — papers, patents and software releases
- **Notes** — free-form notes, experiment logs, plots, PDFs

Each board has a **List** and a **Kanban** view (top right), and its own
columns:

```
Investigations: proposal → in_progress → outcome → done
Tasks:          backlog → in_progress → done
Artifacts:      drafting → polishing → internal_review → submitted
```

> Projects that existed before the protocol was adopted were converted
> automatically: every old task became an investigation and kept its old
> status, so their Investigations board may show the old columns
> (backlog, ready, review…) instead. A project admin can change them in
> **Settings → Statuses → Board: Investigations**.

## 2. Open an investigation

1. Go to **Investigations** and click **+** (or **+ Add investigation** under
   a column).
2. Fill in:
   - **Title** — the question, in one sentence.
   - **Hypothesis** — what you're trying to find out or prove.
   - **Proof criterion** — the metric, benchmark or log that will answer it.
3. Keep the **investigation.md** template selected and click **Create**.

The investigation opens. On the left, the header panel holds the hypothesis
and proof criterion (editable later, by the owner, in Read mode). On the
right, the body comes from the template:

- **Context** and **Methodology** — optional; fill them in only for
  paper-level questions.
- **Outcome report** — leave it empty for now; you fill it in when closing
  (step 5).

Move it to **in_progress** when work starts — drag the card on the Kanban, or
change **Status** in the header panel.

## 3. Break it into tasks

From the open investigation, click **+ Add task** in the header panel's
**Tasks** section — the investigation comes preselected. (You can also create
tasks from the **Tasks** board; then pick the investigation in the
**Investigation** field, which is required.)

Tasks are pure engineering — no hypothesis. Write *what* to build or run
("Implement the Bernoulli mask in jaxmoo", "Tune hyperparameters on the
cluster"). The **engineering.md** template gives you a *What* section and an
*Acceptance criteria* checklist: functional checks only ("it runs end to end
without running out of memory").

On the Tasks board, each card shows which investigation it belongs to. A card
with a red **no investigation** badge is an old task with no parent — open it
and set its **Investigation** in the header panel.

## 4. Do the work

Nothing new here — the usual praxis.md tools apply to all three boards:

- **Assigned to** — who works on it. Only the **owner** edits the header
  (status, fields, links); assigned people edit the body.
- **Ask owner to change…** — if you're assigned but not the owner, request a
  status change instead of making it.
- **⚡ (Now)** — pin what you're working on today to your Home.
- **Version history** — every save is kept; any version can be restored.

**Recording evidence as you go:** plots, tables and logs go in **Notes**,
which take uploads (images, PDFs) and embed them. A good pattern:

1. In **Notes**, create a note from the **experiment.md** template (one per
   run or per batch of runs) and upload your plots into its folder.
2. In the note's header panel, set **Related task** to the investigation —
   the note then appears under **Related notes** on the investigation.

## 5. Close the investigation

When every task of an investigation you own is done, it shows up on **Home →
To close**. (That tab only appears when there's something in it.)

1. Open the investigation and click the pencil to edit.
2. Fill in the **Outcome report** sections:
   - **Direct answer** — the objective conclusion.
   - **Surprises** — anything unexpected or counter-intuitive along the way.
     Don't skip this one; it's the lab's memory.
   - **Technical evidence** — cite your evidence notes: click **Attach note**
     (📎) and pick the note. It's inserted as `[[knowledge-…]]` and renders as
     a link.
   - **IP / publication potential** — is the method new and non-obvious
     compared to the literature? Answer *yes* or *no*, with a sentence on why.
3. Move it to **done**. While the results are in but the report isn't
   written yet, keep it in **outcome**.

## 6. Turn findings into an artifact

When one or more closed investigations say **yes** under IP / publication
potential, someone opens an artifact. Nothing is created automatically —
check the existing **Artifacts** first: a new finding may belong in one
that's already open.

1. Go to **Artifacts** and click **+**.
2. Pick the **Artifact type**: *Paper*, *Patent / IP* or *Software release*.
   The matching template is selected for you (**paper.md**, **patent.md** or
   **release.md**).
3. Title it with the working title of the submission, patent or release.
4. In the header panel, add the investigations behind it under **Evidence**.
   Each one links back: the investigation lists it under **Cited by
   artifacts**.
5. Fill in **Central problem** (one paragraph) and **Core claims** (2–3
   points) first — they're the backbone; the rest of the template follows
   from them.

Then move it along its board, as in the Artifact protocol:

- **drafting** — base text, diagrams, math.
- **polishing** — related work, figures standardized from the investigations'
  evidence, the venue's template.
- **internal_review** — the group reads it critically and attacks the claims.
  Assign the reviewers so it shows up for them.
- **submitted** — sent, or the release tag pushed.

An artifact is for writing and packaging, not for experimenting. If review
finds a gap that needs a new experiment, open a new investigation for it and
add it to **Evidence** once it's closed.

## Common situations

**"I need a task that doesn't fit any investigation."** Then, per the
protocol, it isn't needed yet — or there's a question nobody has written
down. Write the investigation first.

**"An old investigation is really just a task."** Open it and, in the header
panel, set its **Parent investigation** first, then change **Kind** to
*Task*. (The other order is refused: a task can't exist without its
investigation, even for a second.)

**"I want to change an investigation into something else, but it has tasks."**
Move its tasks to another investigation first — the app won't leave them
orphaned.

**"I can't edit the hypothesis."** Only the item's owner edits the header
panel. Ask them, or ask them to transfer ownership (the ⇄ next to the owner's
name).

**"The project doesn't show Investigations/Tasks/Artifacts."** Someone
turned the workflow off; the project admin turns it back on in **Settings →
Research workflow**. New projects start with it on.
