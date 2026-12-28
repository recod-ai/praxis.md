// editor/research-fields.js — research workflow fields of the header panel

import { escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { investigations, isResearchScope, itemKind, itemTitle, statusesFor } from "../core/items.js";
import {
  addSubtaskBtn, currentItemMeta, headerArtifactType, headerCitingList, headerEditable, headerEvidenceAdd,
  headerEvidenceChips, headerHypothesis, headerKind, headerProof, headerRelatedNotesList, headerStatus,
  renderLinkList, saveHeader, updateHeaderStatusColor,
} from "./header-panel.js";
import { openItem } from "./open-item.js";
import { openCreateDialog } from "../views/create.js";

// --- research workflow fields (see renderHeaderPanel) ---

function renderEvidenceChips() {
  const evidence = currentItemMeta.evidence || [];
  headerEvidenceChips.innerHTML = evidence
    .map((id) => `<span class="tag-chip"><button type="button" class="child-link" data-open="${escapeAttr(id)}">${escapeAttr(itemTitle(id))}</button>` +
      `${headerEditable ? `<button type="button" data-remove="${escapeAttr(id)}">&times;</button>` : ""}</span>`)
    .join("") || '<span class="header-empty-hint">No investigations yet</span>';
  for (const btn of headerEvidenceChips.querySelectorAll("[data-open]")) btn.addEventListener("click", () => openItem(btn.dataset.open));
  for (const btn of headerEvidenceChips.querySelectorAll("[data-remove]")) {
    btn.addEventListener("click", () => {
      currentItemMeta.evidence = (currentItemMeta.evidence || []).filter((id) => id !== btn.dataset.remove);
      renderEvidenceChips();
      saveHeader();
    });
  }
  const remaining = investigations().filter((i) => !evidence.includes(i.id));
  headerEvidenceAdd.innerHTML = '<option value="">+ add investigation</option>' +
    remaining.map((i) => `<option value="${escapeAttr(i.id)}">${escapeAttr(i.title || i.id)}</option>`).join("");
  headerEvidenceAdd.hidden = !headerEditable || !remaining.length;
}

export function renderStatusOptions(kind, selected) {
  headerStatus.innerHTML = statusesFor(kind)
    .map((s) => `<option value="${escapeAttr(s)}"${s === selected ? " selected" : ""}>${escapeAttr(s)}</option>`)
    .join("");
  updateHeaderStatusColor();
}

export function renderResearchFields(meta) {
  const research = isResearchScope() && meta.type === "task";
  const kind = research ? itemKind(meta) : null;
  document.getElementById("header-kind-field").hidden = !research;
  document.getElementById("header-hypothesis-field").hidden = kind !== "investigation";
  document.getElementById("header-proof-field").hidden = kind !== "investigation";
  document.getElementById("header-artifact-type-field").hidden = kind !== "artifact";
  document.getElementById("header-evidence-field").hidden = kind !== "artifact";
  document.getElementById("header-citing-field").hidden = kind !== "investigation";
  if (!research) return;
  headerKind.value = kind;
  headerHypothesis.value = meta.hypothesis || "";
  headerProof.value = meta.proof_criterion || "";
  headerArtifactType.value = meta.artifact_type || "";
  if (kind === "artifact") renderEvidenceChips();
  if (kind === "investigation") {
    const citing = state.itemsCache.filter((i) => i.type === "task" && itemKind(i) === "artifact" && (i.evidence || []).includes(meta.id));
    renderLinkList(headerCitingList, citing, "No artifact cites this yet");
  }
}

// the reverse of a note's own Related task field: every note that points at
// this task — only a task ever has these (a note can't be another note's
// Related task target), so this section only ever renders for a task
export function renderRelatedNotesList(meta) {
  const related = state.itemsCache.filter((i) => i.type === "knowledge" && i.parent === meta.id);
  renderLinkList(headerRelatedNotesList, related, "No related notes yet");
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  headerEvidenceAdd.addEventListener("change", () => {
    if (!headerEvidenceAdd.value) return;
    currentItemMeta.evidence = [...(currentItemMeta.evidence || []), headerEvidenceAdd.value];
    renderEvidenceChips();
    saveHeader();
  });

  // switching kind moves the item to the new kind's board, so it starts in
  // that board's first status
  headerKind.addEventListener("change", () => {
    currentItemMeta.kind = headerKind.value;
    renderStatusOptions(headerKind.value, statusesFor(headerKind.value)[0]);
  });

  addSubtaskBtn.addEventListener("click", () => {
    // force type: "task" — this button only shows for a task, but scope's
    // own contentFilter (tasks vs knowledge) may be stale/unrelated to what's
    // actually open right now (e.g. reached via Home or a [[reference]])
    if (currentItemMeta) openCreateDialog({ parent: currentItemMeta.id, type: "task", kind: "task" });
  });
}
