// core/dom.js — small DOM helpers shared by every module

import { showToast } from "../ui/toast.js";

export const root = document.documentElement;

export function closeOnBackdropClick(dialogEl) {
  // A click event's target is the dialog element itself only when it lands
  // on the ::backdrop — any click on the dialog's own content lands on some
  // descendant instead, so this needs no rect math (which broke when a
  // click handler resized the dialog synchronously before this one ran,
  // e.g. toggling fullscreen off — the rect it read back was already the
  // new, smaller one, so the original click point looked like it fell
  // outside and closed the whole dialog instead of just shrinking it).
  dialogEl.addEventListener("click", (e) => {
    if (e.target === dialogEl) dialogEl.close();
  });
}

export function escapeAttr(s) {
  return String(s).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

export async function copyText(text, label) {
  try {
    await navigator.clipboard.writeText(text);
    showToast(`${label} copied`);
  } catch {
    showToast("Could not copy — select the text and copy it by hand.", "error");
  }
}
