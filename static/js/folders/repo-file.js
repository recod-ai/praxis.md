// folders/repo-file.js — editing a submodule's Markdown file

import { escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { currentRoleForScope } from "../core/scope.js";
import { hideEditorBanner, presenceIndicator, stopPresence } from "../core/events.js";
import { showToast } from "../ui/toast.js";
import { attachmentViewerDialog } from "../ui/attachment-viewer.js";
import {
  attachFileBtn, attachNoteBtn, cm, deleteItemBtn, editorDialog, historyBtn, metaSummary, preview,
  renameFileBtn, renderPreview, saveBtn, saveStatus, setFullscreen, setReadMode, toggleReadBtn,
  transferOwnerBtn,
} from "../editor/editor.js";
import { refPickerDialog, refPickerList } from "../editor/ref-picker.js";
import { autosaveTimer, cancelPendingAutosave, readyToLeaveDoc, saveCurrentDoc } from "../editor/autosave.js";
import { nowBtn } from "../views/requests.js";
import { renderCurrentView } from "../views/current.js";
import { openSubmoduleFile, submoduleFilesUrl, submoduleFileUrl, submoduleKindFor } from "./submodule.js";
import { submoduleEntriesUrl } from "./submodule-browser.js";

// --- a markdown file of a submodule's repo, in the same editor as any note ---
// Same editor, same toolbar (attach a note or a file, history, rename,
// delete, read mode, fullscreen) and same autosave with merge (see
// saveCurrentDoc). What's different is underneath: every change is a commit
// on the repository itself, the history is the repo's, and a repo has no
// item header — ownership, status, tags — to show.

export function submoduleFileBase() {
  return state.scope.type === "project" ? `/api/projects/${state.scope.slug}/submodule-file` : `/api/knowledge-bases/${state.scope.slug}/submodule-file`;
}

export function submoduleHistoryBase() {
  return state.scope.type === "project" ? `/api/projects/${state.scope.slug}/submodule-history` : `/api/knowledge-bases/${state.scope.slug}/submodule-history`;
}

function repoFileDir() {
  return state.repoFile.path.includes("/") ? state.repoFile.path.slice(0, state.repoFile.path.lastIndexOf("/")) : "";
}

// a link the repo itself understands (relative to the note, as on Forgejo) — the preview resolves it the same way
function repoRelativeLink(name) {
  return encodeURI(name).replace(/\(/g, "%28").replace(/\)/g, "%29");
}

// The attach-note / attach-file pickers for a repo note: the other notes, or
// the pictures and PDFs, in the note's own folder of the repo (an item's
// pickers likewise list its own folder's attachments).
export async function renderRepoPickerList(mode, filterText) {
  const dir = repoFileDir();
  const res = await fetch(`${submoduleFilesUrl()}?folder=${encodeURIComponent(dir ? `${state.activeSubmodule}/${dir}` : state.activeSubmodule)}`);
  const entries = res.ok ? (await res.json()).entries : [];
  const self = state.repoFile.path.split("/").pop();
  const q = (filterText || "").trim().toLowerCase();
  const matches = entries.filter((e) =>
    (mode === "note" ? e.kind === "md" && e.name !== self : e.kind === "image" || e.kind === "pdf") &&
    (!q || e.name.toLowerCase().includes(q)));
  refPickerList.innerHTML = "";
  for (const entry of matches) {
    const row = document.createElement("div");
    row.className = "ref-picker-row";
    row.innerHTML = `<span>${escapeAttr(entry.name)}</span>`;
    row.addEventListener("click", () => {
      const link = repoRelativeLink(entry.name);
      cm.replaceSelection(entry.kind === "image" ? `![${entry.name}](${link})` : `[${entry.name}](${link})`);
      refPickerDialog.close();
      cm.focus();
    });
    refPickerList.appendChild(row);
  }
  if (!matches.length) {
    refPickerList.innerHTML = `<span class="header-empty-hint">${mode === "note" ? "No other notes" : "No pictures or PDFs"} in this note’s folder.</span>`;
  }
}

function renderRepoFileMeta() {
  metaSummary.innerHTML = `<span class="meta-title type-title-m">${escapeAttr(state.repoFile.path.split("/").pop())}</span><span class="meta-id">git repository · ${escapeAttr(state.activeSubmodule)}/${escapeAttr(state.repoFile.path)}</span>`;
}

async function renameRepoFile() {
  const current = state.repoFile.path.split("/").pop();
  const newName = (prompt("Rename file to (no extension needed):", current.replace(/\.(md|markdown)$/i, "")) || "").trim();
  if (!newName) return;
  const fileName = /\.(md|markdown)$/i.test(newName) ? newName : `${newName}.md`;
  if (fileName === current) return;
  if (autosaveTimer) await saveCurrentDoc(); // the edit lands under the old name first, then the file moves
  const dir = repoFileDir();
  const newPath = dir ? `${dir}/${fileName}` : fileName;
  const r = await fetch(`${submoduleEntriesUrl()}/move`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ path: `${state.activeSubmodule}/${state.repoFile.path}`, to: `${state.activeSubmodule}/${newPath}` }),
  });
  if (r.ok) {
    state.repoFile.path = newPath;
    renderRepoFileMeta();
    saveStatus.style.color = "var(--success)";
    saveStatus.textContent = `Renamed to ${fileName}.`;
    renderCurrentView();
  } else {
    // inline, not a toast: the editor is a modal and a toast would sit behind it
    const detail = (await r.json().catch(() => ({}))).detail;
    saveStatus.style.color = "var(--danger)";
    saveStatus.textContent = (typeof detail === "string" && detail) || "Could not rename this file.";
  }
}

