// folders/submodule-browser.js — browsing and changing a submodule's files

import { copyText, escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { displayNameFor, userProfiles } from "../core/session.js";
import { currentRoleForScope } from "../core/scope.js";
import { showToast } from "../ui/toast.js";
import { avatarHTML } from "../ui/avatars.js";
import { renderCurrentView } from "../views/current.js";
import { renderNotesBreadcrumb, rowDeleteButtonHTML } from "../views/notes.js";
import { openFolderSettings } from "./settings.js";
import { makeFolderDropTarget } from "./dnd.js";
import { openSubmoduleFile, submoduleFilesUrl, submoduleFolderFor } from "./submodule.js";

export function submoduleUploadUrl() {
  return state.scope.type === "project" ? `/api/projects/${state.scope.slug}/submodule-upload` : `/api/knowledge-bases/${state.scope.slug}/submodule-upload`;
}

export function submoduleEntriesUrl() {
  return state.scope.type === "project" ? `/api/projects/${state.scope.slug}/submodule-entries` : `/api/knowledge-bases/${state.scope.slug}/submodule-entries`;
}

export function isRepoPath(path) {
  return !!state.activeSubmodule && (path === state.activeSubmodule || path.startsWith(`${state.activeSubmodule}/`));
}

export async function repoRequest(method, url, body) {
  const res = await fetch(url, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.ok) return true;
  const detail = (await res.json().catch(() => ({}))).detail;
  showToast((typeof detail === "string" && detail) || "The repository didn't accept that change.", "error");
  return false;
}

async function deleteRepoEntry(entry, e) {
  e.stopPropagation();
  const what = entry.kind === "dir" ? `folder "${entry.name}" and everything in it` : `"${entry.name}"`;
  if (!confirm(`Delete ${what}? This becomes a commit on the repository (the history keeps it).`)) return;
  if (await repoRequest("DELETE", `${submoduleEntriesUrl()}?path=${encodeURIComponent(`${state.currentNoteFolder}/${entry.name}`)}`)) renderCurrentView();
}

async function renameRepoEntry(entry, e) {
  e.stopPropagation();
  const answer = prompt("Rename to:", entry.name);
  if (!answer || !answer.trim() || answer.trim() === entry.name) return;
  let name = answer.trim().replace(/[\/]/g, "-");
  // a file keeps its extension even if it's left off
  if (entry.kind !== "dir") {
    const ext = entry.name.includes(".") ? entry.name.slice(entry.name.lastIndexOf(".")) : "";
    if (ext && !name.toLowerCase().endsWith(ext.toLowerCase())) name += ext;
  }
  const from = `${state.currentNoteFolder}/${entry.name}`;
  if (await repoRequest("POST", `${submoduleEntriesUrl()}/move`, { path: from, to: `${state.currentNoteFolder}/${name}` })) renderCurrentView();
}

export async function moveRepoEntry(fullPath, destFolder) {
  if (!isRepoPath(destFolder)) {
    showToast("A repository file can only be moved inside its own repository.", "error");
    return;
  }
  const name = fullPath.split("/").pop();
  const to = `${destFolder}/${name}`;
  if (to === fullPath) return;
  if (await repoRequest("POST", `${submoduleEntriesUrl()}/move`, { path: fullPath, to })) renderCurrentView();
}

// Who last changed a file/folder in the repo: a praxis.md user (avatar + name) when the commit came from here, else just the name git has.
function repoAuthorHTML(author) {
  if (!author) return "";
  if (userProfiles[author]) return avatarHTML(author, "avatar-owner") + " " + escapeAttr(displayNameFor(author));
  return escapeAttr(author);
}

function repoEntryIcon(kind) {
  return { dir: "folder", md: "description", pdf: "picture_as_pdf", image: "image" }[kind];
}

function openRepoEntry(entry, data) {
  if (entry.kind === "dir") {
    state.currentNoteFolder = `${state.currentNoteFolder}/${entry.name}`;
    renderCurrentView();
  } else {
    openSubmoduleFile(data.subpath ? `${data.subpath}/${entry.name}` : entry.name);
  }
}

function makeRepoEntryDraggable(el, entry) {
  if (entry.kind === "dir") return; // folders are renamed, not dragged — same as normal folders
  el.draggable = true;
  el.addEventListener("dragstart", (e) => {
    el.classList.add("dragging");
    e.dataTransfer.setData("text/plain", `repo:${state.currentNoteFolder}/${entry.name}`);
  });
  el.addEventListener("dragend", () => el.classList.remove("dragging"));
}

// The same list/grid, breadcrumb, new note / folder / upload, rename, delete and drag-to-move as a normal folder — on the repository, where every change is a commit. (No owner header, no per-folder permissions: anyone who can edit here can push.)
export async function renderSubmoduleBrowser(container, mode) {
  container.innerHTML = '<p class="muted">Loading…</p>';
  renderNotesBreadcrumb();
  const res = await fetch(`${submoduleFilesUrl()}?folder=${encodeURIComponent(state.currentNoteFolder)}`);
  if (!res.ok) {
    container.innerHTML = `<p class="muted">${escapeAttr((await res.json()).detail || "Could not load this repository.")}</p>`;
    return;
  }
  const data = await res.json();
  state.activeSubmodule = data.submodule;
  container.innerHTML = "";
  const canEdit = currentRoleForScope() !== "guest";

  const bar = document.createElement("div");
  bar.className = "submodule-bar";
  bar.innerHTML =
    `<span class="submodule-bar-note"><span class="material-symbols-outlined icon-inline" aria-hidden="true">deployed_code</span> Git repository${data.branch ? ` · branch <b>${escapeAttr(data.branch)}</b>` : ""} · every change is a commit</span>` +
    `<span class="submodule-bar-actions">` +
    (canEdit ? '<button type="button" class="btn-tonal" data-settings>Settings</button>' : "") +
    (data.remote ? `<button type="button" class="btn-tonal" data-copy="${escapeAttr(data.remote)}">Copy HTTPS URL</button>` : "") +
    (data.remote_ssh ? `<button type="button" class="btn-tonal" data-copy="${escapeAttr(data.remote_ssh)}">Copy SSH URL</button>` : "") +
    `</span>`;
  for (const b of bar.querySelectorAll("button[data-copy]")) b.addEventListener("click", () => copyText(b.dataset.copy, "Clone URL"));
  const settingsBtn = bar.querySelector("button[data-settings]");
  if (settingsBtn) settingsBtn.addEventListener("click", () => openFolderSettings(submoduleFolderFor(state.currentNoteFolder)));
  container.appendChild(bar);
  if (data.sync_error) {
    const warn = document.createElement("p");
    warn.className = "muted submodule-warning";
    warn.textContent = `Showing the last copy praxis.md has — ${data.sync_error}`;
    container.appendChild(warn);
  }

  const wrap = document.createElement("div");
  const buttons = (entry) =>
    canEdit
      ? '<button type="button" class="btn-icon row-rename-btn" title="Rename" aria-label="Rename"><span class="material-symbols-outlined" aria-hidden="true">edit</span></button>' +
        rowDeleteButtonHTML(entry.kind === "dir" ? "Delete folder" : "Delete")
      : "";
  const wire = (el, entry) => {
    el.addEventListener("click", () => openRepoEntry(entry, data));
    if (canEdit) {
      el.querySelector(".row-rename-btn").addEventListener("click", (e) => renameRepoEntry(entry, e));
      el.querySelector(".row-delete-btn").addEventListener("click", (e) => deleteRepoEntry(entry, e));
      makeRepoEntryDraggable(el, entry);
    }
    if (entry.kind === "dir") makeFolderDropTarget(el, `${state.currentNoteFolder}/${entry.name}`);
  };

  if (mode === "grid") {
    wrap.className = "notes-grid";
    for (const entry of data.entries) {
      const tile = document.createElement("div");
      tile.className = entry.kind === "dir" ? "notes-tile notes-tile-folder" : "notes-tile";
      tile.innerHTML = entry.kind === "dir"
        ? `<div class="notes-tile-icon"><span class="material-symbols-outlined" aria-hidden="true">folder</span></div><div class="notes-tile-name">${escapeAttr(entry.name)}</div>${buttons(entry)}`
        : `<div class="notes-tile-titlebar"><span class="notes-tile-icon"><span class="material-symbols-outlined" aria-hidden="true">${repoEntryIcon(entry.kind)}</span></span><span class="notes-tile-name">${escapeAttr(entry.name)}</span></div>` +
          `<div class="notes-tile-footer">${repoAuthorHTML(entry.author)}</div>${buttons(entry)}`;
      wire(tile, entry);
      wrap.appendChild(tile);
    }
  } else {
    wrap.className = "notes-table";
    wrap.innerHTML = '<div class="notes-table-header"><span>Name</span><span>Owner</span><span>Modified</span></div>';
    for (const entry of data.entries) {
      const row = document.createElement("div");
      row.className = "notes-table-row";
      row.innerHTML =
        `<span class="notes-name-cell"><span class="material-symbols-outlined icon-inline" aria-hidden="true">${repoEntryIcon(entry.kind)}</span> ${escapeAttr(entry.name)}${buttons(entry)}</span>` +
        `<span>${repoAuthorHTML(entry.author)}</span><span>${escapeAttr(entry.modified || "")}</span>`;
      wire(row, entry);
      wrap.appendChild(row);
    }
  }
  if (!data.entries.length) {
    const empty = document.createElement("p");
    empty.className = "muted submodule-empty";
    empty.textContent = canEdit
      ? "Nothing to show here yet — add a note, a folder or a file with the + button, or push to the repository."
      : "No notes, PDFs or images here yet.";
    container.appendChild(empty);
  }
  container.appendChild(wrap);
}
