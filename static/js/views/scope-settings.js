// views/scope-settings.js — scope settings: statuses, workflow, archive, delete, encryption, name

import { escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { displayNameFor, loadUserProfiles } from "../core/session.js";
import { showArchivedKey, showArchivedOn } from "../core/items.js";
import { loadPeople } from "../core/people.js";
import { showToast } from "../ui/toast.js";
import { avatarHTML } from "../ui/avatars.js";
import { mainTitle, refreshNavLists, selectHome } from "./nav.js";
import { renderEncryptionSection } from "./scope-encryption.js";
import { addMemberForm } from "./members.js";

const membersList = document.getElementById("members-list");
const scopeSettingsFields = document.getElementById("scope-settings-fields");
const scopeNameInput = document.getElementById("scope-name-input");
const scopeIconSelect = document.getElementById("scope-icon-select");
const scopeGroupInput = document.getElementById("scope-group-input");
const scopeGroupOptions = document.getElementById("scope-group-options");
const scopeViewFields = document.getElementById("scope-view-fields");
const scopeViewText = document.getElementById("scope-view-text");
const scopePinBtn = document.getElementById("scope-pin-btn");
const scopeHideBtn = document.getElementById("scope-hide-btn");
const scopeIconPreview = document.getElementById("scope-icon-preview");
const scopeNameSaveBtn = document.getElementById("scope-name-save");
export const scopeEncryptionFields = document.getElementById("scope-encryption-fields");
const scopeStatusesFields = document.getElementById("scope-statuses-fields");
const showArchivedToggle = document.getElementById("show-archived-toggle");
const statusEditor = document.getElementById("status-editor");
const statusEditorRows = document.getElementById("status-editor-rows");
const statusAddBtn = document.getElementById("status-add-btn");
const statusSaveBtn = document.getElementById("status-save-btn");
const scopeArchiveFields = document.getElementById("scope-archive-fields");
const archiveStatusText = document.getElementById("archive-status-text");
const archiveToggleBtn = document.getElementById("archive-toggle-btn");
const scopeDeleteFields = document.getElementById("scope-delete-fields");
const scopeDeleteText = document.getElementById("scope-delete-text");
const scopeDeleteForm = document.getElementById("scope-delete-form");
const scopeDeleteConfirm = document.getElementById("scope-delete-confirm");
const scopeDeleteBtn = document.getElementById("scope-delete-btn");

// A curated set, not a free-text icon name — keeps every project/note base
// icon in the same Material Symbols family as the rest of the app instead
// of risking a typo'd/nonexistent glyph name rendering as nothing.
const SCOPE_ICONS = [
  "folder", "menu_book", "science", "biotech", "psychology", "insights",
  "rocket_launch", "terminal", "dataset", "groups", "lightbulb", "public",
  "satellite_alt", "water_drop", "smart_toy", "memory", "functions",
  "timeline", "flag", "star", "eco", "hub",
];

// Members/Settings is shared between a project's own "Members" nav item
// and a note base's "Settings" (which also gets a name field — see
// scope-name-field) — same shape (a members dict of username -> role)
// either way now, just a different base URL and whether a name exists.
function scopeConfigUrl() {
  return state.scope.type === "project" ? `/api/projects/${state.scope.slug}/config` : `/api/knowledge-bases/${state.scope.slug}/config`;
}
export function scopeMembersUrl() {
  return state.scope.type === "project" ? `/api/projects/${state.scope.slug}/members` : `/api/knowledge-bases/${state.scope.slug}/members`;
}
function scopeArchiveUrl() {
  return state.scope.type === "project" ? `/api/projects/${state.scope.slug}/archive` : `/api/knowledge-bases/${state.scope.slug}/archive`;
}

const STATUS_PALETTE = ["#e4e1ff", "#e0e1f9", "#cfe8fb", "#fdedc4", "#ffd9e8", "#d3efdc"];
let statusDraft = [];
const statusKindLabel = document.getElementById("status-kind-label");
const statusKindSelect = document.getElementById("status-kind-select");
const scopeWorkflowFields = document.getElementById("scope-workflow-fields");
const researchWorkflowToggle = document.getElementById("research-workflow-toggle");

function renderStatusesSection(data, isAdmin) {
  showArchivedToggle.checked = showArchivedOn();
  statusEditor.hidden = !isAdmin;
  // a research project has one status list per board — the editor works on one at a time
  statusKindLabel.hidden = !data.research;
  if (!data.research) statusKindSelect.value = "task";
  if (!isAdmin) return;
  const list = data.research ? data.kinds[statusKindSelect.value] : data;
  statusDraft = list.statuses.map((name) => ({
    name,
    original: name,
    color: (data.status_colors || {})[name] || "#e4e1ff",
    archived: (list.archived_statuses || []).includes(name),
  }));
  renderStatusEditor();
}

function renderWorkflowSection(data, isAdmin) {
  scopeWorkflowFields.hidden = state.scope.type !== "project" || data.personal;
  researchWorkflowToggle.checked = !!data.research;
  researchWorkflowToggle.disabled = !isAdmin;
}

function renderStatusEditor() {
  statusEditorRows.innerHTML = "";
  statusDraft.forEach((entry, i) => {
    const row = document.createElement("div");
    row.className = "status-editor-row";

    const up = document.createElement("button");
    up.type = "button";
    up.className = "btn-icon";
    up.title = "Move up";
    up.setAttribute("aria-label", "Move up");
    up.innerHTML = '<span class="material-symbols-outlined" aria-hidden="true">arrow_upward</span>';
    up.disabled = i === 0;
    up.addEventListener("click", () => { [statusDraft[i - 1], statusDraft[i]] = [statusDraft[i], statusDraft[i - 1]]; renderStatusEditor(); });

    const down = document.createElement("button");
    down.type = "button";
    down.className = "btn-icon";
    down.title = "Move down";
    down.setAttribute("aria-label", "Move down");
    down.innerHTML = '<span class="material-symbols-outlined" aria-hidden="true">arrow_downward</span>';
    down.disabled = i === statusDraft.length - 1;
    down.addEventListener("click", () => { [statusDraft[i + 1], statusDraft[i]] = [statusDraft[i], statusDraft[i + 1]]; renderStatusEditor(); });

    const name = document.createElement("input");
    name.type = "text";
    name.value = entry.name;
    name.maxLength = 30;
    name.setAttribute("aria-label", "Status name");
    name.addEventListener("input", () => { entry.name = name.value; });

    const color = document.createElement("input");
    color.type = "color";
    color.value = entry.color;
    color.title = "Color";
    color.setAttribute("aria-label", "Status color");
    color.addEventListener("input", () => { entry.color = color.value; });

    const archivedLabel = document.createElement("label");
    archivedLabel.className = "status-archived-label";
    const archived = document.createElement("input");
    archived.type = "checkbox";
    archived.checked = entry.archived;
    archived.addEventListener("change", () => { entry.archived = archived.checked; });
    archivedLabel.append(archived, "Archived");

    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "btn-icon";
    remove.title = "Remove status";
    remove.setAttribute("aria-label", "Remove status");
    remove.innerHTML = '<span class="material-symbols-outlined" aria-hidden="true">delete</span>';
    remove.disabled = statusDraft.length === 1;
    remove.addEventListener("click", () => { statusDraft.splice(i, 1); renderStatusEditor(); });

    row.append(up, down, name, color, archivedLabel, remove);
    statusEditorRows.appendChild(row);
  });
}

export async function renderMembers() {
  membersList.innerHTML = "Loading…";
  const res = await fetch(scopeConfigUrl());
  if (!res.ok) {
    membersList.innerHTML = "Could not load members.";
    return;
  }
  const data = await res.json();
  state.scopeConfig = data; // keep the cached scope config (role, statuses) in sync
  membersList.innerHTML = "";
  const isAdmin = data.role === "admin";
  addMemberForm.hidden = !isAdmin;
  if (isAdmin) loadPeople(true); // fresh each time Settings opens; the picker shows "Loading…" until then
  // names/photos must be in before the rows below are drawn — otherwise
  // someone added since the page loaded shows up as a bare username
  await loadUserProfiles();

  // both a project and a note base have a name/icon now (see kb.yml/
  // project.yml's own `name`/`icon`) — only the members list's shape
  // differed enough to need its own branch, above
  scopeSettingsFields.hidden = !isAdmin;
  if (isAdmin) {
    scopeNameInput.value = data.name;
    scopeIconSelect.value = data.icon;
    scopeIconPreview.textContent = data.icon;
    scopeGroupInput.value = data.group || "";
    fillGroupOptions();
  }

  scopeStatusesFields.hidden = state.scope.type !== "project";
  if (state.scope.type === "project") {
    renderWorkflowSection(data, isAdmin);
    renderStatusesSection(data, isAdmin);
  } else {
    scopeWorkflowFields.hidden = true;
  }

  // encryption is projects-only (see vault.py) — a note base's settings
  // panel never shows this section at all
  if (state.scope.type === "project") {
    await renderEncryptionSection(isAdmin);
  } else {
    scopeEncryptionFields.hidden = true;
  }

  renderViewSection(data);
  renderArchiveSection(data, isAdmin);
  renderDeleteSection(data, isAdmin);

  const usernames = Object.keys(data.members);
  for (const username of usernames) {
    const role = data.members[username];
    const row = document.createElement("div");
    row.className = "member-row";
    const name = displayNameFor(username);
    row.innerHTML = avatarHTML(username) +
      `<span class="member-name">${escapeAttr(name)}${name !== username ? ` <span class="muted">${escapeAttr(username)}</span>` : ""}</span>` +
      `<span class="badge badge-status">${escapeAttr(role)}</span>`;

    if (isAdmin) {
      const roleSelect = document.createElement("select");
      roleSelect.innerHTML = ["admin", "editor", "guest"]
        .map((r) => `<option value="${r}"${r === role ? " selected" : ""}>${r}</option>`)
        .join("");
      roleSelect.addEventListener("change", async () => {
        const r = await fetch(scopeMembersUrl(), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ username, role: roleSelect.value }),
        });
        if (r.ok) {
          renderMembers();
          showToast(`${name} is now ${roleSelect.value}.`);
        } else {
          roleSelect.value = role;
          showToast((await r.json().catch(() => ({}))).detail || "Could not update role.", "error");
        }
      });
      row.appendChild(roleSelect);

      const removeBtn = document.createElement("button");
      removeBtn.textContent = "Remove";
      removeBtn.addEventListener("click", async () => {
        const r = await fetch(`${scopeMembersUrl()}/${encodeURIComponent(username)}`, { method: "DELETE" });
        if (r.ok) {
          renderMembers();
          showToast(`Removed ${name}.`);
        } else {
          showToast((await r.json().catch(() => ({}))).detail || "Could not remove member.", "error");
        }
      });
      row.appendChild(removeBtn);
    }

    membersList.appendChild(row);
  }
  if (!usernames.length) {
    const label = state.scope.type === "kb" ? "note base" : "project";
    membersList.innerHTML = data.open
      ? `<p>No members — this ${label} is open to anyone right now; adding a member closes it (see docs/design/schema.md#permissions).</p>`
      : `<p>No members.</p>`;
  }
}

