// folders/settings.js — folder settings: write access, submodule, rename, delete

import { closeOnBackdropClick, escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { currentUser, displayNameFor } from "../core/session.js";
import { currentRoleForScope, foldersUrl, loadNoteFolders } from "../core/scope.js";
import { avatarHTML } from "../ui/avatars.js";
import { attachUserPicker, memberCandidates } from "../ui/user-picker.js";
import { loadItems, renderCurrentView } from "../views/current.js";

const folderSettingsDialog = document.getElementById("folder-settings-dialog");
const folderSettingsNormal = document.getElementById("folder-settings-normal");
const folderSettingsSubmodule = document.getElementById("folder-settings-submodule");
const folderUsersChips = document.getElementById("folder-users-chips");
const folderUsersAdd = document.getElementById("folder-users-add");
const folderSubmoduleToggle = document.getElementById("folder-submodule-toggle");
const folderSubmoduleRemote = document.getElementById("folder-submodule-remote");
const folderSubmoduleRemoteSsh = document.getElementById("folder-submodule-remote-ssh");
const fsIcon = document.getElementById("fs-icon");
const fsName = document.getElementById("fs-name");
const fsPath = document.getElementById("fs-path");
const fsType = document.getElementById("fs-type");
const fsOwner = document.getElementById("fs-owner");
const fsReaders = document.getElementById("fs-readers");
const fsWriteHint = document.getElementById("fs-write-hint");
const folderSettingsStatus = document.getElementById("folder-settings-status");
const folderSettingsCloseBtn = document.getElementById("folder-settings-close");
const folderSettingsSaveBtn = document.getElementById("folder-settings-save");
const folderDeleteBtn = document.getElementById("folder-delete-btn");
const folderRenameBtn = document.getElementById("folder-rename-btn");

// --- folder settings (gear icon): write-ACL (users) for a normal folder,
// or the git remote link for a submodule one — see docs/design/schema.md ---

let folderSettingsPath = null;
let folderSettingsUsers = [];

// A person as a chip: avatar, name, and a small badge (owner / admin / editor / guest).
function personChipHTML(username, badge, removable) {
  return `<span class="tag-chip person-chip">${avatarHTML(username)} ${escapeAttr(displayNameFor(username))}` +
    (badge ? `<span class="role-badge role-${escapeAttr(badge)}">${escapeAttr(badge)}</span>` : "") +
    (removable ? `<button type="button" data-user="${escapeAttr(username)}" aria-label="Remove ${escapeAttr(displayNameFor(username))}">&times;</button>` : "") +
    "</span>";
}

let folderSettingsFolder = null; // the folder object the dialog is showing
let folderSettingsCanManage = false;

// "Can write" shows who can actually write, not only who was named:
//  - a git repository: every editor/admin of the project (no per-person list there);
//  - a normal folder with nobody named: the same, every editor/admin;
//  - a normal folder with people named: the owner, the admins (always), and the named people (removable).
function renderFolderUsersChips() {
  const folder = folderSettingsFolder;
  const members = state.scopeConfig ? state.scopeConfig.members : {};
  const withRole = (role) => Object.keys(members).filter((u) => members[u] === role).sort();
  const admins = withRole("admin");
  const editors = withRole("editor");
  const isSubmodule = folder.type === "submodule";
  let html = "";
  if (isSubmodule || !folderSettingsUsers.length) {
    html = [...admins.map((u) => personChipHTML(u, "admin")), ...editors.map((u) => personChipHTML(u, "editor"))].join("");
    fsWriteHint.textContent = isSubmodule
      ? "Everyone with edit access to this project can push to the repository — there's no per-person list for a git repository."
      : "Open to every editor of this project. Add people below to restrict writing to them (admins can always write).";
  } else {
    const named = new Set([folder.owner, ...admins, ...folderSettingsUsers].filter(Boolean));
    if (folder.owner) html += personChipHTML(folder.owner, "owner");
    for (const u of admins) if (u !== folder.owner) html += personChipHTML(u, "admin");
    for (const u of folderSettingsUsers) if (u !== folder.owner && !admins.includes(u)) html += personChipHTML(u, members[u] || "", folderSettingsCanManage);
    fsWriteHint.textContent = `Only these ${named.size} can write here. Remove everyone to open it to all editors again.`;
  }
  folderUsersChips.innerHTML = html || '<span class="muted">Nobody</span>';
  for (const btn of folderUsersChips.querySelectorAll("button")) {
    btn.addEventListener("click", () => {
      folderSettingsUsers = folderSettingsUsers.filter((u) => u !== btn.dataset.user);
      renderFolderUsersChips();
    });
  }
  folderUsersAdd.value = "";
}

export function openFolderSettings(folder) {
  folderSettingsPath = folder.path;
  folderSettingsFolder = folder;
  folderSettingsUsers = [...(folder.users || [])];
  folderSettingsStatus.textContent = "";
  const isSubmodule = folder.type === "submodule";
  const role = currentRoleForScope();
  // the server decides (main.py's PUT .../settings): the folder's owner, an admin, or anyone if it has no owner yet
  folderSettingsCanManage = !isSubmodule && (role === "admin" || !folder.owner || folder.owner === currentUser());

  fsIcon.textContent = isSubmodule ? "deployed_code" : "folder";
  fsName.textContent = folder.path.split("/").pop();
  fsPath.textContent = folder.path.includes("/") ? folder.path : "";
  fsType.textContent = isSubmodule ? "git repository" : "";
  fsType.hidden = !isSubmodule;
  fsOwner.innerHTML = folder.owner ? personChipHTML(folder.owner, "owner") : '<span class="muted">No owner yet — the first person to save these settings becomes the owner.</span>';

  const members = state.scopeConfig ? state.scopeConfig.members : {};
  const guests = Object.keys(members).filter((u) => members[u] === "guest").sort();
  fsReaders.innerHTML = guests.length ? guests.map((u) => personChipHTML(u, "guest")).join("") : '<span class="muted">No guests — everyone here can edit.</span>';

  folderSettingsNormal.hidden = isSubmodule || !folderSettingsCanManage;
  folderSettingsSubmodule.hidden = !isSubmodule;
  folderUsersAdd.hidden = !folderSettingsCanManage;
  // The toggle only exists inside the normal panel — turning it back OFF isn't offered once a folder is already a
  // submodule, that's what the Delete/Unlink button below is for instead.
  folderSubmoduleToggle.checked = false;
  folderSubmoduleToggle.disabled = false;
  folderSubmoduleRemote.value = folder.remote || "";
  folderSubmoduleRemoteSsh.value = folder.remote_ssh || "";
  folderSettingsSaveBtn.hidden = !folderSettingsCanManage; // nothing to save for a repository, or for someone who can't manage it
  folderDeleteBtn.textContent = isSubmodule ? "Unlink folder" : "Delete folder";
  folderRenameBtn.hidden = isSubmodule || !folderSettingsCanManage; // same who-may as Save — see main.py's _rename_folder
  renderFolderUsersChips();
  if (!folderSettingsDialog.open) folderSettingsDialog.showModal();
  if (document.activeElement && document.activeElement !== document.body) document.activeElement.blur(); // showModal() focuses the first field, which would pop the people list open
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  attachUserPicker(folderUsersAdd, {
    // guests can't write anywhere, so naming one here would mean nothing
    getCandidates: () => memberCandidates([
      ...folderSettingsUsers,
      ...(folderSettingsFolder && folderSettingsFolder.owner ? [folderSettingsFolder.owner] : []),
      ...Object.keys(state.scopeConfig ? state.scopeConfig.members : {}).filter((u) => state.scopeConfig.members[u] === "guest"),
    ]),
    onSelect: (candidate) => {
      folderSettingsUsers = [...folderSettingsUsers, candidate.id];
      renderFolderUsersChips();
    },
  });

  folderSettingsCloseBtn.addEventListener("click", () => folderSettingsDialog.close());
  closeOnBackdropClick(folderSettingsDialog);

  folderSettingsSaveBtn.addEventListener("click", async () => {
    folderSettingsStatus.textContent = "Saving…";
    const res = await fetch(`${foldersUrl()}/${folderSettingsPath}/settings`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ users: folderSettingsUsers }),
    });
    if (res.ok) {
      await loadNoteFolders();
      renderCurrentView();
      folderSettingsDialog.close();
    } else {
      folderSettingsStatus.textContent = (await res.json()).detail || "Could not save.";
    }
  });

  folderSubmoduleToggle.addEventListener("change", async () => {
    if (!folderSubmoduleToggle.checked) return; // see openFolderSettings — turning it off isn't a thing here
    const path = folderSettingsPath;
    if (!confirm(`Turn "${path.split("/").pop()}" into a git submodule? You need to own every note already in it, and this can't be undone from here (only unlinked afterward).`)) {
      folderSubmoduleToggle.checked = false;
      return;
    }
    folderSubmoduleToggle.disabled = true;
    folderSettingsStatus.textContent = "Creating the repo on Forgejo…";
    const res = await fetch(`${foldersUrl()}/${path}/submodule`, { method: "POST" });
    if (res.ok) {
      await loadNoteFolders();
      await loadItems();
      renderCurrentView();
      folderSettingsDialog.close();
    } else {
      folderSubmoduleToggle.checked = false;
      folderSubmoduleToggle.disabled = false;
      folderSettingsStatus.textContent = (await res.json()).detail || "Could not convert this folder.";
    }
  });

  folderRenameBtn.addEventListener("click", async () => {
    const oldPath = folderSettingsPath;
    const oldName = oldPath.split("/").pop();
    const newName = prompt("Rename folder to:", oldName);
    if (!newName || !newName.trim() || newName.trim() === oldName) return;
    folderSettingsStatus.textContent = "Renaming…";
    const res = await fetch(`${foldersUrl()}/${oldPath}/name`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: newName.trim() }),
    });
    if (!res.ok) {
      folderSettingsStatus.textContent = (await res.json()).detail || "Could not rename this folder.";
      return;
    }
    const folder = await res.json();
    if (state.currentNoteFolder === oldPath || state.currentNoteFolder.startsWith(`${oldPath}/`)) {
      state.currentNoteFolder = folder.path + state.currentNoteFolder.slice(oldPath.length);
    }
    await loadNoteFolders();
    await loadItems();
    renderCurrentView();
    openFolderSettings(folder); // refreshes the name/path shown; a dialog that's already open stays open
  });

  // Delete (normal folder) and Unlink (submodule folder) are the same server
  // call — DELETE .../folders/{path} — main.py's _delete_folder_or_unlink
  // decides which one it actually is; this button is the one place in the
  // UI that triggers it now (see index.html — folder rows themselves no
  // longer carry their own delete icon).
  folderDeleteBtn.addEventListener("click", async () => {
    const path = folderSettingsPath;
    const name = path.split("/").pop();
    const isSubmodule = !folderSettingsSubmodule.hidden;
    const prompt = isSubmodule
      ? `Unlink "${name}"? The repo stays on Forgejo — this only removes it from praxis.md.`
      : `Delete folder "${name}" and everything inside it? This can't be undone.`;
    if (!confirm(prompt)) return;
    const res = await fetch(`${foldersUrl()}/${path}`, { method: "DELETE" });
    if (res.ok) {
      if (state.currentNoteFolder === path || state.currentNoteFolder.startsWith(`${path}/`)) {
        state.currentNoteFolder = path.split("/").slice(0, -1).join("/");
      }
      await loadNoteFolders();
      await loadItems();
      folderSettingsDialog.close();
    } else {
      folderSettingsStatus.textContent = (await res.json()).detail || "Could not delete this folder.";
    }
  });
}
