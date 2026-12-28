// reader/reference.js — the reference form (fields or BibTeX) and lookup

import { AUTOSAVE_DELAY } from "../editor/autosave.js";
import { loadItems } from "../views/current.js";
import { readerState } from "./state.js";
import {
  adoptNoteVersion, canEditReader, loadReaderNote, pdfRefBibtexInput, pdfRefCopyRow, pdfRefEdit,
  pdfRefFields, pdfRefFindToggle, pdfRefForm, pdfRefState, pdfRefStatus, pdfRefSummary, pdfRefUndo,
  readerAtt, readingUrl, renderReaderReference, renderReferenceView, setReaderStatus, showRefSearch,
} from "./reader.js";

// --- the reference form: its fields, or the BibTeX itself ---

function fieldsRecord() {
  const r = {};
  for (const el of pdfRefFields) r[el.dataset.f] = el.value.trim();
  r.authors = r.authors.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
    if (!l.includes(",")) {
      const parts = l.split(/\s+/);
      return { family: parts.pop(), given: parts.join(" ") };
    }
    const [family, ...given] = l.split(",");
    return { family: family.trim(), given: given.join(",").trim() };
  });
  return r;
}

function fillRefFields(record) {
  const r = record || { type: "article" };
  for (const el of pdfRefFields) {
    const f = el.dataset.f;
    el.value = f === "authors" ? (r.authors || []).map((a) => (a.given ? `${a.family}, ${a.given}` : a.family)).join("\n")
      : f === "type" ? r.type || "article" : r[f] == null ? "" : String(r[f]);
  }
  showRefType();
}

// the venue's label and the type's own fields follow the type
function showRefType() {
  const type = pdfRefForm.querySelector('[data-f="type"]').value;
  document.getElementById("pdf-ref-venue-label").textContent =
    type === "inproceedings" ? "Conference" : type === "preprint" ? "Repository (if not arXiv)" : "Journal";
  for (const el of pdfRefForm.querySelectorAll("[data-only]")) el.hidden = el.dataset.only !== type;
  for (const el of pdfRefForm.querySelectorAll("[data-not]")) el.hidden = el.dataset.not === type;
}

function setRefMode(mode) {
  readerState.refMode = mode;
  for (const b of pdfRefForm.querySelectorAll("[data-ref-mode]")) b.classList.toggle("active", b.dataset.refMode === mode);
  document.getElementById("pdf-ref-fields").hidden = mode !== "fields";
  document.getElementById("pdf-ref-raw").hidden = mode !== "bibtex";
  if (mode === "fields") fillRefFields(readerState.readerData.record);
  else pdfRefBibtexInput.value = readerState.readerData.bibtex;
}

async function openRefEditor(focusField) {
  if (!canEditReader() || !readerState.readerData) return;
  readerState.refBefore = readerState.readerData.bibtex;
  pdfRefUndo.hidden = true;
  pdfRefSummary.hidden = true;
  pdfRefEdit.hidden = pdfRefCopyRow.hidden = pdfRefFindToggle.hidden = true;
  showRefSearch(false);
  pdfRefForm.hidden = false;
  setRefMode(readerState.refMode);
  setReaderStatus(pdfRefStatus, "");
  const target = readerState.refMode === "fields" ? pdfRefForm.querySelector(`[data-f="${focusField || "title"}"]`) : pdfRefBibtexInput;
  target.focus();
}

async function closeRefEditor() {
  await flushReference();
  if (!pdfRefStatus.classList.contains("error")) renderReaderReference();
}

async function saveReference() {
  clearTimeout(readerState.refSaveTimer);
  readerState.refSaveTimer = null;
  if (!readerState.refDirty) return;
  readerState.refDirty = false;
  let url, body;
  if (readerState.refMode === "fields") {
    const record = fieldsRecord();
    if (!record.title) {
      setReaderStatus(pdfRefState, "Needs a title", true);
      return;
    }
    url = readingUrl(readerAtt, "/reference");
    body = record;
  } else {
    url = readingUrl(readerAtt, "/bibtex");
    body = { bibtex: pdfRefBibtexInput.value };
  }
  setReaderStatus(pdfRefState, "Saving…");
  readerState.refSaving = fetch(url, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  try {
    const res = await readerState.refSaving;
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      setReaderStatus(pdfRefState, "Not saved", true);
      setReaderStatus(pdfRefStatus, (typeof data.detail === "string" && data.detail) || "Could not save the reference.", true);
      return;
    }
    const hadNote = readerState.readerData.note_id;
    readerState.readerData = data;
    adoptNoteVersion(data);
    renderReferenceView();
    setReaderStatus(pdfRefState, "Saved");
    setReaderStatus(pdfRefStatus, "");
    pdfRefUndo.hidden = data.bibtex === readerState.refBefore;
    if (!hadNote && data.note_id) {
      await loadReaderNote();
      loadItems(); // the reading note shows up in the folder
    }
  } finally {
    readerState.refSaving = null;
  }
}

function referenceEdited() {
  readerState.refDirty = true;
  setReaderStatus(pdfRefState, "Unsaved…");
  clearTimeout(readerState.refSaveTimer);
  readerState.refSaveTimer = setTimeout(saveReference, AUTOSAVE_DELAY);
}

export async function flushReference() {
  if (readerState.refSaving) await readerState.refSaving;
  if (readerState.refDirty) await saveReference();
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  for (const el of pdfRefFields) {
    el.addEventListener("input", referenceEdited);
    if (el.dataset.f === "type") el.addEventListener("change", showRefType);
  }
  pdfRefBibtexInput.addEventListener("input", referenceEdited);
  for (const b of pdfRefForm.querySelectorAll("[data-ref-mode]")) {
    b.addEventListener("click", async () => {
      if (b.dataset.refMode === readerState.refMode) return;
      await flushReference(); // the other mode starts from what was saved
      if (!pdfRefStatus.classList.contains("error")) setRefMode(b.dataset.refMode);
    });
  }
  pdfRefEdit.addEventListener("click", () => openRefEditor());
  pdfRefSummary.addEventListener("click", (e) => {
    if (!canEditReader()) return;
    const field = e.target.closest(".pdf-ref-byline") ? "authors" : e.target.closest(".pdf-ref-citation") ? "venue" : "title";
    openRefEditor(field);
  });
  document.getElementById("pdf-ref-done").addEventListener("click", closeRefEditor);
  pdfRefForm.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    e.preventDefault(); // Esc closes the form, not the reader
    e.stopPropagation();
    closeRefEditor().then(() => pdfRefEdit.focus());
  });
  pdfRefUndo.addEventListener("click", async () => {
    clearTimeout(readerState.refSaveTimer);
    readerState.refDirty = false;
    if (readerState.refSaving) await readerState.refSaving;
    const res = await fetch(readingUrl(readerAtt, "/bibtex"), {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ bibtex: readerState.refBefore }),
    });
    if (!res.ok) return;
    readerState.readerData = await res.json();
    adoptNoteVersion(readerState.readerData);
    renderReferenceView();
    setRefMode(readerState.refMode);
    pdfRefUndo.hidden = true;
    setReaderStatus(pdfRefState, "Saved");
    setReaderStatus(pdfRefStatus, "");
  });
}
