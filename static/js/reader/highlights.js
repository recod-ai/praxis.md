// reader/highlights.js — highlights drawn over the pages

import { attachmentsBaseUrl } from "../views/notes.js";
import { readerState } from "./state.js";
import { canEditReader, readerAtt } from "./reader.js";
import { pdfDoc, pdfView, pdfViewerEl } from "./pdf.js";
import { openMarkPopover } from "./popover.js";
import { renderMarksList } from "./marks-list.js";

// --- highlights: drawn over each page, in the PDF's own coordinates
// scaled to the page's size, so they follow every zoom ---

export function marksUrl(att, suffix = "") {
  return `${attachmentsBaseUrl()}/${encodeURIComponent(att.filename)}/highlights${suffix}?folder=${encodeURIComponent(att.folder || "")}`;
}

export async function loadMarks(att) {
  readerState.readerMarks = [];
  renderMarks();
  const res = await fetch(marksUrl(att));
  if (res.ok && att === readerAtt) {
    readerState.readerMarks = await res.json();
    renderMarks();
  }
}

export function renderMarks() {
  if (pdfView && pdfDoc) {
    for (let i = 0; i < pdfView.viewer.pagesCount; i++) drawMarks(pdfView.viewer.getPageView(i));
  }
  renderMarksList();
}

export function drawMarks(pageView) {
  if (!pageView?.div) return;
  pageView.div.querySelector(".pdf-mark-layer")?.remove();
  const marks = readerState.readerMarks.filter((m) => m.page === pageView.id);
  if (!marks.length) return;
  const { width, height } = pageView.viewport;
  const layer = document.createElement("div");
  layer.className = "pdf-mark-layer";
  for (const mark of marks) {
    for (const rect of mark.rects) {
      const [x1, y1, x2, y2] = pageView.viewport.convertToViewportRectangle(rect);
      const box = document.createElement("div");
      box.className = `pdf-mark mark-${mark.color}`;
      box.classList.toggle("active", readerState.markEditing?.mark?.id === mark.id);
      box.dataset.id = mark.id;
      box.style.left = `${(Math.min(x1, x2) / width) * 100}%`;
      box.style.top = `${(Math.min(y1, y2) / height) * 100}%`;
      box.style.width = `${(Math.abs(x2 - x1) / width) * 100}%`;
      box.style.height = `${(Math.abs(y2 - y1) / height) * 100}%`;
      layer.appendChild(box);
    }
  }
  // under the text layer, so selecting text over a highlight still works
  const canvas = pageView.div.querySelector(".canvasWrapper");
  if (canvas) canvas.after(layer);
  else pageView.div.prepend(layer);
}

// where a client-space point falls on a page, in the PDF's coordinates
function pdfPoint(pageView, clientX, clientY) {
  const box = pageView.div.getBoundingClientRect();
  return pageView.viewport.convertToPdfPoint(clientX - box.left - pageView.div.clientLeft, clientY - box.top - pageView.div.clientTop);
}

// the selection, page by page: the rectangles it covers, one per line, and its text
function selectionParts(range) {
  const parts = [];
  for (const pageDiv of pdfViewerEl.querySelectorAll(".page")) {
    const textLayer = pageDiv.querySelector(".textLayer");
    if (!textLayer || !range.intersectsNode(textLayer)) continue;
    const pageView = pdfView.viewer.getPageView(Number(pageDiv.dataset.pageNumber) - 1);
    const rects = [];
    let text = "";
    let last = null; // the previous piece's last client rect, to tell where words and lines break
    const walker = document.createTreeWalker(textLayer, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!range.intersectsNode(node)) continue;
      const piece = document.createRange();
      piece.selectNodeContents(node);
      if (range.comparePoint(node, 0) < 0) piece.setStart(range.startContainer, range.startOffset);
      if (range.comparePoint(node, node.length) > 0) piece.setEnd(range.endContainer, range.endOffset);
      const pieceRects = [...piece.getClientRects()].filter((r) => r.width > 0.5 && r.height > 0.5);
      const pieceText = piece.toString();
      if (!pieceRects.length || !pieceText.trim()) continue;
      const first = pieceRects[0];
      if (last && text && !/\s$/.test(text)) {
        const newLine = first.top > last.top + last.height / 2;
        const gap = first.left - last.right > last.height * 0.15;
        if ((newLine && !text.endsWith("-")) || (!newLine && gap)) text += " ";
      }
      text += pieceText;
      last = pieceRects[pieceRects.length - 1];
      for (const r of pieceRects) {
        const [ax, ay] = pdfPoint(pageView, r.left, r.top);
        const [bx, by] = pdfPoint(pageView, r.right, r.bottom);
        rects.push([Math.min(ax, bx), Math.min(ay, by), Math.max(ax, bx), Math.max(ay, by)]);
      }
    }
    if (rects.length) parts.push({ page: pageView.id, rects: mergeLines(rects), text: text.replace(/\s+/g, " ").trim() });
  }
  return parts;
}

// pdf.js splits a line into many spans; join the ones on the same line
function mergeLines(rects) {
  const lines = [];
  for (const r of rects.sort((a, b) => b[3] - a[3] || a[0] - b[0])) {
    const h = r[3] - r[1];
    const line = lines.find((l) => {
      const overlap = Math.min(l[3], r[3]) - Math.max(l[1], r[1]);
      return overlap > 0.5 * Math.min(h, l[3] - l[1]) && r[0] - l[2] < h && l[0] - r[2] < h;
    });
    if (line) {
      line[0] = Math.min(line[0], r[0]);
      line[1] = Math.min(line[1], r[1]);
      line[2] = Math.max(line[2], r[2]);
      line[3] = Math.max(line[3], r[3]);
    } else {
      lines.push([...r]);
    }
  }
  return lines.map((l) => l.map((v) => Math.round(v * 100) / 100));
}

function offerHighlight() {
  if (!canEditReader() || !pdfDoc) return;
  const sel = getSelection();
  if (sel.isCollapsed || !sel.rangeCount) return;
  const range = sel.getRangeAt(0);
  if (!pdfViewerEl.contains(range.commonAncestorContainer)) return;
  const parts = selectionParts(range);
  if (parts.length) openMarkPopover(null, parts);
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  pdfViewerEl.addEventListener("mouseup", () => setTimeout(offerHighlight)); // once the selection settles

  // a click (not a drag) on a highlight opens it
  pdfViewerEl.addEventListener("click", (e) => {
    if (!getSelection().isCollapsed || e.target.closest("a, .annotationLayer section")) return;
    const pageDiv = e.target.closest(".page");
    if (!pageDiv || !pdfView) return;
    const pageView = pdfView.viewer.getPageView(Number(pageDiv.dataset.pageNumber) - 1);
    const [x, y] = pdfPoint(pageView, e.clientX, e.clientY);
    const hit = [...readerState.readerMarks].reverse().find((m) =>
      m.page === pageView.id && m.rects.some((r) => x >= r[0] && x <= r[2] && y >= r[1] && y <= r[3]));
    if (hit) openMarkPopover(hit);
  });
}
