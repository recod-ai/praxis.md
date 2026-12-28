// reader/reader.js — the PDF reader dialog: opening, closing, layout

import { copyText, escapeAttr } from "../core/dom.js";
import { currentRoleForScope, itemsBaseUrl } from "../core/scope.js";
import { createMarkdownEditor } from "../editor/markdown-editor.js";
import { loadItems } from "../views/current.js";
import { attachmentsBaseUrl } from "../views/notes.js";
import { readerState } from "./state.js";
import { flushReference } from "./reference.js";
import { flushReaderNote, showReaderTab } from "./notes.js";
import { pdfReaderName, pdfReaderNameInput, showReaderName } from "./rename.js";
import { showPdf } from "./pdf.js";
import { loadMarks } from "./highlights.js";
import { flushMarkComment } from "./popover.js";

// --- PDF reader: the PDF on the left; on the right its reference in Google
// Scholar's style and the reading notes (fichamento). Both live in the
// PDF's reading note, an ordinary note in the same folder whose header
// carries `pdf:` and `bibtex:` — see main.py's _reading_view. ---

export const pdfReaderDialog = document.getElementById("pdf-reader-dialog");
export const pdfRefSummary = document.getElementById("pdf-ref-summary");
export const pdfRefState = document.getElementById("pdf-ref-state");
export const pdfRefEdit = document.getElementById("pdf-ref-edit");
export const pdfRefForm = document.getElementById("pdf-ref-form");
export const pdfRefFields = [...pdfRefForm.querySelectorAll("[data-f]")];
export const pdfRefBibtexInput = document.getElementById("pdf-ref-bibtex-input");
export const pdfRefUndo = document.getElementById("pdf-ref-undo");
export const pdfRefCopyRow = document.getElementById("pdf-ref-copy-row");
export const pdfRefFindToggle = document.getElementById("pdf-ref-find-toggle");
const pdfRefSource = document.getElementById("pdf-ref-source");
const pdfRefSearch = document.getElementById("pdf-ref-search");
const pdfRefQuery = document.getElementById("pdf-ref-query");
const pdfRefFind = document.getElementById("pdf-ref-find");
export const pdfRefStatus = document.getElementById("pdf-ref-status");
export const pdfNotesTabs = document.getElementById("pdf-notes-tabs");
export const pdfNotesOpen = document.getElementById("pdf-notes-open");
export const pdfNotesHint = document.getElementById("pdf-notes-hint");
const pdfNotesEmpty = document.getElementById("pdf-notes-empty");
const pdfNotesStart = document.getElementById("pdf-notes-start");
export const pdfNotesLive = document.getElementById("pdf-notes-live");
export const pdfNotesEditorWrap = document.getElementById("pdf-notes-editor-wrap");
export const pdfNotesStatus = document.getElementById("pdf-notes-status");
export const pdfNotesEditor = createMarkdownEditor(document.getElementById("pdf-notes-editor"), {
  placeholder: "Summary, key contributions, method, quotes…",
});

export let readerAtt = null; // the attachment open in the reader

export function readingUrl(att, suffix = "") {
  return `${attachmentsBaseUrl()}/${encodeURIComponent(att.filename)}/reading${suffix}?folder=${encodeURIComponent(att.folder || "")}`;
}

export function setReaderStatus(el, text, isError) {
  el.textContent = text || "";
  el.classList.toggle("error", !!isError);
}

export function canEditReader() {
  return currentRoleForScope() !== "guest";
}

// Scholar's result line: "A Vaswani, N Shazeer, N Parmar… - Advances in neural …, 2017"
function scholarByline(record) {
  const authors = (record.authors || []).map((a) => {
    const initials = (a.given || "").split(/[\s.-]+/).filter(Boolean).map((p) => p[0]).join("");
    return `${initials} ${a.family}`.trim();
  });
  const shown = authors.slice(0, 3).join(", ") + (authors.length > 3 ? "…" : "");
  const venue = record.type === "preprint" ? (record.arxiv ? `arXiv preprint arXiv:${record.arxiv}` : record.venue || "Preprint") : record.venue;
  return [shown, [venue, record.year].filter(Boolean).join(", ")].filter(Boolean).join(" - ");
}

