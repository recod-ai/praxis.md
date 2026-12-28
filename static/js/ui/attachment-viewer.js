// ui/attachment-viewer.js — in-app viewer for attachments

import { closeOnBackdropClick, escapeAttr } from "../core/dom.js";
import { attachmentIconFor, attachmentUrl } from "../views/notes.js";
import { openPdfReader } from "../reader/reader.js";

export const attachmentViewerDialog = document.getElementById("attachment-viewer-dialog");
export const attachmentViewerBody = document.getElementById("attachment-viewer-body");
const attachmentViewerCloseBtn = document.getElementById("attachment-viewer-close");

// Native browser viewer (no library), embedded in an in-app dialog instead
// of navigating away — the ask was specifically "opens as a window inside",
// not a new tab. iframe already renders a PDF with the browser's own
// built-in viewer; an <img> does the same for an image.
export function openAttachmentViewer(att) {
  if (attachmentIconFor(att.filename) === "picture_as_pdf") {
    openPdfReader(att);
    return;
  }
  const url = attachmentUrl(att);
  attachmentViewerBody.innerHTML =
    attachmentIconFor(att.filename) === "picture_as_pdf"
      ? `<iframe src="${url}" title="${escapeAttr(att.filename)}" allowfullscreen></iframe>`
      : `<img src="${url}" alt="${escapeAttr(att.filename)}" />`;
  attachmentViewerDialog.showModal();
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  attachmentViewerCloseBtn.addEventListener("click", () => attachmentViewerDialog.close());
  closeOnBackdropClick(attachmentViewerDialog);
}
