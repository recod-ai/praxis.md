// reader/rename.js — renaming the PDF from the reader's title

import { showToast } from "../ui/toast.js";
import { renderCurrentView } from "../views/current.js";
import { attachmentsBaseUrl, attachmentUrl, loadNoteAttachments } from "../views/notes.js";
import { readerState } from "./state.js";
import { canEditReader, closePdfReader, pdfReaderDialog, readerAtt } from "./reader.js";
import { flushReference } from "./reference.js";
import { flushReaderNote } from "./notes.js";
import { closePdfDoc, pdfMarkPopover, pdfView, showPdf } from "./pdf.js";
import { flushMarkComment, hideMarkPopover } from "./popover.js";
import { renderMarksList } from "./marks-list.js";

// --- renaming the PDF from the reader's title: the server keeps the
// extension and points the reading note and every embed at the new name ---
export const pdfReaderName = document.getElementById("pdf-reader-name");
export const pdfReaderNameInput = document.getElementById("pdf-reader-name-input");

export function showReaderName(att) {
  pdfReaderName.textContent = att.filename;
  pdfReaderName.classList.toggle("editable", canEditReader());
  pdfReaderName.title = canEditReader() ? "Click to rename" : "";
  document.getElementById("pdf-reader-newtab").href = attachmentUrl(att);
}

let renamingPdf = false;
async function finishPdfRename(save) {
  if (pdfReaderNameInput.hidden || renamingPdf) return;
  const att = readerAtt;
  const stem = pdfReaderNameInput.value.trim();
  if (save && stem && stem !== att.filename.replace(/\.[^.]+$/, "")) {
    renamingPdf = true;
    // pending reference/notes saves still address the old name
    await Promise.all([flushReaderNote(), flushReference(), flushMarkComment()]);
    const res = await fetch(`${attachmentsBaseUrl()}/${encodeURIComponent(att.filename)}/filename?folder=${encodeURIComponent(att.folder || "")}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ filename: stem }),
    });
    renamingPdf = false;
    if (res.ok) {
      att.filename = (await res.json()).filename;
      showPdf(att, pdfView?.viewer.currentPageNumber || 1); // pdf.js fetches by the old name otherwise
      renderMarksList();
      await loadNoteAttachments();
      renderCurrentView();
    } else {
      showToast((await res.json().catch(() => ({}))).detail || "Could not rename the file.", "error");
    }
  }
  pdfReaderNameInput.hidden = true;
  pdfReaderName.hidden = false;
  showReaderName(att);
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  pdfReaderName.addEventListener("click", () => {
    if (!canEditReader() || !readerAtt) return;
    pdfReaderNameInput.value = readerAtt.filename.replace(/\.[^.]+$/, "");
    pdfReaderName.hidden = true;
    pdfReaderNameInput.hidden = false;
    pdfReaderNameInput.focus();
    pdfReaderNameInput.select();
  });

  pdfReaderNameInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); finishPdfRename(true); }
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finishPdfRename(false); }
  });
  pdfReaderNameInput.addEventListener("blur", () => finishPdfRename(true));
  pdfReaderDialog.addEventListener("cancel", (e) => {
    e.preventDefault(); // Esc: close the highlight's popover, or save first, then close
    if (!pdfMarkPopover.hidden) hideMarkPopover();
    else closePdfReader();
  });
  pdfReaderDialog.addEventListener("close", () => {
    closePdfDoc(); // stop holding the PDF in memory
    readerState.readerMarks = [];
    readerState.readerNote = null;
    readerState.readerBlock = null;
  });
}