// the summary — the title and Scholar's one line of details, nothing more,
// so the notes keep the room; the BibTeX and the APA line are copied, not
// shown. The form, when open, stays as typed while its saves come back.
export function renderReferenceView() {
  const data = readerState.readerData;
  const canEdit = canEditReader();
  if (data.record) {
    pdfRefSummary.innerHTML =
      `<p class="pdf-ref-title">${escapeAttr(data.record.title)}</p>` +
      `<p class="pdf-ref-byline">${escapeAttr(scholarByline(data.record))}</p>`;
    pdfRefSource.textContent = data.bib_source && data.bib_source !== "manual" ? `via ${data.bib_source}` : "edited by hand";
  } else {
    const h = data.hints || {};
    const found = [h.doi && `DOI ${h.doi}`, h.arxiv && `arXiv ${h.arxiv}`].filter(Boolean).join(" · ");
    pdfRefSummary.innerHTML = `<p class="pdf-ref-empty">No reference yet.` +
      (found ? ` This PDF mentions ${escapeAttr(found)}.` : "") +
      (canEdit ? " Find it below, or type it in with the pencil." : "") + `</p>`;
  }
  pdfRefCopyRow.hidden = !data.record || !pdfRefForm.hidden;
  pdfRefFindToggle.hidden = !canEdit || !data.record || !pdfRefForm.hidden;
  pdfRefSummary.classList.toggle("editable", canEdit);
  pdfRefSummary.title = canEdit ? "Click to edit the reference" : "";
}

export function showRefSearch(show) {
  pdfRefSearch.hidden = !show;
  pdfRefFindToggle.setAttribute("aria-expanded", String(show));
  pdfRefFindToggle.classList.toggle("active", show);
}

export function renderReaderReference() {
  const canEdit = canEditReader();
  pdfRefForm.hidden = true;
  pdfRefSummary.hidden = false;
  pdfRefEdit.hidden = !canEdit;
  setReaderStatus(pdfRefState, "");
  renderReferenceView();
  showRefSearch(canEdit && !readerState.readerData.record); // with a reference, the search waits behind its button
  const h = readerState.readerData.hints || {};
  pdfRefQuery.value = h.doi || (h.arxiv ? `arXiv:${h.arxiv}` : h.title || "");
}

// a reference change rewrites the note's header, so its version moves; the
// notes' next save starts from it unless body edits are already on their way
// (those are merged by the server instead)
export function adoptNoteVersion(view) {
  if (readerState.readerNote && view.note_version && !readerState.readerSaveTimer && !readerState.readerSaving) readerState.readerNote.version = view.note_version;
}

export async function loadReaderNote() {
  readerState.readerNote = null;
  readerState.readerBlock = null;
  pdfNotesEmpty.hidden = !!readerState.readerData.note_id;
  pdfNotesStart.hidden = !canEditReader();
  pdfNotesTabs.hidden = pdfNotesOpen.hidden = !readerState.readerData.note_id;
  pdfNotesLive.hidden = pdfNotesEditorWrap.hidden = pdfNotesHint.hidden = true;
  setReaderStatus(pdfNotesStatus, "");
  if (!readerState.readerData.note_id) return;
  const res = await fetch(`${itemsBaseUrl()}/${readerState.readerData.note_id}`);
  if (!res.ok) {
    setReaderStatus(pdfNotesStatus, "Could not load the reading notes.", true);
    return;
  }
  const note = await res.json();
  readerState.readerNote = { id: note.id, version: note.version };
  readerState.readerLoading = true;
  pdfNotesEditor.setValue(note.body);
  readerState.readerLoading = false;
  pdfNotesEditor.setOption("readOnly", !note.permissions.can_edit_body);
  showReaderTab(readerState.readerTab);
}

