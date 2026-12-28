// editor/editor.js — the item editor dialog: preview, read mode, fullscreen

import { closeOnBackdropClick } from "../core/dom.js";
import { state } from "../core/state.js";
import { linkifyReferences, parseAttachmentUrl, renderMarkdownWithMath } from "../core/render.js";
import { sanitizeRepoHtml } from "../core/sanitize.js";
import { openAttachmentViewer } from "../ui/attachment-viewer.js";
import { createMarkdownEditor } from "./markdown-editor.js";
import { docNeedsConfirm, hasConflictMarkers, scheduleAutosave } from "./autosave.js";
import { openItem } from "./open-item.js";

export const editorDialog = document.getElementById("editor-dialog");
const editorEl = document.getElementById("editor");
export const cm = createMarkdownEditor(editorEl, {
  placeholder: "Start writing here — Markdown, and $math$ works too.",
  // F04: measure the whole document so the editor can grow to its content
  // (short items no longer open at a fixed 88vh, half-empty) — see the
  // #editor-dialog[open] / .CodeMirror auto-height rules in style.css.
  viewportMargin: Infinity,
});

// --- editor dialog (CodeMirror + math/markdown preview) ---

const editorPane = document.getElementById("editor-pane");
export const preview = document.getElementById("preview");
export const metaSummary = document.getElementById("meta-summary");
export const saveStatus = document.getElementById("save-status");
export const transferOwnerBtn = document.getElementById("transfer-owner-btn");
export const renameFileBtn = document.getElementById("rename-file-btn");
export const deleteItemBtn = document.getElementById("delete-item-btn");
export const attachNoteBtn = document.getElementById("attach-note-btn");
export const attachFileBtn = document.getElementById("attach-file-btn");
export const saveBtn = document.getElementById("save-btn");
export const historyBtn = document.getElementById("history-btn");
export const historyDialog = document.getElementById("history-dialog");
export const historyList = document.getElementById("history-list");
export const historyStatus = document.getElementById("history-status");
export const historyCloseBtn = document.getElementById("history-close");

export function renderPreview() {
  if (state.repoFile) {
    // a file from a git repo: sanitized (anyone with push access wrote it), and its relative images/links resolve inside the repo
    const dir = state.repoFile.path.includes("/") ? state.repoFile.path.slice(0, state.repoFile.path.lastIndexOf("/")) : "";
    preview.innerHTML = renderMarkdownWithMath(cm.getValue() || "", (html) => sanitizeRepoHtml(html, dir));
    return;
  }
  preview.innerHTML = linkifyReferences(renderMarkdownWithMath(cm.getValue() || ""));
}

export const toggleReadBtn = document.getElementById("toggle-read");
export const headerPanel = document.getElementById("header-panel");

export function setReadMode(isReadMode) {
  editorPane.classList.toggle("hidden", isReadMode);
  // the header (owner/status/tags/assigned_to/parent) is only ever shown —
  // and editable — while reading; it's hidden while editing the body, since
  // it's no longer part of the raw text you're editing there at all
  headerPanel.hidden = !isReadMode || !!state.repoFile; // a repo file has no item header
  // icon shows the destination of the click, same as the old label did
  // ("Edit" while reading, "Read mode" while editing)
  const label = isReadMode ? "Switch to edit mode" : "Switch to read mode";
  toggleReadBtn.querySelector(".material-symbols-outlined").textContent = isReadMode ? "edit" : "visibility";
  toggleReadBtn.title = label;
  toggleReadBtn.setAttribute("aria-label", label);
  cm.refresh();
}

const fullscreenBtn = document.getElementById("fullscreen-btn");

export function setFullscreen(on) {
  editorDialog.classList.toggle("fullscreen", on);
  const label = on ? "Exit fullscreen" : "Enter fullscreen";
  fullscreenBtn.querySelector(".material-symbols-outlined").textContent = on ? "fullscreen_exit" : "fullscreen";
  fullscreenBtn.title = label;
  fullscreenBtn.setAttribute("aria-label", label);
  // dialog size just changed — CodeMirror caches its own layout and goes
  // blank/misaligned until told to remeasure
  requestAnimationFrame(() => cm.refresh());
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  // the blank part of the pane below the last line is part of the editor too
  editorPane.addEventListener("mousedown", (e) => {
    if (e.target.closest(".CodeMirror-lines, .CodeMirror-gutters, .CodeMirror-scrollbar-filler, .CodeMirror-vscrollbar, .CodeMirror-hscrollbar")) return;
    e.preventDefault();
    cm.focus();
    cm.setCursor(cm.lastLine(), cm.getLine(cm.lastLine()).length);
  });

  preview.addEventListener("click", (e) => {
    const link = e.target.closest(".ref-link");
    if (link) {
      openItem(link.dataset.refId);
      return;
    }
    const media = e.target.closest("img, a");
    if (!media) return;
    const src = media.tagName === "IMG" ? media.getAttribute("src") : media.getAttribute("href");
    const att = src && parseAttachmentUrl(src);
    if (att) {
      e.preventDefault();
      openAttachmentViewer(att);
    }
  });

  cm.on("change", (instance, changeObj) => {
    renderPreview();
    if (changeObj.origin === "setValue") return; // a document loading (or a merge landing), not a real edit
    state.docDirty = true;
    // reset color explicitly — otherwise this neutral status can render in
    // whatever color a *previous* save cycle left behind (e.g. still red from
    // an earlier failed save), misreporting the current state as an error
    saveStatus.style.color = "var(--on-surface-variant)";
    if (hasConflictMarkers(cm.getValue())) {
      saveStatus.textContent = "Resolve the conflict markers to save";
      return;
    }
    saveStatus.textContent = "Unsaved changes…";
    scheduleAutosave();
  });

  toggleReadBtn.addEventListener("click", () => {
    setReadMode(!editorPane.classList.contains("hidden"));
  });

  fullscreenBtn.addEventListener("click", () => {
    setFullscreen(!editorDialog.classList.contains("fullscreen"));
  });

  document.getElementById("editor-close").addEventListener("click", () => {
    if (docNeedsConfirm() && !confirm("Your last changes to this note weren't saved. Discard them?")) return;
    editorDialog.close();
  });
  closeOnBackdropClick(editorDialog);
}