// Archiving just moves this project/note base out of the sidebar's main
// list into "Archived" at the bottom (see renderArchivedNav) and drops its
// tasks from Home — nothing about access or content changes, and
// unarchiving is the same toggle in reverse. Personal projects skip this
// entirely (no gear/Settings entry ever points at one, so this code path
// is unreachable for them — see config.is_personal_project).
function renderArchiveSection(data, isAdmin) {
  scopeArchiveFields.hidden = !isAdmin;
  if (!isAdmin) return;
  const label = state.scope.type === "kb" ? "note base" : "project";
  if (data.archived) {
    archiveStatusText.textContent = `This ${label} is archived — hidden from the main sidebar and from Home.`;
    archiveToggleBtn.innerHTML = '<span class="material-symbols-outlined icon-inline" aria-hidden="true">unarchive</span> Unarchive this ' + label;
  } else {
    archiveStatusText.textContent = `Archiving moves this ${label} to "Archived" at the bottom of the sidebar and stops its tasks showing up in Home. Nothing is deleted, and it can be unarchived any time.`;
    archiveToggleBtn.innerHTML = '<span class="material-symbols-outlined icon-inline" aria-hidden="true">archive</span> Archive this ' + label;
  }
}

// Groups already in use, offered as suggestions so "PhD" and "phd" don't
// both end up in the sidebar.
async function fillGroupOptions() {
  const [p, k] = await Promise.all([fetch("/api/projects"), fetch("/api/knowledge-bases")]);
  const all = [...(p.ok ? await p.json() : []), ...(k.ok ? await k.json() : [])];
  const groups = [...new Set(all.map((e) => e.group).filter(Boolean))].sort((a, b) => a.localeCompare(b));
  scopeGroupOptions.innerHTML = groups.map((g) => `<option value="${escapeAttr(g)}"></option>`).join("");
}

