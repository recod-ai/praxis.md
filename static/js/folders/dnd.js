// folders/dnd.js — drag-and-drop of notes into folders

import { state } from "../core/state.js";
import { currentUser } from "../core/session.js";
import { itemsBaseUrl } from "../core/scope.js";
import { showToast } from "../ui/toast.js";
import { loadItems } from "../views/current.js";
import { isRepoPath, moveRepoEntry } from "./submodule-browser.js";

// --- notes drag-and-drop: move a note into a folder (List and Grid both
// call these on their own row/tile elements) — the server-side endpoint
// (PUT .../items/{id}/folder) already existed; this is its first UI
// trigger, mirroring the same dragstart/dragover/drop shape moveTaskToStatus
// already established for the Kanban/status-section drop targets ---

export function makeNoteDraggable(el, note) {
  // mirrors _move_item's own owner check server-side — dragging is just the
  // affordance, not a second place to decide who's allowed to move a note
  if (note.owner !== currentUser()) return;
  el.draggable = true;
  el.addEventListener("dragstart", (e) => {
    el.classList.add("dragging");
    e.dataTransfer.setData("text/plain", note.id);
  });
  el.addEventListener("dragend", () => el.classList.remove("dragging"));
}

export function makeFolderDropTarget(el, folderPath) {
  el.addEventListener("dragover", (e) => {
    e.preventDefault();
    el.classList.add("drag-over");
  });
  el.addEventListener("dragleave", () => el.classList.remove("drag-over"));
  el.addEventListener("drop", async (e) => {
    e.preventDefault();
    el.classList.remove("drag-over");
    const payload = e.dataTransfer.getData("text/plain");
    if (payload.startsWith("repo:")) await moveRepoEntry(payload.slice(5), folderPath);
    else if (isRepoPath(folderPath)) showToast("Notes of the workspace can't be dropped into a git repository folder.", "error");
    else await moveNoteToFolder(payload, folderPath);
  });
}

async function moveNoteToFolder(noteId, folderPath) {
  const note = state.itemsCache.find((i) => i.id === noteId);
  if (!note || (note.folder || "") === folderPath) return; // dropped on its own folder — nothing to do
  const res = await fetch(`${itemsBaseUrl()}/${noteId}/folder`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ folder: folderPath }),
  });
  if (res.ok) {
    await loadItems();
  } else {
    const err = await res.json();
    showToast(err.detail || "Could not move note.", "error");
  }
}
