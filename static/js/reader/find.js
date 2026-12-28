// reader/find.js — finding text in the PDF

import { pdfReaderDialog } from "./reader.js";
import { pdfFindCount, pdfFindInput, pdfView } from "./pdf.js";

// --- finding text: pdf.js's own find, highlighting every match ---

function runFind(again, previous = false) {
  pdfView?.eventBus.dispatch("find", {
    source: pdfFindInput, type: again ? "again" : "", query: pdfFindInput.value,
    caseSensitive: false, entireWord: false, highlightAll: true, findPrevious: previous, matchDiacritics: false,
  });
}

export function showFindCount(count) {
  if (!count || !pdfFindInput.value) pdfFindCount.textContent = "";
  else pdfFindCount.textContent = count.total ? `${count.current} / ${count.total}` : "No match";
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  pdfFindInput.addEventListener("input", () => runFind(false));
  pdfFindInput.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    runFind(true, e.shiftKey);
  });
  document.getElementById("pdf-find").addEventListener("submit", (e) => e.preventDefault());
  pdfReaderDialog.addEventListener("keydown", (e) => {
    // Ctrl+F finds in the PDF, unless typing in the side panel
    if ((e.ctrlKey || e.metaKey) && e.key === "f" && !e.target.closest("#pdf-reader-side")) {
      e.preventDefault();
      pdfFindInput.focus();
      pdfFindInput.select();
    }
  });
}