// Pin / hide: this person's own sidebar and Home only (Phase 3). Open to
// every member, guests included; archived scopes already sit apart.
function renderViewSection(data) {
  scopeViewFields.hidden = !!data.archived || !!data.personal;
  if (scopeViewFields.hidden) return;
  const label = state.scope.type === "kb" ? "note base" : "project";
  scopeViewText.textContent = data.hidden
    ? `You hid this ${label}: it is under "Hidden" at the bottom of your sidebar and left out of your Home. Nobody else's view changes.`
    : data.pinned
      ? `Pinned: this ${label} is at the top of your sidebar. Only you see it pinned.`
      : `Pin it to keep it at the top of your sidebar, or hide it if you don't follow it. Only your own view changes.`;
  scopePinBtn.innerHTML = `<span class="material-symbols-outlined icon-inline" aria-hidden="true">keep</span> ${data.pinned ? "Unpin" : "Pin"}`;
  scopeHideBtn.innerHTML = `<span class="material-symbols-outlined icon-inline" aria-hidden="true">${data.hidden ? "visibility" : "visibility_off"}</span> ${data.hidden ? "Show again" : "Hide"}`;
}

async function setScopeView(change) {
  const kind = state.scope.type === "kb" ? "kb" : "project";
  const res = await fetch(`/api/me/scope-view/${kind}/${encodeURIComponent(state.scope.slug)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(change),
  });
  if (!res.ok) {
    showToast((await res.json().catch(() => ({}))).detail || "Could not update your sidebar.", "error");
    return;
  }
  Object.assign(state.scopeConfig, await res.json());
  renderViewSection(state.scopeConfig);
  await refreshNavLists();
}

// Deleting the whole project/note base — admin-only, confirmed by typing its
// name (the server checks the same thing). Everything inside goes in one
// commit; see main.py's _delete_project for what else is cleaned up.
function renderDeleteSection(data, isAdmin) {
  scopeDeleteFields.hidden = !isAdmin || !!data.personal;
  if (scopeDeleteFields.hidden) return;
  const label = state.scope.type === "kb" ? "note base" : "project";
  const what = state.scope.type === "kb" ? "every note, folder and attachment" : "every task, note, folder and attachment";
  scopeDeleteText.textContent = `Deleting removes this ${label} and ${what} in it for everyone. ` +
    "Only someone who administers the server can bring it back from the history" +
    (state.scope.type === "project" ? ", and not at all if the project is encrypted" : "") +
    `. Type its name, ${data.name}, to confirm.`;
  scopeDeleteConfirm.value = "";
  scopeDeleteConfirm.placeholder = data.name;
  scopeDeleteBtn.disabled = true;
  document.getElementById("scope-delete-label").textContent = `Delete this ${label}`;
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  scopeIconSelect.innerHTML = SCOPE_ICONS.map((i) => `<option value="${i}">${i.replace(/_/g, " ")}</option>`).join("");
  scopeIconSelect.addEventListener("change", () => {
    scopeIconPreview.textContent = scopeIconSelect.value;
  });

  statusKindSelect.addEventListener("change", () => renderStatusesSection(state.scopeConfig, true));

  researchWorkflowToggle.addEventListener("change", async () => {
    const research = researchWorkflowToggle.checked;
    const res = await fetch(`/api/projects/${state.scope.slug}/workflow`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ research }),
    });
    if (res.ok) {
      state.scopeConfig = await res.json();
      statusKindSelect.value = research ? "investigation" : "task";
      renderStatusesSection(state.scopeConfig, true);
      await refreshNavLists(); // the project's boards in the sidebar change
      showToast(research ? "Research workflow on." : "Research workflow off.");
    } else {
      researchWorkflowToggle.checked = !research;
      showToast((await res.json()).detail || "Could not change the workflow.", "error");
    }
  });

  statusAddBtn.addEventListener("click", () => {
    statusDraft.push({ name: "", original: null, color: STATUS_PALETTE[statusDraft.length % STATUS_PALETTE.length], archived: false });
    renderStatusEditor();
    const inputs = statusEditorRows.querySelectorAll('input[type="text"]');
    inputs[inputs.length - 1].focus();
  });

  statusSaveBtn.addEventListener("click", async () => {
    const res = await fetch(`/api/projects/${state.scope.slug}/statuses`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        kind: statusKindSelect.value,
        statuses: statusDraft.map((e) => ({ name: e.name, original: e.original, color: e.color, archived: e.archived })),
      }),
    });
    if (res.ok) {
      state.scopeConfig = await res.json();
      renderStatusesSection(state.scopeConfig, true);
      showToast("Statuses saved.");
    } else {
      showToast((await res.json()).detail || "Could not save statuses.", "error");
    }
  });

  showArchivedToggle.addEventListener("change", () => {
    try { localStorage.setItem(showArchivedKey(), showArchivedToggle.checked ? "1" : "0"); } catch (e) { /* preference just won't persist */ }
  });

  archiveToggleBtn.addEventListener("click", async () => {
    const res = await fetch(scopeArchiveUrl(), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ archived: !state.scopeConfig.archived }),
    });
    if (res.ok) {
      state.scopeConfig = await res.json();
      renderArchiveSection(state.scopeConfig, true);
      await refreshNavLists();
      showToast(state.scopeConfig.archived ? "Archived." : "Unarchived.");
    } else {
      showToast((await res.json()).detail || "Could not update archive status.", "error");
    }
  });

  scopeDeleteConfirm.addEventListener("input", () => {
    scopeDeleteBtn.disabled = scopeDeleteConfirm.value.trim() !== (state.scopeConfig?.name || "").trim();
  });

  scopeDeleteForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (scopeDeleteBtn.disabled) return;
    const base = state.scope.type === "project" ? `/api/projects/${state.scope.slug}` : `/api/knowledge-bases/${state.scope.slug}`;
    scopeDeleteBtn.disabled = true;
    const res = await fetch(base, {
      method: "DELETE",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ confirm: scopeDeleteConfirm.value }),
    });
    if (res.ok) {
      const name = state.scopeConfig.name;
      selectHome();
      await refreshNavLists();
      showToast(`Deleted ${name}.`);
    } else {
      scopeDeleteBtn.disabled = false;
      showToast((await res.json().catch(() => ({}))).detail || "Could not delete.", "error");
    }
  });

  scopePinBtn.addEventListener("click", () => setScopeView({ pinned: !state.scopeConfig.pinned }));
  scopeHideBtn.addEventListener("click", () => setScopeView({ hidden: !state.scopeConfig.hidden }));

  scopeNameSaveBtn.addEventListener("click", async () => {
    const name = scopeNameInput.value.trim();
    if (!name || !state.scope) return;
    const r = await fetch(scopeConfigUrl(), {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, icon: scopeIconSelect.value, group: scopeGroupInput.value.trim() }),
    });
    if (r.ok) {
      const updated = await r.json();
      state.scopeConfig.name = updated.name; // renderMembers() re-fetches anyway, but the page title below needs it now
      mainTitle.textContent = `${updated.name} — Settings`;
      await refreshNavLists(); // the new name (and icon) show up in the nav tree too
      renderMembers();
    } else {
      alert((await r.json()).detail || "Could not rename.");
    }
  });
}
