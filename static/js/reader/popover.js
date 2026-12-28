// reader/popover.js — the popover to create or edit a highlight

import { showToast } from "../ui/toast.js";
import { AUTOSAVE_DELAY } from "../editor/autosave.js";
import { readerState } from "./state.js";
import { canEditReader, pdfReaderDialog, readerAtt } from "./reader.js";
import {
  MARK_COLORS, pdfMarkColors, pdfMarkComment, pdfMarkDelete, pdfMarkMeta, pdfMarkPopover, pdfMarkText,
  pdfView, pdfViewerContainer, pdfViewerEl,
} from "./pdf.js";
import { marksUrl, renderMarks } from "./highlights.js";

// --- the popover under a selection (pick a color to highlight it) or
// under a highlight (its color, comment and who made it) ---

export function openMarkPopover(mark, parts = null) {
  hideMarkPopover();
  readerState.markEditing = mark ? { mark } : { parts };
  const editable = mark ? mark.mine : canEditReader();
  pdfMarkColors.innerHTML = MARK_COLORS.map((c) => {
    const label = c[0].toUpperCase() + c.slice(1);
    return `<button type="button" class="pdf-mark-dot mark-${c}${mark?.color === c ? " active" : ""}" data-color="${c}" title="${label}" aria-label="${label}"></button>`;
  }).join("");
  pdfMarkColors.hidden = !editable;
  pdfMarkComment.hidden = !!mark;
  pdfMarkDelete.hidden = !mark?.mine;
  pdfMarkText.hidden = !mark || (!mark.mine && !mark.comment);
  pdfMarkText.readOnly = !mark?.mine;
  pdfMarkText.value = mark?.comment || "";
  pdfMarkMeta.hidden = !mark;
  pdfMarkMeta.textContent = mark ? `${mark.author} · ${mark.created}` : "";
  for (const box of pdfViewerEl.querySelectorAll(".pdf-mark")) box.classList.toggle("active", box.dataset.id === mark?.id);
  pdfMarkPopover.hidden = false;
  placeMarkPopover(mark || parts[parts.length - 1]);
}

// just under the lowest line, inside the scrolling area so it scrolls along
function placeMarkPopover({ page, rects }) {
  const pageView = pdfView.viewer.getPageView(page - 1);
  const lowest = rects.reduce((a, b) => (b[1] < a[1] ? b : a));
  const [x1, y1, x2, y2] = pageView.viewport.convertToViewportRectangle(lowest);
  const pageBox = pageView.div.getBoundingClientRect();
  const area = pdfViewerContainer.getBoundingClientRect();
  const left = pageBox.left - area.left + pdfViewerContainer.scrollLeft + pageView.div.clientLeft + Math.min(x1, x2);
  const top = pageBox.top - area.top + pdfViewerContainer.scrollTop + pageView.div.clientTop + Math.max(y1, y2) + 6;
  const maxLeft = pdfViewerContainer.scrollLeft + pdfViewerContainer.clientWidth - pdfMarkPopover.offsetWidth - 8;
  pdfMarkPopover.style.left = `${Math.max(8, Math.min(left, maxLeft))}px`;
  pdfMarkPopover.style.top = `${top}px`;
}

export function hideMarkPopover() {
  if (pdfMarkPopover.hidden) return;
  flushMarkComment();
  pdfMarkPopover.hidden = true;
  readerState.markEditing = null;
  for (const box of pdfViewerEl.querySelectorAll(".pdf-mark.active")) box.classList.remove("active");
}

async function createMarks(color, comment) {
  const { parts } = readerState.markEditing;
  const att = readerAtt;
  hideMarkPopover();
  getSelection().removeAllRanges();
  let first = null;
  for (const part of parts) {
    const res = await fetch(marksUrl(att), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...part, color }),
    });
    if (!res.ok) {
      showToast((await res.json().catch(() => ({}))).detail || "Could not save the highlight.", "error");
      break;
    }
    const marks = await res.json();
    if (att !== readerAtt) return;
    readerState.readerMarks = marks;
    first = first || marks[marks.length - 1];
  }
  renderMarks();
  if (!first) return;
  openMarkPopover(first);
  if (comment) pdfMarkText.focus();
}

async function saveMark(att, mark, change) {
  const res = await fetch(marksUrl(att, `/${encodeURIComponent(mark.id)}`), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(change),
  });
  if (!res.ok) {
    showToast((await res.json().catch(() => ({}))).detail || "Could not save the highlight.", "error");
    return;
  }
  const marks = await res.json();
  if (att !== readerAtt) return;
  readerState.readerMarks = marks;
  if (readerState.markEditing?.mark?.id === mark.id) readerState.markEditing.mark = marks.find((m) => m.id === mark.id) || readerState.markEditing.mark;
  renderMarks();
}

export function flushMarkComment() {
  clearTimeout(readerState.markSaveTimer);
  readerState.markSaveTimer = null;
  const pending = readerState.markPending;
  readerState.markPending = null;
  return pending ? saveMark(pending.att, pending.mark, { comment: pending.comment }) : Promise.resolve();
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  // clicking anywhere else closes it
  pdfReaderDialog.addEventListener("mousedown", (e) => {
    if (!pdfMarkPopover.hidden && !pdfMarkPopover.contains(e.target)) hideMarkPopover();
  });

  pdfMarkColors.addEventListener("click", (e) => {
    const color = e.target.closest("[data-color]")?.dataset.color;
    if (!color || !readerState.markEditing) return;
    readerState.markColor = color;
    if (!readerState.markEditing.mark) {
      createMarks(color, false);
      return;
    }
    for (const dot of pdfMarkColors.children) dot.classList.toggle("active", dot.dataset.color === color);
    saveMark(readerAtt, readerState.markEditing.mark, { color });
  });
  pdfMarkComment.addEventListener("click", () => createMarks(readerState.markColor, true));
  pdfMarkText.addEventListener("input", () => {
    if (!readerState.markEditing?.mark) return;
    readerState.markPending = { att: readerAtt, mark: readerState.markEditing.mark, comment: pdfMarkText.value };
    clearTimeout(readerState.markSaveTimer);
    readerState.markSaveTimer = setTimeout(flushMarkComment, AUTOSAVE_DELAY);
  });
  pdfMarkDelete.addEventListener("click", async () => {
    const mark = readerState.markEditing?.mark;
    if (!mark) return;
    const att = readerAtt;
    readerState.markPending = null;
    hideMarkPopover();
    const res = await fetch(marksUrl(att, `/${encodeURIComponent(mark.id)}`), { method: "DELETE" });
    if (!res.ok) {
      showToast((await res.json().catch(() => ({}))).detail || "Could not remove the highlight.", "error");
      return;
    }
    const marks = await res.json();
    if (att !== readerAtt) return;
    readerState.readerMarks = marks;
    renderMarks();
  });
}
