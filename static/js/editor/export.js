// editor/export.js — export the rendered preview as PDF

import { escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { preview, renderPreview } from "./editor.js";

// --- export PDF: the rendered preview (math, images, [[refs]] included),
// laid out for A4 and handed to the browser's own print dialog, where "Save
// as PDF" produces the file — no server-side renderer to install or keep in
// step with how the preview renders. Printed from a hidden iframe so the
// page itself (and the open editor) stays as it is. ---

const PRINT_CSS = `
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;600&family=IBM+Plex+Mono&family=IBM+Plex+Serif:wght@500;600&display=swap');
@page {
  size: A4;
  margin: 20mm 18mm;
  /* Defining the margin boxes ourselves stops Chrome from printing its own
     header and footer (date, title, URL) there — only a page number stays. */
  @top-left { content: ""; }
  @top-right { content: ""; }
  @bottom-left { content: ""; }
  @bottom-right { content: counter(page) " / " counter(pages); font: 8.5pt "IBM Plex Sans", sans-serif; color: #888; }
}
body { margin: 0; color: #111; font: 10.5pt/1.55 "IBM Plex Sans", system-ui, sans-serif; overflow-wrap: anywhere; }
h1, h2, h3, h4 { font-family: "IBM Plex Serif", Georgia, serif; font-weight: 600; line-height: 1.3; break-after: avoid; }
h1 { font-size: 20pt; margin: 0 0 12pt; }
h2 { font-size: 15pt; margin: 18pt 0 6pt; }
h3 { font-size: 12.5pt; margin: 14pt 0 4pt; }
img { max-width: 100%; height: auto; break-inside: avoid; }
pre, code { font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: 9pt; }
pre { white-space: pre-wrap; background: #f4f4f4; padding: 8pt; border-radius: 4pt; break-inside: avoid; print-color-adjust: exact; -webkit-print-color-adjust: exact; }
table { border-collapse: collapse; break-inside: avoid; }
th, td { border: 1px solid #bbb; padding: 3pt 6pt; text-align: left; }
blockquote { margin: 0 0 0 4pt; padding-left: 10pt; border-left: 3px solid #ccc; color: #444; }
a { color: inherit; }
.ref-broken { border-bottom: 1px dashed #999; }
.katex-display { overflow: hidden; }
`;

function exportPdfTitle() {
  if (state.repoFile) return state.repoFile.path.split("/").pop().replace(/\.md$/i, "");
  const meta = state.itemsCache.find((i) => i.id === state.currentId);
  return (meta && meta.title) || state.currentId || "document";
}

async function exportPdf() {
  renderPreview(); // what's in the editor right now, saved or not
  const frame = document.createElement("iframe");
  frame.setAttribute("aria-hidden", "true");
  frame.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0;visibility:hidden";
  document.body.appendChild(frame);
  const loaded = new Promise((resolve) => frame.addEventListener("load", resolve, { once: true }));
  const doc = frame.contentDocument;
  doc.open();
  // the title becomes the suggested file name; <base> keeps attachment URLs working
  doc.write(`<!doctype html><html><head><meta charset="utf-8"><title>${escapeAttr(exportPdfTitle())}</title>` +
    `<base href="${escapeAttr(location.href)}">` +
    `<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.css">` +
    `<style>${PRINT_CSS}</style></head><body>${preview.innerHTML}</body></html>`);
  doc.close();
  await loaded; // images and stylesheets
  try { await frame.contentDocument.fonts.ready; } catch (e) { /* print with fallback fonts */ }
  const remove = () => frame.remove();
  frame.contentWindow.addEventListener("afterprint", () => setTimeout(remove, 0), { once: true });
  setTimeout(remove, 60000); // in case afterprint never fires
  frame.contentWindow.focus();
  frame.contentWindow.print();
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  document.getElementById("export-pdf-btn").addEventListener("click", exportPdf);
}
