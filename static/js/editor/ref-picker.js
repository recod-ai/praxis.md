// editor/ref-picker.js — pickers that insert a [[note]] reference or an attachment

import { closeOnBackdropClick, escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { attachFileBtn, attachNoteBtn, cm } from "./editor.js";
import { attachmentIconFor, attachmentsBaseUrl, attachmentUrl } from "../views/notes.js";
import { renderRepoPickerList } from "../folders/repo-file.js";

// --- attach-a-note picker: search itemsCache by title/id, inserting
// [[id]] at the cursor instead of asking you to type/remember one. Notes
// only — attaching/citing another *task* goes through Main task/Subtasks
// instead (see renderParentControl), not through an inline reference. ---

export const refPickerDialog = document.getElementById("ref-picker-dialog");
const refPickerSearch = document.getElementById("ref-picker-search");
export const refPickerList = document.getElementById("ref-picker-list");

function renderRefPickerList(filterText) {
  if (state.repoFile) return renderRepoPickerList("note", filterText);
  const q = (filterText || "").trim().toLowerCase();
  const matches = state.itemsCache.filter((i) => {
    if (i.type !== "knowledge" || i.id === state.currentId) return false;
    if (!q) return true;
    return (i.title || "").toLowerCase().includes(q) || i.id.toLowerCase().includes(q);
  });
  refPickerList.innerHTML = "";
  for (const item of matches.slice(0, 50)) {
    const row = document.createElement("div");
    row.className = "ref-picker-row";
    row.innerHTML = `<span>${escapeAttr(item.title || item.id)}</span><span class="ref-picker-id">${escapeAttr(item.id)}</span>`;
    row.addEventListener("click", () => {
      cm.replaceSelection(`[[${item.id}]]`);
      refPickerDialog.close();
      cm.focus();
    });
    refPickerList.appendChild(row);
  }
  if (!matches.length) refPickerList.innerHTML = '<span class="header-empty-hint">No matching notes.</span>';
}

// --- insert-attachment picker: same dialog/list as the note picker above,
// switched to a different mode — lists the current item's own folder's
// attachments instead of notes, and inserts markdown (an embedded image,
// or a plain link for a PDF) instead of a [[id]] reference. Real markdown,
// no new syntax: marked.parse (renderMarkdownWithMath) already turns
// ![]()/[]() into a real <img>/<a>, and the preview click handler above
// intercepts a click on either to open the same in-app viewer instead of
// navigating away. ---

let refPickerMode = "note"; // "note" | "attachment" — which list refPickerSearch's input drives right now

async function renderAttachmentPickerList(filterText) {
  if (state.repoFile) return renderRepoPickerList("attachment", filterText);
  const item = state.itemsCache.find((i) => i.id === state.currentId);
  const folder = item ? item.folder || "" : "";
  const res = await fetch(`${attachmentsBaseUrl()}?folder=${encodeURIComponent(folder)}`);
  const attachments = res.ok ? await res.json() : [];
  const q = (filterText || "").trim().toLowerCase();
  const matches = attachments.filter((a) => !q || a.filename.toLowerCase().includes(q));
  refPickerList.innerHTML = "";
  for (const att of matches) {
    const row = document.createElement("div");
    row.className = "ref-picker-row";
    row.innerHTML = `<span>${escapeAttr(att.filename)}</span>`;
    row.addEventListener("click", () => {
      const url = attachmentUrl(att);
      const isImage = attachmentIconFor(att.filename) !== "picture_as_pdf";
      cm.replaceSelection(isImage ? `![${att.filename}](${url})` : `[${att.filename}](${url})`);
      refPickerDialog.close();
      cm.focus();
    });
    refPickerList.appendChild(row);
  }
  if (!matches.length) refPickerList.innerHTML = '<span class="header-empty-hint">No attachments in this note’s folder.</span>';
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  attachNoteBtn.addEventListener("click", () => {
    refPickerMode = "note";
    refPickerSearch.value = "";
    renderRefPickerList("");
    refPickerDialog.showModal();
    refPickerSearch.focus();
  });
  refPickerSearch.addEventListener("input", () => {
    if (refPickerMode === "attachment") renderAttachmentPickerList(refPickerSearch.value);
    else renderRefPickerList(refPickerSearch.value);
  });
  closeOnBackdropClick(refPickerDialog);

  attachFileBtn.addEventListener("click", () => {
    refPickerMode = "attachment";
    refPickerSearch.value = "";
    renderAttachmentPickerList("");
    refPickerDialog.showModal();
    refPickerSearch.focus();
  });
}
