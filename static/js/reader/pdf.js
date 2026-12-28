// reader/pdf.js — drawing the PDF with pdf.js

import { escapeAttr } from "../core/dom.js";
import { attachmentUrl } from "../views/notes.js";
import { showFindCount } from "./find.js";
import { drawMarks } from "./highlights.js";
import { hideMarkPopover } from "./popover.js";

// --- the PDF itself, drawn by pdf.js (loaded the first time the reader
// opens) with the highlights over it. A highlight is kept beside the PDF,
// never in it — see app/highlights.py; the download button writes them
// into a copy, to send. ---

const PDFJS_BASE = "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38";
export const MARK_COLORS = ["yellow", "green", "blue", "pink"];
export const MARKS_OPEN_KEY = "praxis_pdf_marks_open";
export const pdfViewerContainer = document.getElementById("pdf-viewer-container");
export const pdfViewerEl = document.getElementById("pdf-viewer");
const pdfViewStatus = document.getElementById("pdf-view-status");
const pdfPageLabel = document.getElementById("pdf-page-label");
export const pdfFindInput = document.getElementById("pdf-find-input");
export const pdfFindCount = document.getElementById("pdf-find-count");
export const pdfMarkPopover = document.getElementById("pdf-mark-popover");
export const pdfMarkColors = document.getElementById("pdf-mark-colors");
export const pdfMarkComment = document.getElementById("pdf-mark-comment");
export const pdfMarkDelete = document.getElementById("pdf-mark-delete");
export const pdfMarkText = document.getElementById("pdf-mark-text");
export const pdfMarkMeta = document.getElementById("pdf-mark-meta");
export const pdfMarksToggle = document.getElementById("pdf-marks-toggle");
export const pdfMarksCount = document.getElementById("pdf-marks-count");
export const pdfMarksCopy = document.getElementById("pdf-marks-copy");
export const pdfMarksExport = document.getElementById("pdf-marks-export");
export const pdfMarksEmpty = document.getElementById("pdf-marks-empty");
export const pdfMarksList = document.getElementById("pdf-marks-list");

let pdfjs = null; // the promise of { lib, viewer }, once loading started
export let pdfView = null; // { viewer, eventBus, linkService } — one viewer, reused for every PDF
export let pdfDoc = null;
let pdfLoadSeq = 0; // a newer PDF opened while one was loading wins
let pdfStartPage = 1;

function loadPdfjs() {
  if (!pdfjs) {
    const css = document.createElement("link");
    css.rel = "stylesheet";
    css.href = `${PDFJS_BASE}/web/pdf_viewer.css`;
    document.head.appendChild(css);
    pdfjs = (async () => {
      const lib = await import(`${PDFJS_BASE}/build/pdf.min.mjs`);
      lib.GlobalWorkerOptions.workerSrc = `${PDFJS_BASE}/build/pdf.worker.min.mjs`;
      globalThis.pdfjsLib = lib; // pdf_viewer.mjs looks for it there
      return { lib, viewer: await import(`${PDFJS_BASE}/web/pdf_viewer.mjs`) };
    })();
    pdfjs.catch(() => { pdfjs = null; css.remove(); }); // try again next time
  }
  return pdfjs;
}

async function ensurePdfViewer() {
  const { viewer: V } = await loadPdfjs();
  if (pdfView) return pdfView;
  const eventBus = new V.EventBus();
  const linkService = new V.PDFLinkService({ eventBus });
  const findController = new V.PDFFindController({ eventBus, linkService });
  const viewer = new V.PDFViewer({ container: pdfViewerContainer, viewer: pdfViewerEl, eventBus, linkService, findController });
  linkService.setViewer(viewer);
  eventBus.on("pagesinit", () => {
    viewer.currentScaleValue = "page-width";
    if (pdfStartPage > 1) viewer.currentPageNumber = pdfStartPage;
  });
  eventBus.on("pagechanging", ({ pageNumber }) => showPageLabel(pageNumber));
  eventBus.on("pagerendered", ({ source }) => drawMarks(source));
  eventBus.on("scalechanging", hideMarkPopover);
  eventBus.on("updatefindmatchescount", ({ matchesCount }) => showFindCount(matchesCount));
  eventBus.on("updatefindcontrolstate", ({ matchesCount }) => showFindCount(matchesCount));
  // keep fitting the width as the reader is maximized or the window resized
  new ResizeObserver(() => {
    if (pdfDoc && viewer.currentScaleValue === "page-width") viewer.currentScaleValue = "page-width";
  }).observe(pdfViewerContainer);
  pdfView = { viewer, eventBus, linkService };
  return pdfView;
}

export async function showPdf(att, page = 1) {
  const seq = ++pdfLoadSeq;
  closePdfDoc();
  pdfStartPage = page;
  pdfViewStatus.hidden = true;
  try {
    const { lib } = await loadPdfjs();
    const view = await ensurePdfViewer();
    const doc = await lib.getDocument({ url: attachmentUrl(att) }).promise;
    if (seq !== pdfLoadSeq) {
      doc.destroy();
      return;
    }
    pdfDoc = doc;
    view.viewer.setDocument(doc);
    view.linkService.setDocument(doc);
    showPageLabel(page);
  } catch {
    if (seq !== pdfLoadSeq) return;
    pdfViewStatus.innerHTML = `Could not show this PDF here — <a href="${escapeAttr(attachmentUrl(att))}" target="_blank" rel="noopener">open it in a new tab</a>.`;
    pdfViewStatus.hidden = false;
  }
}

export function closePdfDoc() {
  hideMarkPopover();
  if (pdfView) {
    pdfView.viewer.setDocument(null);
    pdfView.linkService.setDocument(null);
  }
  if (pdfDoc) pdfDoc.destroy();
  pdfDoc = null;
  pdfPageLabel.textContent = pdfFindCount.textContent = "";
}

function showPageLabel(page) {
  pdfPageLabel.textContent = pdfDoc ? `${page} / ${pdfDoc.numPages}` : "";
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  document.getElementById("pdf-zoom-out").addEventListener("click", () => pdfView?.viewer.decreaseScale());
  document.getElementById("pdf-zoom-in").addEventListener("click", () => pdfView?.viewer.increaseScale());
  document.getElementById("pdf-zoom-fit").addEventListener("click", () => {
    if (pdfView) pdfView.viewer.currentScaleValue = "page-width";
  });
}
