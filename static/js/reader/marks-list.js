// reader/marks-list.js — the side list of highlights

import { copyText, escapeAttr } from "../core/dom.js";
import { attachmentsBaseUrl } from "../views/notes.js";
import { readerState } from "./state.js";
import { canEditReader, readerAtt } from "./reader.js";
import {
  MARKS_OPEN_KEY, pdfDoc, pdfMarksCopy, pdfMarksCount, pdfMarksEmpty, pdfMarksExport, pdfMarksList,
  pdfMarksToggle, pdfView,
} from "./pdf.js";
import { flushMarkComment, openMarkPopover } from "./popover.js";

// --- the side panel's list: every highlight in reading order, to jump
// to; copied as markdown or downloaded inside a copy of the PDF ---

function marksInOrder() {
  return [...readerState.readerMarks].sort((a, b) => a.page - b.page || Math.max(...b.rects.map((r) => r[3])) - Math.max(...a.rects.map((r) => r[3])));
}

function marksOpen() {
  try { return localStorage.getItem(MARKS_OPEN_KEY) === "1"; } catch (e) { return false; }
}

export function renderMarksList() {
  const marks = marksInOrder();
  const open = marksOpen();
  pdfMarksToggle.setAttribute("aria-expanded", String(open));
  pdfMarksCount.textContent = marks.length ? `· ${marks.length}` : "";
  pdfMarksEmpty.textContent = canEditReader() ? "Select text in the PDF to highlight it." : "No highlights yet.";
  pdfMarksEmpty.hidden = marks.length > 0;
  pdfMarksCopy.hidden = pdfMarksExport.hidden = !marks.length;
  if (readerAtt) pdfMarksExport.href = `${attachmentsBaseUrl()}/${encodeURIComponent(readerAtt.filename)}/annotated?folder=${encodeURIComponent(readerAtt.folder || "")}`;
  pdfMarksList.hidden = !open || !marks.length;
  pdfMarksList.innerHTML = marks.map((m) =>
    `<li><button type="button" class="pdf-mark-item mark-${m.color}" data-id="${escapeAttr(m.id)}">` +
    `<span class="pdf-mark-page">p. ${m.page}</span><span class="pdf-mark-quote">${escapeAttr(m.text || "…")}</span>` +
    (m.comment ? `<span class="pdf-mark-note">${escapeAttr(m.comment)}</span>` : "") +
    `</button></li>`).join("");
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  pdfMarksToggle.addEventListener("click", () => {
    try { localStorage.setItem(MARKS_OPEN_KEY, marksOpen() ? "0" : "1"); } catch (e) { /* stays as it is */ }
    renderMarksList();
  });

  pdfMarksList.addEventListener("click", (e) => {
    const id = e.target.closest("[data-id]")?.dataset.id;
    const mark = readerState.readerMarks.find((m) => m.id === id);
    if (!mark || !pdfDoc) return;
    const top = Math.max(...mark.rects.map((r) => r[3]));
    pdfView.viewer.scrollPageIntoView({ pageNumber: mark.page, destArray: [null, { name: "XYZ" }, null, top + 60, null] });
    openMarkPopover(mark);
  });

  pdfMarksCopy.addEventListener("click", () => {
    const md = marksInOrder().map((m) => `> ${m.text} (p. ${m.page})` + (m.comment ? `\n\n${m.comment}` : "")).join("\n\n");
    copyText(md, "Highlights");
  });

  pdfMarksExport.addEventListener("click", async (e) => {
    // a comment still being typed goes into the copy too
    if (!readerState.markPending) return;
    e.preventDefault();
    await flushMarkComment();
    window.location.href = pdfMarksExport.href;
  });
}
