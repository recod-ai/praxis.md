// editor/open-item.js — opening an item in the editor

import { state } from "../core/state.js";
import { itemsBaseUrl } from "../core/scope.js";
import { hideEditorBanner, startPresence } from "../core/events.js";
import { memberCandidates } from "../ui/user-picker.js";
import { pickUser } from "../ui/user-pick-dialog.js";
import {
  attachFileBtn, attachNoteBtn, cm, deleteItemBtn, editorDialog, renameFileBtn, renderPreview, saveBtn,
  saveStatus, setFullscreen, setReadMode, toggleReadBtn, transferOwnerBtn,
} from "./editor.js";
import { cancelPendingAutosave, readyToLeaveDoc, saveCurrentDoc } from "./autosave.js";
import { headerSaveStatus, renderHeaderPanel, renderMetaSummary } from "./header-panel.js";
import { loadItems } from "../views/current.js";
import { leaveRepoFileMode } from "../folders/repo-file.js";

export async function openItem(id) {
  // switching to a different document while the dialog is already open (a
  // parent/subtask/reference link, all added after body-only editing
  // existed) would otherwise silently drop whatever hadn't autosaved yet
  if ((state.repoFile || (state.currentId && state.currentId !== id)) && !(await readyToLeaveDoc())) return;

  const res = await fetch(`${itemsBaseUrl()}/${id}`);
  if (!res.ok) return;
  const data = await res.json();
  leaveRepoFileMode();
  state.currentId = id;
  state.currentVersion = data.version;
  state.docDirty = false;
  cancelPendingAutosave(); // e.g. reopening the same item right after a transfer-ownership call
  cm.setValue(data.body);
  saveStatus.textContent = "";
  hideEditorBanner(); // a stale notice from whatever was open before this doesn't belong on a fresh item
  const meta = state.itemsCache.find((m) => m.id === id) || data.metadata;
  renderMetaSummary(meta);

  // server-computed, not re-derived client-side: combines the scope-wide
  // editor-or-above check with the item's own owner/assigned_to rules, so
  // a button here can never show something the API would then 403/409 —
  // see _get_item's docstring in main.py
  const perms = data.permissions;
  state.currentPermissions = perms;
  const canEditBody = perms.can_edit_body;
  transferOwnerBtn.hidden = !perms.can_transfer_owner;
  renameFileBtn.hidden = !perms.can_rename || data.metadata.type !== "knowledge";
  deleteItemBtn.hidden = !perms.can_delete;
  attachNoteBtn.hidden = !canEditBody;
  attachFileBtn.hidden = !canEditBody || data.metadata.type !== "knowledge";
  saveBtn.hidden = !canEditBody;
  toggleReadBtn.hidden = !canEditBody;
  await renderHeaderPanel(data.metadata, perms.can_edit_header);
  transferOwnerBtn.onclick = async () => {
    const picked = await pickUser({
      title: `Transfer ownership of ${id} to…`,
      getCandidates: () => memberCandidates([data.metadata.owner]),
    });
    if (!picked) return;
    const r = await fetch(`${itemsBaseUrl()}/${id}/owner`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ new_owner: picked.id }),
    });
    if (r.ok) {
      await loadItems();
      openItem(id);
    } else {
      // inline next to the Owner field, not a toast: this happens while
      // editor-dialog is itself a modal, so a toast (outside any dialog)
      // would render behind its backdrop and never actually be seen
      headerSaveStatus.style.color = "var(--danger)";
      headerSaveStatus.textContent = (await r.json()).detail || "Could not transfer ownership.";
    }
  };
  deleteItemBtn.onclick = async () => {
    if (!confirm(`Delete ${data.filename}? This can't be undone.`)) return;
    const r = await fetch(`${itemsBaseUrl()}/${id}`, { method: "DELETE" });
    if (r.ok) {
      cancelPendingAutosave(); // nothing left to flush on close — the file's gone
      editorDialog.close();
      loadItems();
    } else {
      headerSaveStatus.style.color = "var(--danger)";
      headerSaveStatus.textContent = (await r.json()).detail || "Could not delete.";
    }
  };
  renameFileBtn.onclick = async () => {
    const newName = prompt("Rename file to (no extension needed):", data.filename);
    if (!newName || !newName.trim() || newName.trim() === data.filename) return;
    const r = await fetch(`${itemsBaseUrl()}/${id}/filename`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ filename: newName.trim() }),
    });
    // in the topbar's status, like a repo note's rename — the header panel isn't shown while editing
    if (r.ok) {
      saveStatus.style.color = "var(--success)";
      saveStatus.textContent = `Renamed to ${(await r.json()).filename}.md`;
    } else {
      saveStatus.style.color = "var(--danger)";
      saveStatus.textContent = (await r.json()).detail || "Could not rename file.";
    }
  };

  setFullscreen(false); // each item opens windowed; fullscreen isn't remembered across items
  editorDialog.showModal();
  // showModal() only flips the `open` attribute — the dialog isn't actually
  // laid out by the browser until the next frame. Calling cm.refresh() (or
  // rendering into panes that are still mid-transition) before that measures
  // a zero-size container and CodeMirror ends up rendering blank, so this
  // waits a frame first.
  requestAnimationFrame(() => {
    // tasks open read-only (glance at status/progress first); knowledge
    // opens ready to edit. Anyone without edit rights on this specific item
    // never gets an edit view at all, regardless of type.
    setReadMode(!canEditBody || data.metadata.type === "task");
    renderPreview();
  });

  startPresence(id);
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  saveBtn.addEventListener("click", saveCurrentDoc);
}
