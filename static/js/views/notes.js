// views/notes.js — the notes views (List and Grid), attachments and breadcrumbs

import { escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { currentUser, displayNameFor } from "../core/session.js";
import { currentRoleForScope, foldersUrl, itemsBaseUrl, loadNoteFolders } from "../core/scope.js";
import { showToast } from "../ui/toast.js";
import { avatarHTML } from "../ui/avatars.js";
import { openAttachmentViewer } from "../ui/attachment-viewer.js";
import { openItem } from "../editor/open-item.js";
import { mainTitle } from "./nav.js";
import { loadItems, renderCurrentView } from "./current.js";
import { openFolderSettings } from "../folders/settings.js";
import { makeFolderDropTarget, makeNoteDraggable } from "../folders/dnd.js";
import { submoduleFolderFor } from "../folders/submodule.js";
import {
  renderSubmoduleBrowser, repoRequest, submoduleEntriesUrl, submoduleUploadUrl,
} from "../folders/submodule-browser.js";

export const notesListView = document.getElementById("notes-list-view");
export const notesGridView = document.getElementById("notes-grid-view");
const newFolderBtn = document.getElementById("new-folder-btn");
const uploadAttachmentBtn = document.getElementById("upload-attachment-btn");
const attachmentFileInput = document.getElementById("attachment-file-input");

// --- notes: List (Drive-style columns) / Grid (Drive-style tiles),
// organized into real folders on disk under knowledge/ (see _list_folders
// server-side) — folders are navigated in-place, not a separate route ---

function directSubfolders() {
  const prefix = state.currentNoteFolder ? `${state.currentNoteFolder}/` : "";
  return state.notesFoldersCache
    .filter((f) => (state.currentNoteFolder ? f.path.startsWith(prefix) && !f.path.slice(prefix.length).includes("/") : !f.path.includes("/")))
    .sort((a, b) => a.path.localeCompare(b.path));
}

export function attachmentsBaseUrl() {
  if (!state.scope) return null;
  return state.scope.type === "project" ? `/api/projects/${state.scope.slug}/attachments` : `/api/knowledge-bases/${state.scope.slug}/attachments`;
}

export function attachmentUrl(att) {
  return `${attachmentsBaseUrl()}/${encodeURIComponent(att.filename)}?folder=${encodeURIComponent(att.folder)}`;
}

export function attachmentIconFor(filename) {
  return filename.toLowerCase().endsWith(".pdf") ? "picture_as_pdf" : "image";
}

export async function loadNoteAttachments() {
  if (!attachmentsBaseUrl()) {
    state.notesAttachmentsCache = [];
    return;
  }
  const res = await fetch(`${attachmentsBaseUrl()}?folder=${encodeURIComponent(state.currentNoteFolder)}`);
  state.notesAttachmentsCache = res.ok ? await res.json() : [];
}

function attachmentsInCurrentFolder() {
  return state.notesAttachmentsCache.slice().sort((a, b) => a.filename.localeCompare(b.filename));
}

async function deleteAttachment(att, e) {
  e.stopPropagation();
  if (!confirm(`Delete "${att.filename}"? This can't be undone.`)) return;
  const res = await fetch(`${attachmentsBaseUrl()}/${encodeURIComponent(att.filename)}?folder=${encodeURIComponent(att.folder)}`, {
    method: "DELETE",
  });
  if (res.ok) {
    await loadNoteAttachments();
    renderCurrentView();
  } else {
    showToast((await res.json()).detail || "Could not delete attachment.", "error");
  }
}

function notesInCurrentFolder() {
  return state.itemsCache
    .filter((i) => i.type === "knowledge" && (i.folder || "") === state.currentNoteFolder)
    .sort((a, b) => (a.title || a.id).localeCompare(b.title || b.id));
}

export function renderNotesBreadcrumb() {
  // Lives in #main-title itself (not a separate row below the toolbar) —
  // "back + full path" replaces the plain "{scope} — Notes" text selectScope
  // sets, so the path reads as part of the title instead of a second line.
  const displayName = state.scopeConfig && state.scopeConfig.name ? state.scopeConfig.name : (state.scope ? state.scope.slug : "");
  const parts = state.currentNoteFolder ? state.currentNoteFolder.split("/") : [];
  let acc = "";
  const segments = [{ label: `${displayName} — Notes`, path: "" }];
  for (const part of parts) {
    acc = acc ? `${acc}/${part}` : part;
    segments.push({ label: part, path: acc });
  }

  // one level up from wherever we are now — "" (root) if already at a
  // top-level folder; hidden entirely at the root, where there's no "up"
  const parentPath = parts.slice(0, -1).join("/");
  const backHTML = state.currentNoteFolder
    ? '<button type="button" id="notes-back-btn" class="btn-icon" title="Back" aria-label="Back to parent folder">' +
      '<span class="material-symbols-outlined" aria-hidden="true">arrow_back</span></button>'
    : "";

  mainTitle.innerHTML = backHTML + segments
    .map((s) => `<button type="button" class="breadcrumb-item" data-path="${escapeAttr(s.path)}">${escapeAttr(s.label)}</button>`)
    .join('<span class="breadcrumb-sep">/</span>');

  const backBtn = document.getElementById("notes-back-btn");
  if (backBtn) {
    backBtn.addEventListener("click", () => {
      state.currentNoteFolder = parentPath;
      renderCurrentView();
    });
    makeFolderDropTarget(backBtn, parentPath); // drop-to-move-up-a-level too
  }
  for (const btn of mainTitle.querySelectorAll(".breadcrumb-item")) {
    btn.addEventListener("click", () => {
      state.currentNoteFolder = btn.dataset.path;
      renderCurrentView();
    });
    // dropping a note on a breadcrumb segment moves it there directly —
    // the one way to move something back up to a parent folder (or to the
    // root) while browsing a nested one, without leaving the current view
    makeFolderDropTarget(btn, btn.dataset.path);
  }
}

function folderTileClick(folderPath) {
  return () => {
    state.currentNoteFolder = folderPath;
    renderCurrentView();
  };
}

export function rowDeleteButtonHTML(label) {
  return `<button type="button" class="btn-icon row-delete-btn" title="${label}" aria-label="${label}">` +
    '<span class="material-symbols-outlined" aria-hidden="true">delete</span></button>';
}

function rowSettingsButtonHTML(label) {
  return `<button type="button" class="btn-icon row-settings-btn" title="${label}" aria-label="${label}">` +
    '<span class="material-symbols-outlined" aria-hidden="true">settings</span></button>';
}

// Server enforces "owner only" (see main.py's _delete_item), this just
// surfaces whatever it says. Same DELETE route the single-item editor's
// own delete button already uses.
async function deleteNoteItem(note, e) {
  e.stopPropagation();
  if (!confirm(`Delete "${note.title || note.id}"? This can't be undone.`)) return;
  const res = await fetch(`${itemsBaseUrl()}/${note.id}`, { method: "DELETE" });
  if (res.ok) {
    await loadItems();
  } else {
    showToast((await res.json()).detail || "Could not delete note.", "error");
  }
}

export async function renderNotesList() {
  if (submoduleFolderFor(state.currentNoteFolder)) return renderSubmoduleBrowser(notesListView, "list");
  await loadNoteAttachments();
  notesListView.innerHTML = "";
  renderNotesBreadcrumb();
  const canEditScope = currentRoleForScope() !== "guest";

  const table = document.createElement("div");
  table.className = "notes-table";
  table.innerHTML = '<div class="notes-table-header"><span>Name</span><span>Owner</span><span>Modified</span></div>';

  for (const folder of directSubfolders()) {
    const row = document.createElement("div");
    row.className = "notes-table-row";
    const icon = folder.type === "submodule" ? "deployed_code" : "folder";
    row.innerHTML =
      `<span class="notes-name-cell"><span class="material-symbols-outlined icon-inline" aria-hidden="true">${icon}</span> ${escapeAttr(folder.path.split("/").pop())}${canEditScope ? rowSettingsButtonHTML("Folder settings") : ""}</span><span></span><span></span>`;
    row.addEventListener("click", folderTileClick(folder.path));
    if (canEditScope) {
      row.querySelector(".row-settings-btn").addEventListener("click", (e) => { e.stopPropagation(); openFolderSettings(folder); });
    }
    makeFolderDropTarget(row, folder.path);
    table.appendChild(row);
  }
  for (const note of notesInCurrentFolder()) {
    const row = document.createElement("div");
    row.className = "notes-table-row";
    const isOwner = note.owner === currentUser();
    row.innerHTML =
      `<span class="notes-name-cell"><span class="material-symbols-outlined icon-inline" aria-hidden="true">description</span> ${escapeAttr(note.title || note.id)}${isOwner ? rowDeleteButtonHTML("Delete note") : ""}</span>` +
      `<span>${note.owner ? avatarHTML(note.owner, "avatar-owner") + " " + escapeAttr(displayNameFor(note.owner)) : ""}</span>` +
      `<span>${escapeAttr(note.updated || "")}</span>`;
    row.addEventListener("click", () => openItem(note.id));
    if (isOwner) row.querySelector(".row-delete-btn").addEventListener("click", (e) => deleteNoteItem(note, e));
    makeNoteDraggable(row, note);
    table.appendChild(row);
  }
  for (const att of attachmentsInCurrentFolder()) {
    const row = document.createElement("div");
    row.className = "notes-table-row";
    const isOwner = att.owner === currentUser();
    row.innerHTML =
      `<span class="notes-name-cell"><span class="material-symbols-outlined icon-inline" aria-hidden="true">${attachmentIconFor(att.filename)}</span> ${escapeAttr(att.filename)}${isOwner ? rowDeleteButtonHTML("Delete attachment") : ""}</span>` +
      `<span>${att.owner ? avatarHTML(att.owner, "avatar-owner") + " " + escapeAttr(displayNameFor(att.owner)) : ""}</span>` +
      `<span>${escapeAttr(att.uploaded || "")}</span>`;
    row.addEventListener("click", () => openAttachmentViewer(att));
    if (isOwner) row.querySelector(".row-delete-btn").addEventListener("click", (e) => deleteAttachment(att, e));
    table.appendChild(row);
  }
  notesListView.appendChild(table);
}

export async function renderNotesGrid() {
  if (submoduleFolderFor(state.currentNoteFolder)) return renderSubmoduleBrowser(notesGridView, "grid");
  await loadNoteAttachments();
  notesGridView.innerHTML = "";
  renderNotesBreadcrumb();
  const canEditScope = currentRoleForScope() !== "guest";

  const grid = document.createElement("div");
  grid.className = "notes-grid";

  for (const folder of directSubfolders()) {
    const tile = document.createElement("div");
    tile.className = "notes-tile notes-tile-folder";
    const icon = folder.type === "submodule" ? "deployed_code" : "folder";
    tile.innerHTML =
      `<div class="notes-tile-icon"><span class="material-symbols-outlined" aria-hidden="true">${icon}</span></div>` +
      `<div class="notes-tile-name">${escapeAttr(folder.path.split("/").pop())}</div>` +
      (canEditScope ? rowSettingsButtonHTML("Folder settings") : "");
    tile.addEventListener("click", folderTileClick(folder.path));
    if (canEditScope) {
      tile.querySelector(".row-settings-btn").addEventListener("click", (e) => { e.stopPropagation(); openFolderSettings(folder); });
    }
    makeFolderDropTarget(tile, folder.path);
    grid.appendChild(tile);
  }
  for (const note of notesInCurrentFolder()) {
    const tile = document.createElement("div");
    tile.className = "notes-tile";
    const isOwner = note.owner === currentUser();
    tile.innerHTML =
      `<div class="notes-tile-titlebar">` +
      `<span class="notes-tile-icon"><span class="material-symbols-outlined" aria-hidden="true">description</span></span>` +
      `<span class="notes-tile-name">${escapeAttr(note.title || note.id)}</span>` +
      `</div>` +
      `<div class="notes-tile-preview">${escapeAttr(note.excerpt || "")}</div>` +
      `<div class="notes-tile-footer">${note.owner ? avatarHTML(note.owner, "avatar-owner") + `<span class="notes-tile-owner-name">${escapeAttr(displayNameFor(note.owner))}</span>` : ""}</div>` +
      (isOwner ? rowDeleteButtonHTML("Delete note") : "");
    tile.addEventListener("click", () => openItem(note.id));
    if (isOwner) tile.querySelector(".row-delete-btn").addEventListener("click", (e) => deleteNoteItem(note, e));
    makeNoteDraggable(tile, note);
    grid.appendChild(tile);
  }
  for (const att of attachmentsInCurrentFolder()) {
    const tile = document.createElement("div");
    tile.className = "notes-tile";
    const isOwner = att.owner === currentUser();
    tile.innerHTML =
      `<div class="notes-tile-titlebar">` +
      `<span class="notes-tile-icon"><span class="material-symbols-outlined" aria-hidden="true">${attachmentIconFor(att.filename)}</span></span>` +
      `<span class="notes-tile-name">${escapeAttr(att.filename)}</span>` +
      `</div>` +
      `<div class="notes-tile-footer">${att.owner ? avatarHTML(att.owner, "avatar-owner") + `<span class="notes-tile-owner-name">${escapeAttr(displayNameFor(att.owner))}</span>` : ""}</div>` +
      (isOwner ? rowDeleteButtonHTML("Delete attachment") : "");
    tile.addEventListener("click", () => openAttachmentViewer(att));
    if (isOwner) tile.querySelector(".row-delete-btn").addEventListener("click", (e) => deleteAttachment(att, e));
    grid.appendChild(tile);
  }
  notesGridView.appendChild(grid);
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  uploadAttachmentBtn.addEventListener("click", () => attachmentFileInput.click());
  attachmentFileInput.addEventListener("change", async () => {
    const file = attachmentFileInput.files[0];
    attachmentFileInput.value = "";
    if (!file) return;
    const formData = new FormData();
    formData.append("folder", state.currentNoteFolder);
    formData.append("file", file);
    const inRepo = !!submoduleFolderFor(state.currentNoteFolder);
    const res = await fetch(inRepo ? submoduleUploadUrl() : attachmentsBaseUrl(), { method: "POST", body: formData });
    if (res.ok) {
      if (!inRepo) await loadNoteAttachments();
      renderCurrentView();
    } else {
      showToast((await res.json()).detail || "Could not upload file.", "error");
    }
  });

  newFolderBtn.addEventListener("click", async () => {
    const name = prompt("New folder name:");
    if (!name || !name.trim()) return;
    const path = state.currentNoteFolder ? `${state.currentNoteFolder}/${name.trim()}` : name.trim();
    if (submoduleFolderFor(state.currentNoteFolder)) {
      if (await repoRequest("POST", submoduleEntriesUrl(), { path, kind: "folder" })) renderCurrentView();
      return;
    }
    const res = await fetch(foldersUrl(), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    if (res.ok) {
      await loadNoteFolders();
      renderCurrentView();
    } else {
      showToast((await res.json()).detail || "Could not create folder.", "error");
    }
  });
}
