// editor/header-panel.js — the structured header panel: status, dates, people, tags, parent

import { escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { displayNameFor } from "../core/session.js";
import { currentRoleForScope, itemsBaseUrl } from "../core/scope.js";
import {
  effectiveKind, isResearchScope, itemKind, priorityOptionsHTML, readableTextOn, statusColorFor,
} from "../core/items.js";
import { avatarHTML } from "../ui/avatars.js";
import { metaSummary } from "./editor.js";
import { renderRelatedNotesList, renderResearchFields, renderStatusOptions } from "./research-fields.js";
import { openItem } from "./open-item.js";
import { updateEditorNowButton, updateStatusRequestControls } from "../views/requests.js";
import { loadItems } from "../views/current.js";

// just the identifying strip — status/tags/owner/assigned_to now live in the
// editable header panel below the topbar instead (see renderHeaderPanel)
export function renderMetaSummary(meta) {
  if (!meta) {
    metaSummary.textContent = "Select an item";
    return;
  }
  metaSummary.innerHTML =
    `<span class="meta-title type-title-m">${escapeAttr(meta.title || meta.id)}</span>` +
    `<span class="meta-id">${escapeAttr(meta.type === "task" && isResearchScope() ? itemKind(meta) : meta.type)} · ${escapeAttr(meta.id)}</span>`;
}

// --- header panel: status/due_date/assigned_to/tags/parent, structured —
// shown (and, for the owner, editable) only in read mode; see setReadMode.
// Editing through form fields instead of raw YAML means the server never
// has to compare two frontmatter blobs to guess what changed (see
// permissions.py) — it's a dedicated, owner-gated endpoint. ---

const headerOwner = document.getElementById("header-owner");
export const headerStatus = document.getElementById("header-status");
const headerDueDate = document.getElementById("header-due-date");
const headerPriority = document.getElementById("header-priority");
const headerAssignedLabel = document.getElementById("header-assigned-label");
const headerAssignedChips = document.getElementById("header-assigned-chips");
export const headerAssignedAdd = document.getElementById("header-assigned-add");
const headerTagsChips = document.getElementById("header-tags-chips");
const headerTagsInput = document.getElementById("header-tags-input");
const headerTagsDatalist = document.getElementById("header-tags-datalist");
const headerParentSelect = document.getElementById("header-parent-select");
const headerParentOpenBtn = document.getElementById("header-parent-open");
const headerChildrenList = document.getElementById("header-children-list");
export const headerRelatedNotesList = document.getElementById("header-related-notes-list");
export const addSubtaskBtn = document.getElementById("add-subtask-btn");
export const headerSaveStatus = document.getElementById("header-save-status");
// headerParentOpenBtn is deliberately excluded — navigating to the parent
// isn't an edit, so it stays enabled even for non-owners
export const headerKind = document.getElementById("header-kind");
export const headerHypothesis = document.getElementById("header-hypothesis");
export const headerProof = document.getElementById("header-proof");
export const headerArtifactType = document.getElementById("header-artifact-type");
export const headerEvidenceChips = document.getElementById("header-evidence-chips");
export const headerEvidenceAdd = document.getElementById("header-evidence-add");
export const headerCitingList = document.getElementById("header-citing-list");
const headerFields = [headerStatus, headerDueDate, headerPriority, headerAssignedAdd, headerTagsInput, headerParentSelect,
  headerKind, headerHypothesis, headerProof, headerArtifactType, headerEvidenceAdd];

export let currentItemMeta = null; // working copy — tags/assigned_to are added/removed here before each save
export let headerEditable = false;
let projectTagsCache = [];

function tagsUrl() {
  if (!state.scope) return null;
  return state.scope.type === "project" ? `/api/projects/${state.scope.slug}/tags` : `/api/knowledge-bases/${state.scope.slug}/tags`;
}

// tags are pick-or-create, never free-typed onto the item directly: chips
// with a remove button, plus an input that autocompletes from every tag
// already used in this project/KB (datalist, minus tags already applied)
// but still accepts a brand new one
function renderTagChips() {
  const tags = currentItemMeta.tags || [];
  headerTagsChips.innerHTML = tags
    .map((t) => `<span class="tag-chip">${escapeAttr(t)}${headerEditable ? `<button type="button" data-tag="${escapeAttr(t)}">&times;</button>` : ""}</span>`)
    .join("");
  for (const btn of headerTagsChips.querySelectorAll("button")) {
    btn.addEventListener("click", () => {
      currentItemMeta.tags = (currentItemMeta.tags || []).filter((t) => t !== btn.dataset.tag);
      renderTagChips();
      saveHeader();
    });
  }
  headerTagsDatalist.innerHTML = projectTagsCache
    .filter((t) => !tags.includes(t))
    .map((t) => `<option value="${escapeAttr(t)}"></option>`)
    .join("");
}

function addTagFromInput() {
  const val = headerTagsInput.value.trim();
  headerTagsInput.value = "";
  if (!val) return;
  const tags = currentItemMeta.tags || [];
  if (tags.includes(val)) return;
  currentItemMeta.tags = [...tags, val];
  renderTagChips();
  saveHeader();
}

// assigned_to, same pick-from-a-list shape as tags, but the source is fixed
// (project/kb members, via the shared attachUserPicker — see below) rather
// than pick-or-create, plus chips to remove.
export function renderAssignedChips() {
  const assigned = currentItemMeta.assigned_to || [];
  headerAssignedChips.innerHTML = assigned
    .map((u) => `<span class="tag-chip">${avatarHTML(u)} ${escapeAttr(displayNameFor(u))}${headerEditable ? `<button type="button" data-user="${escapeAttr(u)}">&times;</button>` : ""}</span>`)
    .join("");
  for (const btn of headerAssignedChips.querySelectorAll("button")) {
    btn.addEventListener("click", () => {
      currentItemMeta.assigned_to = (currentItemMeta.assigned_to || []).filter((u) => u !== btn.dataset.user);
      renderAssignedChips();
      saveHeader();
    });
  }
  headerAssignedAdd.value = "";
}

// attachUserPicker(headerAssignedAdd, ...) is wired up further down, right
// after memberCandidates() is defined — attachUserPicker itself is a hoisted
// function declaration so calling it here would be fine, but it closes over
// the module-level `userPickerRegistry` (a `const` declared much later in
// the file), and calling it before that line runs throws a TDZ
// ReferenceError that kills the rest of this script's initial evaluation
// (confirmed live: nothing past this point ever ran, including
// checkSession() at the bottom — no login dialog, no personal info, no nav).

// Points at a TASK either way, but what that link *means* differs by who's
// holding it: a task pointing at a task is a hierarchy (Main task/Subtasks),
// a note pointing at a task is just an association (Related task/Related
// notes) — same `parent` field and picker, different label depending on
// meta's own type, so it doesn't read as "this note is a subtask."
const headerParentLabel = document.getElementById("header-parent-label");

function renderParentControl(meta) {
  headerParentLabel.textContent = meta.type === "task" ? "Main task" : "Related task";
  let candidates = state.itemsCache.filter((i) => i.type === "task" && i.id !== meta.id);
  // research workflow: a task hangs off an investigation (the server
  // refuses anything else), an investigation may sit under another one, and
  // an artifact links investigations through Evidence instead
  const kind = meta.type === "task" ? effectiveKind(meta) : null;
  document.getElementById("header-parent-field").hidden = isResearchScope() && kind === "artifact";
  if (isResearchScope() && kind) {
    headerParentLabel.textContent = kind === "task" ? "Investigation" : "Parent investigation";
    candidates = candidates.filter((i) => itemKind(i) === "investigation");
  }
  headerParentSelect.innerHTML = '<option value="">— none —</option>' +
    candidates.map((i) => `<option value="${escapeAttr(i.id)}"${i.id === meta.parent ? " selected" : ""}>${escapeAttr(i.title || i.id)}</option>`).join("");
  headerParentOpenBtn.hidden = !meta.parent;
}

export function renderLinkList(container, items, emptyHint) {
  container.innerHTML = items.length
    ? items.map((c) => `<button type="button" class="child-link" data-id="${escapeAttr(c.id)}">${c.status ? `[${escapeAttr(c.status)}] ` : ""}${escapeAttr(c.title || c.id)}</button>`).join("")
    : `<span class="header-empty-hint">${emptyHint}</span>`;
  for (const btn of container.querySelectorAll(".child-link")) {
    btn.addEventListener("click", () => openItem(btn.dataset.id));
  }
}

// subtasks: other TASKS whose Main task points back at this one
function renderChildrenList(meta) {
  const children = state.itemsCache.filter((i) => i.type === "task" && i.parent === meta.id);
  const kind = effectiveKind(meta);
  const research = isResearchScope();
  // in a research project only an investigation can have tasks under it
  document.getElementById("header-children-field").hidden = research && kind !== "investigation";
  document.getElementById("header-children-label").textContent = research ? "Tasks" : "Subtasks";
  addSubtaskBtn.textContent = research ? "+ Add task" : "+ Add subtask";
  renderLinkList(headerChildrenList, children, research ? "No tasks yet" : "No subtasks yet");
  addSubtaskBtn.hidden = currentRoleForScope() === "guest";
}

export async function renderHeaderPanel(meta, canEditHeader) {
  currentItemMeta = { ...meta, tags: [...(meta.tags || [])], assigned_to: [...(meta.assigned_to || [])], evidence: [...(meta.evidence || [])] };
  headerEditable = canEditHeader;
  const isTask = meta.type === "task";
  document.getElementById("header-status-field").hidden = !isTask;
  document.getElementById("header-due-date-field").hidden = !isTask;
  document.getElementById("header-priority-field").hidden = !isTask;
  // only a task can ever be someone's Main task, so only a task can have
  // subtasks — this section is always empty (and un-addable) on a note
  document.getElementById("header-children-field").hidden = !isTask;
  // same reasoning in reverse: only a task ever has related notes pointing
  // at it (a note is never itself pointed at)
  document.getElementById("header-related-notes-field").hidden = !isTask;

  // "Assigned to" (a task) / "Users" (a note) — same field either way, see
  // check_body_save: a task with an empty list means "owner only"; a note
  // with an empty list means "anyone with access", same permissive-when-
  // unset default this whole app already uses for project/kb membership
  headerAssignedLabel.textContent = isTask ? "Assigned to" : "Users";
  renderAssignedChips();

  headerOwner.innerHTML = meta.owner ? avatarHTML(meta.owner, "avatar-owner") + ` ${escapeAttr(displayNameFor(meta.owner))}` : "";

  if (isTask) {
    renderStatusOptions(state.scope.type === "project" ? effectiveKind(meta) : null, meta.status);
    headerDueDate.value = meta.due_date || "";
    headerPriority.innerHTML = priorityOptionsHTML(meta.priority);
    renderChildrenList(meta);
    renderRelatedNotesList(meta);
  }
  renderParentControl(meta);
  renderResearchFields(meta);
  headerSaveStatus.textContent = "";

  const tagsRes = await fetch(tagsUrl());
  projectTagsCache = tagsRes.ok ? await tagsRes.json() : [];
  renderTagChips();

  for (const el of headerFields) el.disabled = !canEditHeader;
  updateEditorNowButton();
  updateStatusRequestControls(meta, canEditHeader);
}

let headerSaveInFlight = false;
let headerSavePending = false;

export async function saveHeader() {
  if (!state.currentId || !currentItemMeta) return;
  if (headerSaveInFlight) {
    // a field changed again while the previous header save was still in
    // transit — don't fire a second overlapping PUT (the slower response
    // could land last and silently undo the newer change); flush once more
    // right after the in-flight one finishes instead
    headerSavePending = true;
    return;
  }
  headerSaveInFlight = true;
  const payload = {
    tags: currentItemMeta.tags || [],
    parent: headerParentSelect.value || null,
    assigned_to: currentItemMeta.assigned_to || [], // "Assigned to" or "Users" — see renderHeaderPanel
  };
  if (currentItemMeta.type === "task") {
    payload.status = headerStatus.value;
    payload.due_date = headerDueDate.value || null;
    payload.priority = headerPriority.value || null;
  }
  if (currentItemMeta.type === "task" && isResearchScope()) {
    const kind = headerKind.value;
    payload.kind = kind;
    if (kind === "investigation") {
      payload.hypothesis = headerHypothesis.value;
      payload.proof_criterion = headerProof.value;
    }
    if (kind === "artifact") {
      payload.artifact_type = headerArtifactType.value;
      payload.evidence = currentItemMeta.evidence || [];
      payload.parent = null;
    }
  }
  headerSaveStatus.style.color = "var(--on-surface-variant)";
  headerSaveStatus.textContent = "Saving…";
  try {
    const res = await fetch(`${itemsBaseUrl()}/${state.currentId}/header`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (res.ok) {
      headerSaveStatus.style.color = "var(--success)";
      headerSaveStatus.textContent = "Saved.";
      await loadItems();
      const meta = state.itemsCache.find((m) => m.id === state.currentId);
      if (meta) {
        renderMetaSummary(meta);
        renderParentControl(meta); // the parent picker excludes items by id — itemsCache may have just changed
        renderChildrenList(meta);
        renderResearchFields(meta); // a kind change shows different fields
      }
    } else {
      const err = await res.json();
      headerSaveStatus.style.color = "var(--danger)";
      headerSaveStatus.textContent = err.detail || "Could not save header.";
      // e.g. a refused kind change — put the fields back to what's stored
      const stored = state.itemsCache.find((m) => m.id === state.currentId);
      if (stored && isResearchScope() && stored.type === "task") {
        currentItemMeta.kind = stored.kind;
        renderResearchFields(stored);
        renderStatusOptions(itemKind(stored), stored.status);
        renderParentControl(stored);
      }
    }
  } finally {
    headerSaveInFlight = false;
    if (headerSavePending) {
      headerSavePending = false;
      saveHeader();
    }
  }
}

// F05: the compact Owner/Status/Due date summary bar (style.css) fills the
// Status pill with the same colour Kanban/List already use for it, kept in
// sync as the person changes the dropdown. A background fill (like the
// Kanban column header) rather than a thin dot/border: the default pastel
// status colors are pale enough that a hairline accent in that colour is
// barely visible against a white pill — a filled pill with readable text
// on top is the same trick the Kanban header already relies on.
export function updateHeaderStatusColor() {
  const field = document.getElementById("header-status-field");
  const color = statusColorFor(headerStatus.value);
  if (color) {
    field.style.setProperty("--status-color", color);
    field.style.setProperty("--status-text-color", readableTextOn(color));
    field.classList.add("has-status-color");
  } else {
    field.classList.remove("has-status-color");
  }
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  headerTagsInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      addTagFromInput();
    }
  });
  headerTagsInput.addEventListener("change", addTagFromInput); // picking a <datalist> suggestion fires change, not keydown

  headerParentOpenBtn.addEventListener("click", () => {
    if (headerParentSelect.value) openItem(headerParentSelect.value);
  });

  for (const el of headerFields) {
    // tags/assigned_to/evidence commit through their own add/remove handlers
    if (el !== headerTagsInput && el !== headerAssignedAdd && el !== headerEvidenceAdd) el.addEventListener("change", saveHeader);
  }
  headerStatus.addEventListener("change", updateHeaderStatusColor);
}