async function deleteRepoFile() {
  if (!confirm(`Delete ${state.repoFile.path.split("/").pop()}? This becomes a commit on the repository (the history keeps it).`)) return;
  const r = await fetch(`${submoduleEntriesUrl()}?path=${encodeURIComponent(`${state.activeSubmodule}/${state.repoFile.path}`)}`, { method: "DELETE" });
  if (r.ok) {
    cancelPendingAutosave(); // nothing left to flush on close — the file's gone
    state.docDirty = false;
    editorDialog.close();
    renderCurrentView();
  } else {
    const detail = (await r.json().catch(() => ({}))).detail;
    saveStatus.style.color = "var(--danger)";
    saveStatus.textContent = (typeof detail === "string" && detail) || "Could not delete this file.";
  }
}

export function leaveRepoFileMode() {
  if (!state.repoFile) return;
  for (const [el, wasHidden] of state.repoFile.hidden) el.hidden = wasHidden;
  state.repoFile = null;
}

export async function openRepoFile(repoPath) {
  if ((state.repoFile || state.currentId) && !(await readyToLeaveDoc())) return;
  const res = await fetch(submoduleFileUrl(repoPath));
  if (!res.ok) {
    showToast((await res.json().catch(() => ({}))).detail || "Could not open this file.", "error");
    return;
  }
  const text = await res.text();
  cancelPendingAutosave();
  stopPresence();
  state.currentId = null;
  const canEdit = currentRoleForScope() !== "guest";
  if (!state.repoFile) {
    // only what a repo has no counterpart for: an owner to transfer, a task's Now, who else has it open
    const controls = [transferOwnerBtn, nowBtn, presenceIndicator];
    state.repoFile = { hidden: new Map(controls.map((el) => [el, el.hidden])) };
    for (const el of controls) el.hidden = true;
  }
  state.repoFile.path = repoPath;
  state.currentVersion = res.headers.get("X-Content-Version") || "";
  state.docDirty = false;
  // the same toolbar as a note the person can edit (see openItem)
  for (const el of [saveBtn, toggleReadBtn, attachNoteBtn, attachFileBtn, renameFileBtn, deleteItemBtn]) el.hidden = !canEdit;
  historyBtn.hidden = false;
  renameFileBtn.onclick = renameRepoFile;
  deleteItemBtn.onclick = deleteRepoFile;
  cm.setValue(text);
  saveStatus.textContent = "";
  hideEditorBanner();
  renderRepoFileMeta();
  attachmentViewerDialog.close();
  setFullscreen(false);
  if (!editorDialog.open) editorDialog.showModal();
  requestAnimationFrame(() => {
    setReadMode(!canEdit);
    renderPreview();
  });
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  // a link inside the preview to another file of the same repo opens it in place
  preview.addEventListener("click", (e) => {
    const a = state.repoFile && e.target.closest("a[data-repo-path]");
    if (!a) return;
    e.preventDefault();
    const path = a.dataset.repoPath;
    const kind = submoduleKindFor(path);
    if (kind === "md") openRepoFile(path);
    else if (kind) openSubmoduleFile(path);
  });
}
