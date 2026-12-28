// editor/history.js — version history of the open document

import { closeOnBackdropClick } from "../core/dom.js";
import { state } from "../core/state.js";
import { currentRoleForScope, itemsBaseUrl } from "../core/scope.js";
import { historyBtn, historyCloseBtn, historyDialog, historyList, historyStatus } from "./editor.js";
import { cancelPendingAutosave } from "./autosave.js";
import { openItem } from "./open-item.js";
import { loadItems } from "../views/current.js";
import { openRepoFile, submoduleHistoryBase } from "../folders/repo-file.js";

// --- version history / audit panel — every save is a git commit (see
// docs/design/schema.md#versioning); this just surfaces that history and
// lets an editor restore an older version instead of only reading about it ---

function formatHistoryDate(iso) {
  return new Date(iso).toLocaleString();
}

// the open document's commits, and putting it back to one of them — an item's
// own history, or (repo note) the repository's commits touching that file
function docHistoryUrl() {
  if (state.repoFile) return `${submoduleHistoryBase()}?path=${encodeURIComponent(`${state.activeSubmodule}/${state.repoFile.path}`)}`;
  return `${itemsBaseUrl()}/${state.currentId}/history`;
}

function restoreDocVersion(sha) {
  if (state.repoFile) {
    return fetch(`${submoduleHistoryBase()}/restore`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: `${state.activeSubmodule}/${state.repoFile.path}`, sha }),
    });
  }
  return fetch(`${itemsBaseUrl()}/${state.currentId}/history/${sha}/restore`, { method: "POST" });
}

async function openHistoryDialog() {
  if (!state.currentId && !state.repoFile) return;
  historyStatus.textContent = "";
  historyList.innerHTML = "<p>Loading…</p>";
  historyDialog.showModal();
  const res = await fetch(docHistoryUrl());
  if (!res.ok) {
    historyList.innerHTML = "";
    historyStatus.textContent = "Could not load history.";
    return;
  }
  const commits = await res.json();
  historyList.innerHTML = "";
  if (!commits.length) {
    historyList.innerHTML = "<p>No history yet.</p>";
    return;
  }
  const canRestore = state.repoFile ? currentRoleForScope() !== "guest" : (state.currentPermissions ? state.currentPermissions.can_edit_body : false);
  commits.forEach((c, i) => {
    const row = document.createElement("div");
    row.className = "history-entry";
    const meta = document.createElement("div");
    meta.className = "history-entry-meta";
    // commit messages carry user-supplied names and titles: text, never markup (S8)
    const message = document.createElement("div");
    message.className = "history-entry-message";
    message.textContent = c.message;
    const sub = document.createElement("div");
    sub.className = "history-entry-sub";
    sub.textContent = `${c.author} · ${formatHistoryDate(c.date)}`;
    meta.append(message, sub);
    row.appendChild(meta);
    if (i > 0 && canRestore) { // the newest entry is already what's on disk — nothing to restore to
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = "Restore";
      btn.addEventListener("click", async () => {
        historyStatus.textContent = "Restoring…";
        const r = await restoreDocVersion(c.sha);
        if (r.ok) {
          historyDialog.close();
          if (state.repoFile) {
            state.docDirty = false; // what the editor held is replaced by the restored version on purpose
            cancelPendingAutosave();
            await openRepoFile(state.repoFile.path);
            return;
          }
          await openItem(state.currentId);
          await loadItems();
        } else {
          const detail = (await r.json().catch(() => ({}))).detail;
          historyStatus.textContent = (typeof detail === "string" && detail) || (detail && detail.reason) || "Could not restore this version.";
        }
      });
      row.appendChild(btn);
    }
    historyList.appendChild(row);
  });
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  historyBtn.addEventListener("click", openHistoryDialog);
  historyCloseBtn.addEventListener("click", () => historyDialog.close());
  closeOnBackdropClick(historyDialog);
}