export async function openPdfReader(att) {
  readerAtt = att;
  readerState.readerData = null;
  pdfReaderNameInput.hidden = true;
  pdfReaderName.hidden = false;
  showReaderName(att);
  showPdf(att);
  loadMarks(att);
  pdfRefSummary.innerHTML = '<p class="pdf-ref-empty">Loading…</p>';
  pdfRefSummary.hidden = false;
  pdfRefForm.hidden = pdfRefCopyRow.hidden = pdfRefEdit.hidden = pdfRefFindToggle.hidden = true;
  setReaderStatus(pdfRefStatus, "");
  setReaderStatus(pdfRefState, "");
  pdfNotesLive.hidden = pdfNotesEditorWrap.hidden = pdfNotesHint.hidden = pdfNotesEmpty.hidden = true;
  if (!pdfReaderDialog.open) pdfReaderDialog.showModal();
  const res = await fetch(readingUrl(att));
  if (!res.ok) {
    pdfRefSummary.innerHTML = '<p class="pdf-ref-empty">Could not read this PDF\'s details.</p>';
    return;
  }
  readerState.readerData = await res.json();
  renderReaderReference();
  await loadReaderNote();
}

// a lookup/start answers with the whole reading view again
async function applyReaderResponse(res, doneMessage) {
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    setReaderStatus(pdfRefStatus, (typeof body.detail === "string" && body.detail) || "Something went wrong.", true);
    return false;
  }
  const hadNote = readerState.readerData && readerState.readerData.note_id;
  readerState.readerData = body;
  adoptNoteVersion(body);
  renderReaderReference();
  if (!hadNote && body.note_id) await loadReaderNote();
  setReaderStatus(pdfRefStatus, doneMessage);
  // a success note goes away on its own — the panel's room is the notes'
  if (doneMessage) setTimeout(() => pdfRefStatus.textContent === doneMessage && setReaderStatus(pdfRefStatus, ""), 3000);
  loadItems(); // the reading note shows up in the folder
  return true;
}

export async function closePdfReader() {
  await Promise.all([flushReaderNote(), flushReference(), flushMarkComment()]);
  pdfReaderDialog.close();
}

const pdfReaderMaximize = document.getElementById("pdf-reader-maximize");

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  pdfRefFindToggle.addEventListener("click", () => {
    showRefSearch(pdfRefSearch.hidden);
    if (!pdfRefSearch.hidden) pdfRefQuery.select();
  });

  pdfRefSearch.addEventListener("submit", async (e) => {
    e.preventDefault();
    pdfRefFind.disabled = true;
    await flushReference();
    setReaderStatus(pdfRefStatus, "Searching Crossref, arXiv, Semantic Scholar, OpenAlex…");
    try {
      const res = await fetch(readingUrl(readerAtt, "/lookup"), {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ query: pdfRefQuery.value.trim() || null }),
      });
      await applyReaderResponse(res, "Reference found.");
    } finally {
      pdfRefFind.disabled = false;
    }
  });

  document.getElementById("pdf-ref-copy").addEventListener("click", () => copyText(readerState.readerData.bibtex, "BibTeX"));
  document.getElementById("pdf-ref-copy-apa").addEventListener("click", () => {
    const c = readerState.readerData.citation;
    copyText(c.before + c.venue + c.after, "Citation");
  });

  pdfNotesStart.addEventListener("click", async () => {
    const res = await fetch(readingUrl(readerAtt), { method: "POST" });
    if ((await applyReaderResponse(res, "")) && readerState.readerTab === "source") pdfNotesEditor.focus();
  });
  document.getElementById("pdf-reader-close").addEventListener("click", closePdfReader);
  pdfReaderMaximize.addEventListener("click", () => {
    const on = pdfReaderDialog.classList.toggle("maximized");
    const label = on ? "Restore" : "Maximize";
    pdfReaderMaximize.querySelector(".material-symbols-outlined").textContent = on ? "fullscreen_exit" : "fullscreen";
    pdfReaderMaximize.title = label;
    pdfReaderMaximize.setAttribute("aria-label", label);
  });
}
