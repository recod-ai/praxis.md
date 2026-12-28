// views/create.js — the create-item dialog and the New menu

import { closeOnBackdropClick, escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { isNotesContext, itemsBaseUrl } from "../core/scope.js";
import { BOARD_KINDS, boardKind, investigations, priorityOptionsHTML } from "../core/items.js";
import { openItem } from "../editor/open-item.js";
import { newMenuWrap } from "./nav.js";
import { loadItems, renderCurrentView } from "./current.js";
import { refreshTemplateOptions } from "./templates.js";
import { openSubmoduleFile, submoduleFolderFor } from "../folders/submodule.js";
import { submoduleEntriesUrl } from "../folders/submodule-browser.js";

const newBtn = document.getElementById("new-btn");
const newMenu = document.getElementById("new-menu");
const newNoteMenuItem = document.getElementById("new-note-menu-item");

// --- creating a new item ---

const dialog = document.getElementById("new-dialog");
const newTitle = document.getElementById("new-title");
export const newTemplate = document.getElementById("new-template");
const newPriority = document.getElementById("new-priority");
const newPriorityLabel = document.getElementById("new-priority-label");

export let pendingCreateType = "task";
let pendingCreateStatus = null;
let pendingCreateParent = null;
let pendingCreateFolder = null;
export let pendingCreateKind = null; // research workflow only — see openCreateDialog
const newParent = document.getElementById("new-parent");
const newHypothesis = document.getElementById("new-hypothesis");
const newProof = document.getElementById("new-proof");
export const newArtifactType = document.getElementById("new-artifact-type");

export async function openCreateDialog(opts) {
  if (!state.scope) return;
  opts = opts || {};
  document.getElementById("new-form-status").textContent = "";
  pendingCreateType = opts.type || (state.scope.type === "kb" ? "knowledge" : (state.contentFilter in BOARD_KINDS ? "task" : "knowledge"));
  pendingCreateStatus = opts.status || null;
  pendingCreateParent = opts.parent || null;
  pendingCreateFolder = opts.folder !== undefined ? opts.folder : (pendingCreateType === "knowledge" ? state.currentNoteFolder : null);

  newTitle.value = "";
  // a note in a git repo folder is a bare .md file: no template, no header
  newTemplate.closest("label").hidden = !!(pendingCreateType === "knowledge" && submoduleFolderFor(pendingCreateFolder || ""));
  newPriority.innerHTML = priorityOptionsHTML("");
  newPriorityLabel.hidden = pendingCreateType !== "task";

  pendingCreateKind = pendingCreateType === "task" && state.scope.type === "project" && state.scopeConfig && state.scopeConfig.research
    ? opts.kind || boardKind()
    : null;
  // a task always belongs to an investigation — picked here, not afterwards
  const needsParent = pendingCreateKind === "task";
  document.getElementById("new-parent-label").hidden = !needsParent;
  newParent.required = needsParent;
  if (needsParent) {
    newParent.innerHTML = '<option value="">— pick an investigation —</option>' +
      investigations().map((i) => `<option value="${escapeAttr(i.id)}">${escapeAttr(i.title || i.id)}</option>`).join("");
    newParent.value = pendingCreateParent || "";
  }
  document.getElementById("new-hypothesis-label").hidden = pendingCreateKind !== "investigation";
  document.getElementById("new-proof-label").hidden = pendingCreateKind !== "investigation";
  document.getElementById("new-artifact-type-label").hidden = pendingCreateKind !== "artifact";
  newHypothesis.value = "";
  newProof.value = "";
  newArtifactType.value = "paper";
  await refreshTemplateOptions(pendingCreateKind ? { investigation: "investigation.md", artifact: `${newArtifactType.value}.md`, task: "engineering.md" }[pendingCreateKind] : null);

  dialog.showModal();
  newTitle.focus();
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  // Notes has three things "+" can create (note/folder/upload), so it opens
  // a small menu; Tasks only ever has the one (a task), so it skips the menu
  // and creates directly, same as before this button grew a dropdown.
  newBtn.addEventListener("click", () => {
    if (isNotesContext()) {
      newMenu.hidden = !newMenu.hidden;
    } else {
      openCreateDialog();
    }
  });
  newNoteMenuItem.addEventListener("click", () => {
    newMenu.hidden = true;
    openCreateDialog();
  });
  newMenu.addEventListener("click", (e) => {
    if (e.target.closest(".dropdown-menu-item")) newMenu.hidden = true;
  });
  document.addEventListener("click", (e) => {
    if (!newMenu.hidden && !newMenuWrap.contains(e.target)) newMenu.hidden = true;
  });

  document.getElementById("new-cancel").addEventListener("click", () => dialog.close());
  closeOnBackdropClick(dialog);

  document.getElementById("new-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {
      type: pendingCreateType,
      title: newTitle.value.trim(),
      template: newTemplate.value || null,
    };
    if (pendingCreateType === "task" && newPriority.value) body.priority = newPriority.value;
    if (pendingCreateStatus) body.status = pendingCreateStatus;
    if (pendingCreateParent) body.parent = pendingCreateParent;
    if (pendingCreateFolder) body.folder = pendingCreateFolder;
    if (pendingCreateKind) {
      body.kind = pendingCreateKind;
      if (pendingCreateKind === "task") body.parent = newParent.value || null;
      if (pendingCreateKind === "investigation") {
        body.hypothesis = newHypothesis.value;
        body.proof_criterion = newProof.value;
      }
      if (pendingCreateKind === "artifact") {
        body.artifact_type = newArtifactType.value;
        delete body.parent;
      }
    }
    if (pendingCreateType === "knowledge" && submoduleFolderFor(pendingCreateFolder || "")) {
      // a note in a git repo folder: a plain .md file (no header), committed there
      const slug = body.title.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "note";
      const r = await fetch(submoduleEntriesUrl(), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ path: `${pendingCreateFolder}/${slug}.md`, kind: "note", content: `# ${body.title}\n\n` }),
      });
      if (r.ok) {
        dialog.close();
        renderCurrentView();
        openSubmoduleFile(`${(await r.json()).path}`);
      } else {
        const err = await r.json().catch(() => ({}));
        document.getElementById("new-form-status").textContent = (typeof err.detail === "string" && err.detail) || "Could not create the note.";
      }
      return;
    }
    const res = await fetch(itemsBaseUrl(), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if (res.ok) {
      const created = await res.json();
      dialog.close();
      await loadItems();
      openItem(created.id);
    } else {
      const err = await res.json();
      // inline, not a toast: this dialog can now open nested inside the
      // editor dialog (creating a subtask) — a toast would render behind
      // both dialogs' backdrops (see closeOnBackdropClick's comment on
      // <dialog> stacking), same reason transfer-ownership's error stayed
      // as an inline/native prompt instead
      document.getElementById("new-form-status").textContent = err.detail || "Error while creating the item.";
    }
  });
}
