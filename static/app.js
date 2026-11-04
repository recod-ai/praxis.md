// --- shared DOM root + editor instance (declared first: referenced by
// applyTheme() below, which runs immediately — a `const` declared later in
// the file cannot be touched before its own line runs, even via `typeof`,
// so this order matters) ---

const root = document.documentElement;

// Every Markdown editing surface in the app (notes, tasks, repo notes,
// templates) is one of these — same CodeMirror setup, same theme switching —
// instead of each dialog bringing its own kind of text box.
const markdownEditors = [];

function cmThemeFor(theme) {
  return theme === "dark" ? "material-darker" : "default";
}

function createMarkdownEditor(textarea, options = {}) {
  const editor = CodeMirror.fromTextArea(textarea, {
    mode: "markdown",
    lineWrapping: true,
    theme: cmThemeFor(root.getAttribute("data-theme")),
    ...options,
  });
  markdownEditors.push(editor);
  return editor;
}

const editorDialog = document.getElementById("editor-dialog");
const editorEl = document.getElementById("editor");
const cm = createMarkdownEditor(editorEl, {
  placeholder: "Start writing here — Markdown, and $math$ works too.",
  // F04: measure the whole document so the editor can grow to its content
  // (short items no longer open at a fixed 88vh, half-empty) — see the
  // #editor-dialog[open] / .CodeMirror auto-height rules in style.css.
  viewportMargin: Infinity,
});

// --- theme ---

const themeToggle = document.getElementById("theme-toggle");

function applyTheme(theme) {
  root.setAttribute("data-theme", theme);
  themeToggle.innerHTML = theme === "dark"
    ? '<span class="material-symbols-outlined" aria-hidden="true">dark_mode</span> Dark'
    : '<span class="material-symbols-outlined" aria-hidden="true">light_mode</span> Light';
  themeToggle.setAttribute("aria-label", `Switch to ${theme === "dark" ? "light" : "dark"} theme`);
  for (const editor of markdownEditors) editor.setOption("theme", cmThemeFor(theme));
}

const systemDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
applyTheme(localStorage.getItem("praxis_theme") || (systemDark ? "dark" : "light"));

themeToggle.addEventListener("click", () => {
  const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
  localStorage.setItem("praxis_theme", next);
  applyTheme(next);
});

// --- sidebar collapse ---

const sidebar = document.getElementById("sidebar");

function toggleSidebar() {
  sidebar.classList.toggle("collapsed");
}

document.getElementById("hamburger").addEventListener("click", toggleSidebar);

// M3's Compact window size class (<600dp): the sidebar becomes an overlay
// (see the matching @media rule in style.css) rather than a permanent
// column, so it should start out of the way instead of covering most of a
// narrow viewport on first load
if (window.matchMedia("(max-width: 599px)").matches) sidebar.classList.add("collapsed");

// --- toast (for errors raised outside any modal dialog, e.g. drag-and-drop
// in the list/kanban views — a plain alert() there is jarring and blocks
// the tab; a dialog's own errors still use their inline status text) ---

const toastEl = document.getElementById("toast");
let toastTimer = null;

function showToast(message, type) {
  toastEl.textContent = message;
  toastEl.className = type === "error" ? "toast-error" : "";
  toastEl.hidden = false;
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastEl.hidden = true; }, 4000);
}

// --- project vault (encryption at rest, see vault.py) ---
//
// A locked project answers every request about its content with 423
// (see main.py's ProjectLocked handler), body {locked, slug, detail}. This
// wraps window.fetch itself, once, so no other call site in this file
// needs to know encryption exists: any fetch that comes back 423 prompts
// for that project's password inline (with a spinner while it unlocks),
// then transparently retries the exact same request. Concurrent 423s for
// the same project (e.g. tasks/notes/tags all loading at once when you
// open it) share one prompt instead of stacking dialogs.

const rawFetch = window.fetch.bind(window);

const unlockDialog = document.getElementById("unlock-dialog");
const unlockForm = document.getElementById("unlock-form");
const unlockDialogText = document.getElementById("unlock-dialog-text");
const unlockSecretInput = document.getElementById("unlock-secret-input");
const unlockStatus = document.getElementById("unlock-status");
const unlockSpinner = document.getElementById("unlock-spinner");
const unlockSubmitBtn = document.getElementById("unlock-submit");
const unlockCancelBtn = document.getElementById("unlock-cancel");

const pendingUnlocks = {}; // project slug -> in-flight Promise<boolean>

function unlockProject(slug) {
  if (!(slug in pendingUnlocks)) {
    pendingUnlocks[slug] = promptForUnlock(slug).finally(() => { delete pendingUnlocks[slug]; });
  }
  return pendingUnlocks[slug];
}

function promptForUnlock(slug) {
  return new Promise((resolve) => {
    unlockDialogText.textContent = `"${slug}" is locked — enter its password to open it.`;
    unlockSecretInput.value = "";
    unlockStatus.hidden = true;
    unlockSpinner.hidden = true;
    unlockSubmitBtn.disabled = false;
    unlockDialog.showModal();
    requestAnimationFrame(() => unlockSecretInput.focus());

    function cleanup(result) {
      unlockDialog.close();
      unlockForm.removeEventListener("submit", onSubmit);
      unlockCancelBtn.removeEventListener("click", onCancel);
      unlockDialog.removeEventListener("cancel", onCancel);
      resolve(result);
    }
    function onCancel(e) {
      if (e) e.preventDefault(); // we call .close() ourselves in cleanup, once the promise is settled
      cleanup(false);
    }
    async function onSubmit(e) {
      e.preventDefault();
      const secret = unlockSecretInput.value;
      if (!secret) return;
      unlockStatus.hidden = true;
      unlockSpinner.hidden = false;
      unlockSubmitBtn.disabled = true;
      try {
        const res = await rawFetch(`/api/projects/${encodeURIComponent(slug)}/unlock`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ secret }),
        });
        if (res.ok) {
          cleanup(true);
          return;
        }
        const body = await res.json().catch(() => ({}));
        unlockStatus.textContent = body.detail || "Could not unlock.";
      } catch {
        unlockStatus.textContent = "Network error — try again.";
      }
      unlockStatus.hidden = false;
      unlockSpinner.hidden = true;
      unlockSubmitBtn.disabled = false;
    }

    unlockForm.addEventListener("submit", onSubmit);
    unlockCancelBtn.addEventListener("click", onCancel);
    unlockDialog.addEventListener("cancel", onCancel);
  });
}

window.fetch = async function (input, init) {
  const res = await rawFetch(input, init);
  if (res.status !== 423) return res;
  let body;
  try {
    body = await res.clone().json();
  } catch {
    return res;
  }
  if (!body || !body.locked || !body.slug) return res;
  const unlocked = await unlockProject(body.slug);
  if (!unlocked) return res; // user cancelled — caller still sees the original 423
  return rawFetch(input, init); // retry once, now that it's open
};

// --- session / login (dropdown of known users, no password — see
// docs/design/schema.md#permissions for what this does and doesn't guarantee) ---

const loginDialog = document.getElementById("login-dialog");
const loginSelect = document.getElementById("login-select");
const loginKnownUsers = document.getElementById("login-known-users");
const loginSelectLabel = document.getElementById("login-select-label");
const loginSubmitBtn = document.getElementById("login-submit");
const loginOidcBtn = document.getElementById("login-oidc-btn");
const loginError = document.getElementById("login-error");
const currentUserLabel = document.getElementById("current-user-label");
const currentUserAvatar = document.getElementById("current-user-avatar");

let sessionUser = null;
let userProfiles = {}; // username -> {username, full_name, photo} — see loadUserProfiles
let authMode = "dev"; // "dev" (dropdown, no password) or "oidc" (real OAuth2/OIDC) — see /api/auth/config
let metroonProfileUrl = null; // set alongside authMode — see loadAuthConfig

// Fetched once up front (checkSession, below) rather than only inside
// showLoginScreen — a resumed session skips that path entirely, but the
// profile dialog still needs to know authMode/metroonProfileUrl even then.
async function loadAuthConfig() {
  const res = await fetch("/api/auth/config");
  if (!res.ok) return;
  const data = await res.json();
  authMode = data.mode;
  metroonProfileUrl = data.metroon_profile_url || null;
}

function currentUser() {
  return sessionUser || "";
}

// full_name if the user has set one (see the profile dialog below), else
// just the bare username — used anywhere a person's name is displayed
function displayNameFor(username) {
  const profile = userProfiles[username];
  return (profile && profile.full_name) || username;
}

async function loadUserProfiles() {
  const res = await fetch("/api/users");
  const users = res.ok ? await res.json() : [];
  userProfiles = {};
  for (const u of users) userProfiles[u.username] = u;
  return users;
}

loginDialog.addEventListener("cancel", (e) => e.preventDefault()); // mandatory gate, no Escape-to-dismiss

// A failed /auth/oidc/callback redirects here with ?auth_error=... (see
// main.py) rather than rendering its own error page, so the message shows
// up in the same login dialog the user was already looking at.
const authErrorFromUrl = new URLSearchParams(location.search).get("auth_error");
if (authErrorFromUrl) {
  history.replaceState(null, "", location.pathname); // don't keep re-showing it on refresh
}

async function showLoginScreen() {
  if (authMode === "oidc") {
    loginSelectLabel.hidden = true;
    loginSubmitBtn.hidden = true;
    loginOidcBtn.hidden = false;
  } else {
    loginSelectLabel.hidden = false;
    loginSubmitBtn.hidden = false;
    loginOidcBtn.hidden = true;
    const users = await loadUserProfiles();
    loginSelect.value = "";
    // a free-typed username, not a strict picklist — with no members
    // configured anywhere yet (the shipped workspace's starting state,
    // see docs/design/schema.md#permissions), list_known_users() is empty
    // and a <select> would have nothing to offer at all; known usernames
    // still show up as autocomplete suggestions via this <datalist>
    loginKnownUsers.innerHTML = users
      .map((u) => `<option value="${u.username}">${u.full_name ? `${u.full_name} (${u.username})` : ""}</option>`)
      .join("");
  }

  if (authErrorFromUrl) {
    loginError.textContent = authErrorFromUrl;
    loginError.hidden = false;
  }
  loginDialog.showModal();
}

document.getElementById("login-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const username = loginSelect.value;
  if (!username) return;
  const res = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ username }),
  });
  if (res.ok) {
    sessionUser = username;
    loginDialog.close();
    onLoggedIn();
  }
});

document.getElementById("logout-btn").addEventListener("click", async () => {
  await fetch("/api/logout", { method: "POST" });
  location.reload();
});

async function onLoggedIn() {
  await loadUserProfiles(); // showLoginScreen already loaded these once, but a resumed session (checkSession) skips that path
  currentUserLabel.textContent = displayNameFor(sessionUser);
  currentUserAvatar.innerHTML = avatarHTML(sessionUser);
  loadNav();
  refreshHomeState();
}

async function checkSession() {
  await loadAuthConfig();
  const res = await fetch("/api/session");
  const data = await res.json();
  if (data.user) {
    sessionUser = data.user;
    onLoggedIn();
  } else {
    await showLoginScreen();
  }
}

// --- profile dialog: full name + photo, for now just a data: URI kept
// small client-side (photos aren't stored as separate files) ---

const profileDialog = document.getElementById("profile-dialog");
const profileFullName = document.getElementById("profile-full-name");
const profilePhotoInput = document.getElementById("profile-photo-input");
const profilePhotoPreview = document.getElementById("profile-photo-preview");
const profileRemovePhotoBtn = document.getElementById("profile-remove-photo");
const profileEditableFields = document.getElementById("profile-editable-fields");
const profileMetroonNote = document.getElementById("profile-metroon-note");
const profileMetroonLink = document.getElementById("profile-metroon-link");
const profileSaveBtn = document.getElementById("profile-save-btn");
const MAX_PHOTO_BYTES = 2 * 1024 * 1024; // keeps each user's profile .yml small

let pendingPhotoDataUri = null; // full-replace, like the header form: preloaded with the current value, resent as-is unless changed

function renderPhotoPreview() {
  profilePhotoPreview.innerHTML = pendingPhotoDataUri ? `<img src="${pendingPhotoDataUri}" alt="" />` : "";
  profileRemovePhotoBtn.hidden = !pendingPhotoDataUri;
}

document.getElementById("edit-profile-btn").addEventListener("click", () => {
  // In oidc mode, name/photo are only editable in metroon (see
  // docs/METROON.md) — swap the editable fields for a link there instead
  // of pretending a local edit would stick (metroon's own push is what
  // actually updates userProfiles, via /api/internal/profile-sync).
  const managedByMetroon = authMode === "oidc" && metroonProfileUrl;
  profileEditableFields.hidden = managedByMetroon;
  profileMetroonNote.hidden = !managedByMetroon;
  profileSaveBtn.hidden = managedByMetroon;
  if (managedByMetroon) {
    profileMetroonLink.href = metroonProfileUrl;
  } else {
    const profile = userProfiles[currentUser()] || {};
    profileFullName.value = profile.full_name || "";
    pendingPhotoDataUri = profile.photo || null;
    profilePhotoInput.value = "";
    renderPhotoPreview();
  }
  profileDialog.showModal();
});

profilePhotoInput.addEventListener("change", () => {
  const file = profilePhotoInput.files[0];
  if (!file) return;
  if (file.size > MAX_PHOTO_BYTES) {
    alert("Please choose an image under 2MB.");
    profilePhotoInput.value = "";
    return;
  }
  const reader = new FileReader();
  reader.onload = () => {
    pendingPhotoDataUri = reader.result;
    renderPhotoPreview();
  };
  reader.readAsDataURL(file);
});

profileRemovePhotoBtn.addEventListener("click", () => {
  pendingPhotoDataUri = null;
  profilePhotoInput.value = "";
  renderPhotoPreview();
});

document.getElementById("profile-cancel").addEventListener("click", () => profileDialog.close());
closeOnBackdropClick(profileDialog); // function declaration — hoisted, safe to call ahead of its own definition further down

document.getElementById("profile-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const res = await fetch("/api/users/me/profile", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ full_name: profileFullName.value.trim() || null, photo: pendingPhotoDataUri }),
  });
  if (res.ok) {
    profileDialog.close();
    await loadUserProfiles();
    currentUserLabel.textContent = displayNameFor(sessionUser);
    currentUserAvatar.innerHTML = avatarHTML(sessionUser);
    renderCurrentView(); // refresh any avatars/names already on screen
  } else {
    alert((await res.json()).detail || "Could not save profile.");
  }
});

// --- shared state ---

const navHome = document.getElementById("nav-home");
const navProjects = document.getElementById("nav-projects");
const navKbs = document.getElementById("nav-kbs");
const newProjectBtn = document.getElementById("new-project-btn");
const newKbBtn = document.getElementById("new-kb-btn");
const viewToggle = document.getElementById("view-toggle");
const homeFilter = document.getElementById("home-filter");
const newBtn = document.getElementById("new-btn");
const mainTitle = document.getElementById("main-title");
const homeView = document.getElementById("home-view");
const listView = document.getElementById("list-view");
const kanbanView = document.getElementById("kanban-view");
const notesListView = document.getElementById("notes-list-view");
const notesGridView = document.getElementById("notes-grid-view");
const notesViewToggle = document.getElementById("notes-view-toggle");
const newMenuWrap = document.getElementById("new-menu-wrap");
const newMenu = document.getElementById("new-menu");
const newNoteMenuItem = document.getElementById("new-note-menu-item");
const newFolderBtn = document.getElementById("new-folder-btn");
const uploadAttachmentBtn = document.getElementById("upload-attachment-btn");
const attachmentFileInput = document.getElementById("attachment-file-input");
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
const attachmentViewerDialog = document.getElementById("attachment-viewer-dialog");
const attachmentViewerBody = document.getElementById("attachment-viewer-body");
const attachmentViewerCloseBtn = document.getElementById("attachment-viewer-close");
const membersView = document.getElementById("members-view");
const membersList = document.getElementById("members-list");
const scopeSettingsFields = document.getElementById("scope-settings-fields");
const scopeNameInput = document.getElementById("scope-name-input");
const scopeIconSelect = document.getElementById("scope-icon-select");
const scopeIconPreview = document.getElementById("scope-icon-preview");
const scopeNameSaveBtn = document.getElementById("scope-name-save");
const scopeEncryptionFields = document.getElementById("scope-encryption-fields");
const scopeStatusesFields = document.getElementById("scope-statuses-fields");
const showArchivedToggle = document.getElementById("show-archived-toggle");
const statusEditor = document.getElementById("status-editor");
const statusEditorRows = document.getElementById("status-editor-rows");
const statusAddBtn = document.getElementById("status-add-btn");
const statusSaveBtn = document.getElementById("status-save-btn");
const encryptionStatusText = document.getElementById("encryption-status-text");
const encryptProjectBtn = document.getElementById("encrypt-project-btn");
const lockProjectBtn = document.getElementById("lock-project-btn");
const vaultSecretDialog = document.getElementById("vault-secret-dialog");
const vaultSecretProjectName = document.getElementById("vault-secret-project-name");
const vaultSecretValue = document.getElementById("vault-secret-value");
const scopeArchiveFields = document.getElementById("scope-archive-fields");
const archiveStatusText = document.getElementById("archive-status-text");
const archiveToggleBtn = document.getElementById("archive-toggle-btn");
const scopeDeleteFields = document.getElementById("scope-delete-fields");
const scopeDeleteText = document.getElementById("scope-delete-text");
const scopeDeleteForm = document.getElementById("scope-delete-form");
const scopeDeleteConfirm = document.getElementById("scope-delete-confirm");
const scopeDeleteBtn = document.getElementById("scope-delete-btn");
const navArchivedSection = document.getElementById("nav-archived-section");
const navArchived = document.getElementById("nav-archived");

// A curated set, not a free-text icon name — keeps every project/note base
// icon in the same Material Symbols family as the rest of the app instead
// of risking a typo'd/nonexistent glyph name rendering as nothing.
const SCOPE_ICONS = [
  "folder", "menu_book", "science", "biotech", "psychology", "insights",
  "rocket_launch", "terminal", "dataset", "groups", "lightbulb", "public",
  "satellite_alt", "water_drop", "smart_toy", "memory", "functions",
  "timeline", "flag", "star", "eco", "hub",
];
scopeIconSelect.innerHTML = SCOPE_ICONS.map((i) => `<option value="${i}">${i.replace(/_/g, " ")}</option>`).join("");
scopeIconSelect.addEventListener("change", () => {
  scopeIconPreview.textContent = scopeIconSelect.value;
});

// a project's task boards, by nav entry — only a research project has more than "tasks"
const BOARD_KINDS = { investigations: "investigation", tasks: "task", artifacts: "artifact" };
const BOARD_LABELS = { investigations: "Investigations", tasks: "Tasks", artifacts: "Artifacts" };
const KIND_LABELS = { investigation: "investigation", task: "task", artifact: "artifact" };
const ARTIFACT_LABELS = { paper: "Paper", patent: "Patent / IP", release: "Software release" };

let scope = null; // { type: "project" | "kb", slug: string } — null while on Home
let contentFilter = null; // "investigations" | "tasks" | "artifacts" | "knowledge" — which sub-section of the scope we're viewing
let activeNav = "home"; // "home" | "project-tasks:<slug>" | "project-knowledge:<slug>" | "kb-knowledge:<slug>" | "kb-settings:<slug>"
let itemsCache = [];
let currentId = null;
// While the editor dialog holds a note of a submodule's git repo instead of a
// praxis.md item: {path (inside the repo), hidden (controls to restore)}. See openRepoFile.
// Either way the editing itself (autosave, merge, conflicts) is the same — see saveCurrentDoc.
let repoFile = null;
let currentVersion = null; // the open document's blob version last seen from the server — sent back on save so a concurrent edit can be merged instead of overwritten, see saveCurrentDoc
let docDirty = false; // the editor holds edits the server hasn't accepted yet
let currentPermissions = null; // the open item's server-computed permissions (see _get_item) — used by the history panel's Restore button
let currentView = "home"; // "home" | "list" | "kanban" | "notes-list" | "notes-grid" | "members"
let homeBucket = null; // "now" | "today" | "this_week" | "others" | "requests" | "to_close" — Home tab; null until the first Home render picks a default (Now if it has anything, else Today)
let nowData = { items: [], soft_limit: 3, hard_limit: 20 }; // private focus list, see app/state_db.py
let requestsData = { received: [], sent: [], attention: 0 }; // status-change requests, visible only to owner and requester
let toCloseData = []; // investigations whose tasks are all done — see /api/me/to-close
let scopeConfig = null; // { statuses, members, role } for the current project scope — null for kb/home
let currentNoteFolder = ""; // relative path under notes root; "" = root — see selectScope/selectHome
let notesFoldersCache = []; // every folder in the current scope, flat — {path, owner, type, users, remote} (see loadNoteFolders)
let notesAttachmentsCache = []; // attachments in currentNoteFolder only, not recursive (see loadNoteAttachments)

function itemsBaseUrl() {
  if (!scope) return null;
  return scope.type === "project"
    ? `/api/projects/${scope.slug}/items`
    : `/api/knowledge-bases/${scope.slug}/items`;
}

function foldersUrl() {
  if (!scope) return null;
  return scope.type === "project" ? `/api/projects/${scope.slug}/folders` : `/api/knowledge-bases/${scope.slug}/folders`;
}

// standalone note bases hold nothing but notes; a project's own "Notes" tab
// is contentFilter === "knowledge" — either way, folders/list-grid apply
function isNotesContext() {
  return !!scope && (scope.type === "kb" || contentFilter === "knowledge");
}

async function loadNoteFolders() {
  const res = await fetch(foldersUrl());
  notesFoldersCache = res.ok ? await res.json() : [];
}

// note bases now have real members/roles too (see kb_config in main.py),
// fetched into scopeConfig the same way a project's are — the "editor"
// fallback only covers the brief window before that fetch resolves, not a
// standing policy anymore
function currentRoleForScope() {
  if (!scope) return "guest";
  if (scopeConfig) return scopeConfig.role;
  return scope.type === "kb" ? "editor" : "guest";
}

// --- editor dialog (CodeMirror + math/markdown preview) ---

const editorPane = document.getElementById("editor-pane");
// the blank part of the pane below the last line is part of the editor too
editorPane.addEventListener("mousedown", (e) => {
  if (e.target.closest(".CodeMirror-lines, .CodeMirror-gutters, .CodeMirror-scrollbar-filler, .CodeMirror-vscrollbar, .CodeMirror-hscrollbar")) return;
  e.preventDefault();
  cm.focus();
  cm.setCursor(cm.lastLine(), cm.getLine(cm.lastLine()).length);
});
const preview = document.getElementById("preview");
const metaSummary = document.getElementById("meta-summary");
const saveStatus = document.getElementById("save-status");
const transferOwnerBtn = document.getElementById("transfer-owner-btn");
const renameFileBtn = document.getElementById("rename-file-btn");
const deleteItemBtn = document.getElementById("delete-item-btn");
const attachNoteBtn = document.getElementById("attach-note-btn");
const attachFileBtn = document.getElementById("attach-file-btn");
const saveBtn = document.getElementById("save-btn");
const historyBtn = document.getElementById("history-btn");
const historyDialog = document.getElementById("history-dialog");
const historyList = document.getElementById("history-list");
const historyStatus = document.getElementById("history-status");
const historyCloseBtn = document.getElementById("history-close");

// An image's width, Obsidian-style, at the end of its alt text: ![plot|400](…)
// is 400px wide, ![plot|50%](…) half the column. Without it an image is as
// wide as it is, never wider than the column (see #preview img in style.css).
const IMAGE_WIDTH_RE = /^(.*?)\s*\|\s*(\d{1,4}%?)\s*$/;
marked.use({
  renderer: {
    image(href, title, text) {
      const m = IMAGE_WIDTH_RE.exec(text || "");
      if (!m || href == null) return false; // marked's own <img>
      const titleAttr = title ? ` title="${title}"` : "";
      return `<img src="${href}" alt="${m[1]}" width="${m[2]}"${titleAttr}>`;
    },
  },
});

function renderMarkdownWithMath(source, sanitize) {
  const mathBlocks = [];
  const stash = (expr, displayMode) => {
    mathBlocks.push({ expr, displayMode });
    return `@@MATH${mathBlocks.length - 1}@@`;
  };
  let text = source.replace(/\$\$([\s\S]+?)\$\$/g, (_, expr) => stash(expr, true));
  text = text.replace(/\$([^$\n]+?)\$/g, (_, expr) => stash(expr, false));

  let html = marked.parse(text);
  // notes are written by the user in the editor; a file that came from a git
  // repo (anyone with push access) is untrusted, so it's cleaned before the
  // math — whose output we generate ourselves — goes in
  if (sanitize) html = sanitize(html);

  html = html.replace(/@@MATH(\d+)@@/g, (_, idx) => {
    const { expr, displayMode } = mathBlocks[Number(idx)];
    try {
      return katex.renderToString(expr, { displayMode, throwOnError: false });
    } catch (e) {
      return `<code>${expr}</code>`;
    }
  });
  return html;
}

// [[item-id]] in the body renders as a clickable link to that item — a
// citation you can navigate, not just a plain-text id (see the "insert
// reference" picker below for adding one without typing/remembering the id)
function linkifyReferences(html) {
  return html.replace(/\[\[([\w-]+)\]\]/g, (whole, id) => {
    const item = itemsCache.find((i) => i.id === id);
    if (!item) return `<span class="ref-broken" title="No item with this id in the current view">${whole}</span>`;
    return `<a href="javascript:void(0)" class="ref-link" data-ref-id="${id}">${item.title || id}</a>`;
  });
}

function renderPreview() {
  if (repoFile) {
    // a file from a git repo: sanitized (anyone with push access wrote it), and its relative images/links resolve inside the repo
    const dir = repoFile.path.includes("/") ? repoFile.path.slice(0, repoFile.path.lastIndexOf("/")) : "";
    preview.innerHTML = renderMarkdownWithMath(cm.getValue() || "", (html) => sanitizeRepoHtml(html, dir));
    return;
  }
  preview.innerHTML = linkifyReferences(renderMarkdownWithMath(cm.getValue() || ""));
}

// An attachment's serving URL embedded/linked in a note's body (see the
// insert-attachment picker below, which is what actually writes these) —
// pulled back out of the URL so a click can open the same in-app viewer
// the folder browser uses, instead of navigating/downloading.
function parseAttachmentUrl(url) {
  try {
    const u = new URL(url, window.location.origin);
    const m = u.pathname.match(/\/attachments\/([^/]+)$/);
    if (!m) return null;
    return { filename: decodeURIComponent(m[1]), folder: u.searchParams.get("folder") || "" };
  } catch {
    return null;
  }
}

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

// --- attach-a-note picker: search itemsCache by title/id, inserting
// [[id]] at the cursor instead of asking you to type/remember one. Notes
// only — attaching/citing another *task* goes through Main task/Subtasks
// instead (see renderParentControl), not through an inline reference. ---

const refPickerDialog = document.getElementById("ref-picker-dialog");
const refPickerSearch = document.getElementById("ref-picker-search");
const refPickerList = document.getElementById("ref-picker-list");

function renderRefPickerList(filterText) {
  if (repoFile) return renderRepoPickerList("note", filterText);
  const q = (filterText || "").trim().toLowerCase();
  const matches = itemsCache.filter((i) => {
    if (i.type !== "knowledge" || i.id === currentId) return false;
    if (!q) return true;
    return (i.title || "").toLowerCase().includes(q) || i.id.toLowerCase().includes(q);
  });
  refPickerList.innerHTML = "";
  for (const item of matches.slice(0, 50)) {
    const row = document.createElement("div");
    row.className = "ref-picker-row";
    row.innerHTML = `<span>${item.title || item.id}</span><span class="ref-picker-id">${item.id}</span>`;
    row.addEventListener("click", () => {
      cm.replaceSelection(`[[${item.id}]]`);
      refPickerDialog.close();
      cm.focus();
    });
    refPickerList.appendChild(row);
  }
  if (!matches.length) refPickerList.innerHTML = '<span class="header-empty-hint">No matching notes.</span>';
}

attachNoteBtn.addEventListener("click", () => {
  refPickerMode = "note";
  refPickerSearch.value = "";
  renderRefPickerList("");
  refPickerDialog.showModal();
  refPickerSearch.focus();
});
refPickerSearch.addEventListener("input", () => {
  if (refPickerMode === "attachment") renderAttachmentPickerList(refPickerSearch.value);
  else renderRefPickerList(refPickerSearch.value);
});
closeOnBackdropClick(refPickerDialog);

// --- insert-attachment picker: same dialog/list as the note picker above,
// switched to a different mode — lists the current item's own folder's
// attachments instead of notes, and inserts markdown (an embedded image,
// or a plain link for a PDF) instead of a [[id]] reference. Real markdown,
// no new syntax: marked.parse (renderMarkdownWithMath) already turns
// ![]()/[]() into a real <img>/<a>, and the preview click handler above
// intercepts a click on either to open the same in-app viewer instead of
// navigating away. ---

let refPickerMode = "note"; // "note" | "attachment" — which list refPickerSearch's input drives right now

async function renderAttachmentPickerList(filterText) {
  if (repoFile) return renderRepoPickerList("attachment", filterText);
  const item = itemsCache.find((i) => i.id === currentId);
  const folder = item ? item.folder || "" : "";
  const res = await fetch(`${attachmentsBaseUrl()}?folder=${encodeURIComponent(folder)}`);
  const attachments = res.ok ? await res.json() : [];
  const q = (filterText || "").trim().toLowerCase();
  const matches = attachments.filter((a) => !q || a.filename.toLowerCase().includes(q));
  refPickerList.innerHTML = "";
  for (const att of matches) {
    const row = document.createElement("div");
    row.className = "ref-picker-row";
    row.innerHTML = `<span>${att.filename}</span>`;
    row.addEventListener("click", () => {
      const url = attachmentUrl(att);
      const isImage = attachmentIconFor(att.filename) !== "picture_as_pdf";
      cm.replaceSelection(isImage ? `![${att.filename}](${url})` : `[${att.filename}](${url})`);
      refPickerDialog.close();
      cm.focus();
    });
    refPickerList.appendChild(row);
  }
  if (!matches.length) refPickerList.innerHTML = '<span class="header-empty-hint">No attachments in this note’s folder.</span>';
}

attachFileBtn.addEventListener("click", () => {
  refPickerMode = "attachment";
  refPickerSearch.value = "";
  renderAttachmentPickerList("");
  refPickerDialog.showModal();
  refPickerSearch.focus();
});

// --- autosave: debounced, with a hard cap so continuous typing still
// flushes periodically, and an immediate flush when the editor closes ---

const AUTOSAVE_DELAY = 1500; // quiet period after the last keystroke
const AUTOSAVE_MAX_WAIT = 8000; // upper bound even if typing never pauses

let autosaveTimer = null;
let autosavePendingSince = null;

function scheduleAutosave() {
  const now = Date.now();
  if (!autosavePendingSince) autosavePendingSince = now;
  if (autosaveTimer) clearTimeout(autosaveTimer);
  const wait = Math.min(AUTOSAVE_DELAY, Math.max(0, AUTOSAVE_MAX_WAIT - (now - autosavePendingSince)));
  autosaveTimer = setTimeout(saveCurrentDoc, wait);
}

function cancelPendingAutosave() {
  if (autosaveTimer) clearTimeout(autosaveTimer);
  autosaveTimer = null;
  autosavePendingSince = null;
}

let saveInFlight = false;

// Where the open document is saved: a praxis.md item, or a note of a
// submodule's repo (a commit there). Both answer the same way — {version,
// merged, body} on success, 409 {conflict, version, merged_body} on
// overlapping edits — so everything after the request is shared.
function docSaveRequest(text) {
  if (repoFile) {
    return { url: submoduleFileBase(), body: { path: `${activeSubmodule}/${repoFile.path}`, content: text, base: currentVersion } };
  }
  return { url: `${itemsBaseUrl()}/${currentId}`, body: { body: text, base_version: currentVersion } };
}

function hasConflictMarkers(text) {
  return /^<<<<<<< /m.test(text) && /^>>>>>>> /m.test(text);
}

// A merge replaces the text under the cursor — keep the cursor and scroll where they were, instead of jumping to the top.
function setEditorTextKeepingPlace(text) {
  const cursor = cm.getCursor();
  const scroll = cm.getScrollInfo();
  cm.setValue(text);
  cm.setCursor(cursor);
  cm.scrollTo(scroll.left, scroll.top);
}

async function saveCurrentDoc() {
  cancelPendingAutosave();
  const doc = repoFile || currentId;
  if (!doc) return;
  if (saveInFlight) {
    // still typing while the previous autosave is in transit — don't fire a
    // second overlapping PUT (could apply out of order); try again shortly
    scheduleAutosave();
    return;
  }
  const sent = cm.getValue();
  // never save a half-resolved merge — saving resumes once the markers are gone
  if (hasConflictMarkers(sent)) return;
  saveInFlight = true;
  saveStatus.style.color = "var(--on-surface-variant)";
  saveStatus.textContent = "Saving…";
  const { url, body } = docSaveRequest(sent);
  try {
    const res = await fetch(url, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if ((repoFile || currentId) !== doc) return; // the dialog moved on to another document meanwhile
    if (res.ok) {
      const result = await res.json();
      currentVersion = result.version;
      if (result.merged) {
        // someone else saved this note while we were editing — git merged
        // the two edits automatically (no overlapping lines), so the
        // editor's content is replaced with the merged result rather than
        // silently diverging from what's now on disk
        setEditorTextKeepingPlace(result.body);
        docDirty = false;
        saveStatus.style.color = "var(--on-surface-variant)";
        showEditorBanner("Merged automatically with another edit made at the same time.", "info", [
          { label: "Dismiss", onClick: hideEditorBanner },
        ]);
      } else {
        docDirty = cm.getValue() !== sent; // typed more while it was saving → the next autosave takes it
        if (docDirty) scheduleAutosave();
        else hideEditorBanner();
        saveStatus.style.color = "var(--success)";
      }
      saveStatus.textContent = "Saved.";
      if (!repoFile) await loadItems();
    } else {
      const detail = (await res.json().catch(() => ({}))).detail;
      if (res.status === 409 && detail && detail.conflict) {
        // a real conflict: two overlapping edits — drop git's own conflict
        // markers into the editor for the user to resolve by hand, same as
        // resolving a merge conflict on the command line
        currentVersion = detail.version;
        setEditorTextKeepingPlace(detail.merged_body || detail.current_body || cm.getValue());
        docDirty = false;
        saveStatus.textContent = "";
        showEditorBanner(detail.reason || "Someone else edited this note at the same time.", "error", [
          { label: "Dismiss", onClick: hideEditorBanner },
        ]);
      } else {
        saveStatus.style.color = "var(--danger)";
        saveStatus.textContent = (detail && detail.reason) || (typeof detail === "string" && detail) || "Error while saving.";
        docDirty = true;
      }
    }
  } catch {
    saveStatus.style.color = "var(--danger)";
    saveStatus.textContent = "Could not reach the server — will retry.";
    scheduleAutosave();
  } finally {
    saveInFlight = false;
  }
}

// a pending autosave is flushed on close; only an edit that failed to save (or an unresolved merge) is worth asking about
function docNeedsConfirm() {
  return docDirty && (!autosaveTimer || hasConflictMarkers(cm.getValue()));
}

// Before the editor drops the open document (close, or another one opens):
// flush what's pending, and ask before discarding what couldn't be saved.
async function readyToLeaveDoc() {
  if (!editorDialog.open) return true; // already left — closing flushed it (see the "close" handler below)
  if (autosaveTimer) await saveCurrentDoc();
  return !docNeedsConfirm() || confirm("Your last changes to this note weren't saved. Discard them?");
}

// close via the × button, backdrop click, or Escape all end up here — flush
// whatever's still pending instead of silently dropping the last few
// keystrokes before the debounce would've fired
editorDialog.addEventListener("close", () => {
  if (autosaveTimer) saveCurrentDoc();
  stopPresence();
  leaveRepoFileMode();
});
// Escape would drop unsaved edits without asking
editorDialog.addEventListener("cancel", (e) => {
  if (docNeedsConfirm() && !confirm("Your last changes to this note weren't saved. Discard them?")) e.preventDefault();
});

// --- real-time: presence + live updates (SSE) ---
// One EventSource per open scope (project or note base) — every client
// looking at that scope's items gets pushed an event on every save, so
// lists refresh and the open item (if any) can offer a reload instead of
// the old status quo of only ever finding out on the next manual refresh.

const presenceIndicator = document.getElementById("presence-indicator");
const editorBanner = document.getElementById("editor-banner");
const editorBannerText = document.getElementById("editor-banner-text");
const editorBannerActions = document.getElementById("editor-banner-actions");

let scopeEventSource = null;
let presenceTimer = null;
let presenceItemId = null;

function scopeEventsUrl() {
  if (!scope) return null;
  return scope.type === "project" ? `/api/projects/${scope.slug}/events` : `/api/knowledge-bases/${scope.slug}/events`;
}

function connectScopeEvents() {
  disconnectScopeEvents();
  const url = scopeEventsUrl();
  if (!url) return;
  scopeEventSource = new EventSource(url);
  scopeEventSource.onmessage = (ev) => {
    let data;
    try {
      data = JSON.parse(ev.data);
    } catch {
      return; // a keep-alive comment line, or something unparseable — ignore either way
    }
    if (data.type === "item_changed") {
      if (data.by === currentUser()) return; // our own save — already handled by saveCurrentDoc's own response
      loadItems();
      if (data.id && data.id === currentId) showRemoteUpdateBanner();
    } else if (data.type === "scope_deleted") {
      if (data.by === currentUser()) return; // our own delete — already back on Home
      const name = scopeConfig?.name || "This project";
      editorDialog.close();
      selectHome();
      refreshNavLists();
      showToast(`${name} was deleted by ${data.by}.`, "error");
    } else if (data.type === "presence" && data.item_id === currentId) {
      renderPresence(data.users.filter((u) => u !== currentUser()));
    }
  };
}

function disconnectScopeEvents() {
  if (scopeEventSource) {
    scopeEventSource.close();
    scopeEventSource = null;
  }
}

function startPresence(id) {
  stopPresence();
  presenceItemId = id;
  const beat = async () => {
    if (presenceItemId !== id || !scope) return;
    try {
      const res = await fetch(`${itemsBaseUrl()}/${id}/presence`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      if (res.ok) {
        const { users } = await res.json();
        renderPresence(users);
      }
    } catch {
      // presence is a nice-to-have — a failed heartbeat never blocks editing
    }
  };
  beat();
  presenceTimer = setInterval(beat, 8000);
}

function stopPresence() {
  clearInterval(presenceTimer);
  presenceTimer = null;
  presenceItemId = null;
  renderPresence([]);
}

function renderPresence(users) {
  if (!users.length) {
    presenceIndicator.hidden = true;
    presenceIndicator.textContent = "";
    return;
  }
  presenceIndicator.hidden = false;
  presenceIndicator.textContent = users.length === 1 ? `${users[0]} is also here` : `${users.join(", ")} are also here`;
}

function showEditorBanner(message, variant, actions = []) {
  editorBanner.className = `banner-${variant}`;
  editorBanner.hidden = false;
  editorBannerText.textContent = message;
  editorBannerActions.innerHTML = "";
  for (const action of actions) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = action.label;
    btn.addEventListener("click", action.onClick);
    editorBannerActions.appendChild(btn);
  }
}

function hideEditorBanner() {
  editorBanner.hidden = true;
}

function showRemoteUpdateBanner() {
  showEditorBanner("Someone else just updated this item.", "info", [
    { label: "Reload", onClick: () => { hideEditorBanner(); openItem(currentId); } },
    { label: "Dismiss", onClick: hideEditorBanner },
  ]);
}

// --- version history / audit panel — every save is a git commit (see
// docs/design/schema.md#versioning); this just surfaces that history and
// lets an editor restore an older version instead of only reading about it ---

function formatHistoryDate(iso) {
  return new Date(iso).toLocaleString();
}

// the open document's commits, and putting it back to one of them — an item's
// own history, or (repo note) the repository's commits touching that file
function docHistoryUrl() {
  if (repoFile) return `${submoduleHistoryBase()}?path=${encodeURIComponent(`${activeSubmodule}/${repoFile.path}`)}`;
  return `${itemsBaseUrl()}/${currentId}/history`;
}

function restoreDocVersion(sha) {
  if (repoFile) {
    return fetch(`${submoduleHistoryBase()}/restore`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: `${activeSubmodule}/${repoFile.path}`, sha }),
    });
  }
  return fetch(`${itemsBaseUrl()}/${currentId}/history/${sha}/restore`, { method: "POST" });
}

async function openHistoryDialog() {
  if (!currentId && !repoFile) return;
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
  const canRestore = repoFile ? currentRoleForScope() !== "guest" : (currentPermissions ? currentPermissions.can_edit_body : false);
  commits.forEach((c, i) => {
    const row = document.createElement("div");
    row.className = "history-entry";
    const meta = document.createElement("div");
    meta.className = "history-entry-meta";
    meta.innerHTML = `<div class="history-entry-message">${c.message}</div>` +
      `<div class="history-entry-sub">${c.author} · ${formatHistoryDate(c.date)}</div>`;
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
          if (repoFile) {
            docDirty = false; // what the editor held is replaced by the restored version on purpose
            cancelPendingAutosave();
            await openRepoFile(repoFile.path);
            return;
          }
          await openItem(currentId);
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

historyBtn.addEventListener("click", openHistoryDialog);

// --- export PDF: the rendered preview (math, images, [[refs]] included),
// laid out for A4 and handed to the browser's own print dialog, where "Save
// as PDF" produces the file — no server-side renderer to install or keep in
// step with how the preview renders. Printed from a hidden iframe so the
// page itself (and the open editor) stays as it is. ---

const PRINT_CSS = `
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Sans:wght@400;600&family=IBM+Plex+Mono&family=IBM+Plex+Serif:wght@500;600&display=swap');
@page {
  size: A4;
  margin: 20mm 18mm;
  /* Defining the margin boxes ourselves stops Chrome from printing its own
     header and footer (date, title, URL) there — only a page number stays. */
  @top-left { content: ""; }
  @top-right { content: ""; }
  @bottom-left { content: ""; }
  @bottom-right { content: counter(page) " / " counter(pages); font: 8.5pt "IBM Plex Sans", sans-serif; color: #888; }
}
body { margin: 0; color: #111; font: 10.5pt/1.55 "IBM Plex Sans", system-ui, sans-serif; overflow-wrap: anywhere; }
h1, h2, h3, h4 { font-family: "IBM Plex Serif", Georgia, serif; font-weight: 600; line-height: 1.3; break-after: avoid; }
h1 { font-size: 20pt; margin: 0 0 12pt; }
h2 { font-size: 15pt; margin: 18pt 0 6pt; }
h3 { font-size: 12.5pt; margin: 14pt 0 4pt; }
img { max-width: 100%; height: auto; break-inside: avoid; }
pre, code { font-family: "IBM Plex Mono", ui-monospace, monospace; font-size: 9pt; }
pre { white-space: pre-wrap; background: #f4f4f4; padding: 8pt; border-radius: 4pt; break-inside: avoid; print-color-adjust: exact; -webkit-print-color-adjust: exact; }
table { border-collapse: collapse; break-inside: avoid; }
th, td { border: 1px solid #bbb; padding: 3pt 6pt; text-align: left; }
blockquote { margin: 0 0 0 4pt; padding-left: 10pt; border-left: 3px solid #ccc; color: #444; }
a { color: inherit; }
.ref-broken { border-bottom: 1px dashed #999; }
.katex-display { overflow: hidden; }
`;

function exportPdfTitle() {
  if (repoFile) return repoFile.path.split("/").pop().replace(/\.md$/i, "");
  const meta = itemsCache.find((i) => i.id === currentId);
  return (meta && meta.title) || currentId || "document";
}

async function exportPdf() {
  renderPreview(); // what's in the editor right now, saved or not
  const frame = document.createElement("iframe");
  frame.setAttribute("aria-hidden", "true");
  frame.style.cssText = "position:fixed;right:0;bottom:0;width:0;height:0;border:0;visibility:hidden";
  document.body.appendChild(frame);
  const loaded = new Promise((resolve) => frame.addEventListener("load", resolve, { once: true }));
  const doc = frame.contentDocument;
  doc.open();
  // the title becomes the suggested file name; <base> keeps attachment URLs working
  doc.write(`<!doctype html><html><head><meta charset="utf-8"><title>${escapeAttr(exportPdfTitle())}</title>` +
    `<base href="${escapeAttr(location.href)}">` +
    `<link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/katex@0.16.9/dist/katex.min.css">` +
    `<style>${PRINT_CSS}</style></head><body>${preview.innerHTML}</body></html>`);
  doc.close();
  await loaded; // images and stylesheets
  try { await frame.contentDocument.fonts.ready; } catch (e) { /* print with fallback fonts */ }
  const remove = () => frame.remove();
  frame.contentWindow.addEventListener("afterprint", () => setTimeout(remove, 0), { once: true });
  setTimeout(remove, 60000); // in case afterprint never fires
  frame.contentWindow.focus();
  frame.contentWindow.print();
}

document.getElementById("export-pdf-btn").addEventListener("click", exportPdf);
historyCloseBtn.addEventListener("click", () => historyDialog.close());
closeOnBackdropClick(historyDialog);

cm.on("change", (instance, changeObj) => {
  renderPreview();
  if (changeObj.origin === "setValue") return; // a document loading (or a merge landing), not a real edit
  docDirty = true;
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

const toggleReadBtn = document.getElementById("toggle-read");
const headerPanel = document.getElementById("header-panel");

function setReadMode(isReadMode) {
  editorPane.classList.toggle("hidden", isReadMode);
  // the header (owner/status/tags/assigned_to/parent) is only ever shown —
  // and editable — while reading; it's hidden while editing the body, since
  // it's no longer part of the raw text you're editing there at all
  headerPanel.hidden = !isReadMode || !!repoFile; // a repo file has no item header
  // icon shows the destination of the click, same as the old label did
  // ("Edit" while reading, "Read mode" while editing)
  const label = isReadMode ? "Switch to edit mode" : "Switch to read mode";
  toggleReadBtn.querySelector(".material-symbols-outlined").textContent = isReadMode ? "edit" : "visibility";
  toggleReadBtn.title = label;
  toggleReadBtn.setAttribute("aria-label", label);
  cm.refresh();
}

toggleReadBtn.addEventListener("click", () => {
  setReadMode(!editorPane.classList.contains("hidden"));
});

const fullscreenBtn = document.getElementById("fullscreen-btn");

function setFullscreen(on) {
  editorDialog.classList.toggle("fullscreen", on);
  const label = on ? "Exit fullscreen" : "Enter fullscreen";
  fullscreenBtn.querySelector(".material-symbols-outlined").textContent = on ? "fullscreen_exit" : "fullscreen";
  fullscreenBtn.title = label;
  fullscreenBtn.setAttribute("aria-label", label);
  // dialog size just changed — CodeMirror caches its own layout and goes
  // blank/misaligned until told to remeasure
  requestAnimationFrame(() => cm.refresh());
}

fullscreenBtn.addEventListener("click", () => {
  setFullscreen(!editorDialog.classList.contains("fullscreen"));
});

document.getElementById("editor-close").addEventListener("click", () => {
  if (docNeedsConfirm() && !confirm("Your last changes to this note weren't saved. Discard them?")) return;
  editorDialog.close();
});

// --- header panel / content split: draggable, remembered per browser ---
// Same #editor-body layout for both tasks and notes, so one resizer covers
// both — there's nothing type-specific to wire up separately.
const editorBody = document.getElementById("editor-body");
const editorResizer = document.getElementById("editor-resizer");
const HEADER_PANEL_WIDTH_KEY = "praxis-header-panel-pct";
const DEFAULT_HEADER_PANEL_PCT = 25;

function applyHeaderPanelWidth(pct) {
  headerPanel.style.flexBasis = `${pct}%`;
}

function loadHeaderPanelWidth() {
  const stored = Number(localStorage.getItem(HEADER_PANEL_WIDTH_KEY));
  applyHeaderPanelWidth(stored > 0 && stored < 100 ? stored : DEFAULT_HEADER_PANEL_PCT);
}
loadHeaderPanelWidth();

editorResizer.addEventListener("mousedown", (e) => {
  e.preventDefault();
  editorResizer.classList.add("dragging");
  const bodyRect = editorBody.getBoundingClientRect();

  function onMove(moveEvent) {
    const pct = ((moveEvent.clientX - bodyRect.left) / bodyRect.width) * 100;
    applyHeaderPanelWidth(Math.min(60, Math.max(15, pct)));
    // dragging the split resizes #panes underneath CodeMirror's feet, same
    // as a fullscreen toggle — it needs telling to remeasure or it goes
    // blank/misaligned until something else forces a refresh
    cm.refresh();
  }
  function onUp() {
    document.removeEventListener("mousemove", onMove);
    document.removeEventListener("mouseup", onUp);
    editorResizer.classList.remove("dragging");
    const finalPct = parseFloat(headerPanel.style.flexBasis) || DEFAULT_HEADER_PANEL_PCT;
    localStorage.setItem(HEADER_PANEL_WIDTH_KEY, String(finalPct));
  }
  document.addEventListener("mousemove", onMove);
  document.addEventListener("mouseup", onUp);
});

function closeOnBackdropClick(dialogEl) {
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
closeOnBackdropClick(editorDialog);

// just the identifying strip — status/tags/owner/assigned_to now live in the
// editable header panel below the topbar instead (see renderHeaderPanel)
function renderMetaSummary(meta) {
  if (!meta) {
    metaSummary.textContent = "Select an item";
    return;
  }
  metaSummary.innerHTML =
    `<span class="meta-title type-title-m">${meta.title || meta.id}</span>` +
    `<span class="meta-id">${meta.type === "task" && isResearchScope() ? itemKind(meta) : meta.type} · ${meta.id}</span>`;
}

// --- header panel: status/due_date/assigned_to/tags/parent, structured —
// shown (and, for the owner, editable) only in read mode; see setReadMode.
// Editing through form fields instead of raw YAML means the server never
// has to compare two frontmatter blobs to guess what changed (see
// permissions.py) — it's a dedicated, owner-gated endpoint. ---

const headerOwner = document.getElementById("header-owner");
const headerStatus = document.getElementById("header-status");
const headerDueDate = document.getElementById("header-due-date");
const headerPriority = document.getElementById("header-priority");
const headerAssignedLabel = document.getElementById("header-assigned-label");
const headerAssignedChips = document.getElementById("header-assigned-chips");
const headerAssignedAdd = document.getElementById("header-assigned-add");
const headerTagsChips = document.getElementById("header-tags-chips");
const headerTagsInput = document.getElementById("header-tags-input");
const headerTagsDatalist = document.getElementById("header-tags-datalist");
const headerParentSelect = document.getElementById("header-parent-select");
const headerParentOpenBtn = document.getElementById("header-parent-open");
const headerChildrenList = document.getElementById("header-children-list");
const headerRelatedNotesList = document.getElementById("header-related-notes-list");
const addSubtaskBtn = document.getElementById("add-subtask-btn");
const headerSaveStatus = document.getElementById("header-save-status");
// headerParentOpenBtn is deliberately excluded — navigating to the parent
// isn't an edit, so it stays enabled even for non-owners
const headerKind = document.getElementById("header-kind");
const headerHypothesis = document.getElementById("header-hypothesis");
const headerProof = document.getElementById("header-proof");
const headerArtifactType = document.getElementById("header-artifact-type");
const headerEvidenceChips = document.getElementById("header-evidence-chips");
const headerEvidenceAdd = document.getElementById("header-evidence-add");
const headerCitingList = document.getElementById("header-citing-list");
const headerFields = [headerStatus, headerDueDate, headerPriority, headerAssignedAdd, headerTagsInput, headerParentSelect,
  headerKind, headerHypothesis, headerProof, headerArtifactType, headerEvidenceAdd];

let currentItemMeta = null; // working copy — tags/assigned_to are added/removed here before each save
let headerEditable = false;
let projectTagsCache = [];

function tagsUrl() {
  if (!scope) return null;
  return scope.type === "project" ? `/api/projects/${scope.slug}/tags` : `/api/knowledge-bases/${scope.slug}/tags`;
}

// tags are pick-or-create, never free-typed onto the item directly: chips
// with a remove button, plus an input that autocompletes from every tag
// already used in this project/KB (datalist, minus tags already applied)
// but still accepts a brand new one
function renderTagChips() {
  const tags = currentItemMeta.tags || [];
  headerTagsChips.innerHTML = tags
    .map((t) => `<span class="tag-chip">${t}${headerEditable ? `<button type="button" data-tag="${t}">&times;</button>` : ""}</span>`)
    .join("");
  for (const btn of headerTagsChips.querySelectorAll("button")) {
    btn.addEventListener("click", () => {
      currentItemMeta.tags = (currentItemMeta.tags || []).filter((t) => t !== btn.dataset.tag);
      renderTagChips();
      saveHeader();
    });
  }
  headerTagsDatalist.innerHTML = projectTagsCache
    .filter((t) => !tags.includes(t))
    .map((t) => `<option value="${t}"></option>`)
    .join("");
}

function addTagFromInput() {
  const val = headerTagsInput.value.trim();
  headerTagsInput.value = "";
  if (!val) return;
  const tags = currentItemMeta.tags || [];
  if (tags.includes(val)) return;
  currentItemMeta.tags = [...tags, val];
  renderTagChips();
  saveHeader();
}

headerTagsInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") {
    e.preventDefault();
    addTagFromInput();
  }
});
headerTagsInput.addEventListener("change", addTagFromInput); // picking a <datalist> suggestion fires change, not keydown

// assigned_to, same pick-from-a-list shape as tags, but the source is fixed
// (project/kb members, via the shared attachUserPicker — see below) rather
// than pick-or-create, plus chips to remove.
function renderAssignedChips() {
  const assigned = currentItemMeta.assigned_to || [];
  headerAssignedChips.innerHTML = assigned
    .map((u) => `<span class="tag-chip">${avatarHTML(u)} ${displayNameFor(u)}${headerEditable ? `<button type="button" data-user="${u}">&times;</button>` : ""}</span>`)
    .join("");
  for (const btn of headerAssignedChips.querySelectorAll("button")) {
    btn.addEventListener("click", () => {
      currentItemMeta.assigned_to = (currentItemMeta.assigned_to || []).filter((u) => u !== btn.dataset.user);
      renderAssignedChips();
      saveHeader();
    });
  }
  headerAssignedAdd.value = "";
}

// attachUserPicker(headerAssignedAdd, ...) is wired up further down, right
// after memberCandidates() is defined — attachUserPicker itself is a hoisted
// function declaration so calling it here would be fine, but it closes over
// the module-level `userPickerRegistry` (a `const` declared much later in
// the file), and calling it before that line runs throws a TDZ
// ReferenceError that kills the rest of this script's initial evaluation
// (confirmed live: nothing past this point ever ran, including
// checkSession() at the bottom — no login dialog, no personal info, no nav).

// Points at a TASK either way, but what that link *means* differs by who's
// holding it: a task pointing at a task is a hierarchy (Main task/Subtasks),
// a note pointing at a task is just an association (Related task/Related
// notes) — same `parent` field and picker, different label depending on
// meta's own type, so it doesn't read as "this note is a subtask."
const headerParentLabel = document.getElementById("header-parent-label");

function renderParentControl(meta) {
  headerParentLabel.textContent = meta.type === "task" ? "Main task" : "Related task";
  let candidates = itemsCache.filter((i) => i.type === "task" && i.id !== meta.id);
  // research workflow: a task hangs off an investigation (the server
  // refuses anything else), an investigation may sit under another one, and
  // an artifact links investigations through Evidence instead
  const kind = meta.type === "task" ? effectiveKind(meta) : null;
  document.getElementById("header-parent-field").hidden = isResearchScope() && kind === "artifact";
  if (isResearchScope() && kind) {
    headerParentLabel.textContent = kind === "task" ? "Investigation" : "Parent investigation";
    candidates = candidates.filter((i) => itemKind(i) === "investigation");
  }
  headerParentSelect.innerHTML = '<option value="">— none —</option>' +
    candidates.map((i) => `<option value="${i.id}"${i.id === meta.parent ? " selected" : ""}>${i.title || i.id}</option>`).join("");
  headerParentOpenBtn.hidden = !meta.parent;
}

headerParentOpenBtn.addEventListener("click", () => {
  if (headerParentSelect.value) openItem(headerParentSelect.value);
});

function renderLinkList(container, items, emptyHint) {
  container.innerHTML = items.length
    ? items.map((c) => `<button type="button" class="child-link" data-id="${c.id}">${c.status ? `[${c.status}] ` : ""}${c.title || c.id}</button>`).join("")
    : `<span class="header-empty-hint">${emptyHint}</span>`;
  for (const btn of container.querySelectorAll(".child-link")) {
    btn.addEventListener("click", () => openItem(btn.dataset.id));
  }
}

// subtasks: other TASKS whose Main task points back at this one
function renderChildrenList(meta) {
  const children = itemsCache.filter((i) => i.type === "task" && i.parent === meta.id);
  const kind = effectiveKind(meta);
  const research = isResearchScope();
  // in a research project only an investigation can have tasks under it
  document.getElementById("header-children-field").hidden = research && kind !== "investigation";
  document.getElementById("header-children-label").textContent = research ? "Tasks" : "Subtasks";
  addSubtaskBtn.textContent = research ? "+ Add task" : "+ Add subtask";
  renderLinkList(headerChildrenList, children, research ? "No tasks yet" : "No subtasks yet");
  addSubtaskBtn.hidden = currentRoleForScope() === "guest";
}

// --- research workflow fields (see renderHeaderPanel) ---

function renderEvidenceChips() {
  const evidence = currentItemMeta.evidence || [];
  headerEvidenceChips.innerHTML = evidence
    .map((id) => `<span class="tag-chip"><button type="button" class="child-link" data-open="${escapeAttr(id)}">${escapeAttr(itemTitle(id))}</button>` +
      `${headerEditable ? `<button type="button" data-remove="${escapeAttr(id)}">&times;</button>` : ""}</span>`)
    .join("") || '<span class="header-empty-hint">No investigations yet</span>';
  for (const btn of headerEvidenceChips.querySelectorAll("[data-open]")) btn.addEventListener("click", () => openItem(btn.dataset.open));
  for (const btn of headerEvidenceChips.querySelectorAll("[data-remove]")) {
    btn.addEventListener("click", () => {
      currentItemMeta.evidence = (currentItemMeta.evidence || []).filter((id) => id !== btn.dataset.remove);
      renderEvidenceChips();
      saveHeader();
    });
  }
  const remaining = investigations().filter((i) => !evidence.includes(i.id));
  headerEvidenceAdd.innerHTML = '<option value="">+ add investigation</option>' +
    remaining.map((i) => `<option value="${escapeAttr(i.id)}">${escapeAttr(i.title || i.id)}</option>`).join("");
  headerEvidenceAdd.hidden = !headerEditable || !remaining.length;
}

headerEvidenceAdd.addEventListener("change", () => {
  if (!headerEvidenceAdd.value) return;
  currentItemMeta.evidence = [...(currentItemMeta.evidence || []), headerEvidenceAdd.value];
  renderEvidenceChips();
  saveHeader();
});

function renderStatusOptions(kind, selected) {
  headerStatus.innerHTML = statusesFor(kind)
    .map((s) => `<option value="${s}"${s === selected ? " selected" : ""}>${s}</option>`)
    .join("");
  updateHeaderStatusColor();
}

function renderResearchFields(meta) {
  const research = isResearchScope() && meta.type === "task";
  const kind = research ? itemKind(meta) : null;
  document.getElementById("header-kind-field").hidden = !research;
  document.getElementById("header-hypothesis-field").hidden = kind !== "investigation";
  document.getElementById("header-proof-field").hidden = kind !== "investigation";
  document.getElementById("header-artifact-type-field").hidden = kind !== "artifact";
  document.getElementById("header-evidence-field").hidden = kind !== "artifact";
  document.getElementById("header-citing-field").hidden = kind !== "investigation";
  if (!research) return;
  headerKind.value = kind;
  headerHypothesis.value = meta.hypothesis || "";
  headerProof.value = meta.proof_criterion || "";
  headerArtifactType.value = meta.artifact_type || "";
  if (kind === "artifact") renderEvidenceChips();
  if (kind === "investigation") {
    const citing = itemsCache.filter((i) => i.type === "task" && itemKind(i) === "artifact" && (i.evidence || []).includes(meta.id));
    renderLinkList(headerCitingList, citing, "No artifact cites this yet");
  }
}

// switching kind moves the item to the new kind's board, so it starts in
// that board's first status
headerKind.addEventListener("change", () => {
  currentItemMeta.kind = headerKind.value;
  renderStatusOptions(headerKind.value, statusesFor(headerKind.value)[0]);
});

// the reverse of a note's own Related task field: every note that points at
// this task — only a task ever has these (a note can't be another note's
// Related task target), so this section only ever renders for a task
function renderRelatedNotesList(meta) {
  const related = itemsCache.filter((i) => i.type === "knowledge" && i.parent === meta.id);
  renderLinkList(headerRelatedNotesList, related, "No related notes yet");
}

addSubtaskBtn.addEventListener("click", () => {
  // force type: "task" — this button only shows for a task, but scope's
  // own contentFilter (tasks vs knowledge) may be stale/unrelated to what's
  // actually open right now (e.g. reached via Home or a [[reference]])
  if (currentItemMeta) openCreateDialog({ parent: currentItemMeta.id, type: "task", kind: "task" });
});

async function renderHeaderPanel(meta, canEditHeader) {
  currentItemMeta = { ...meta, tags: [...(meta.tags || [])], assigned_to: [...(meta.assigned_to || [])], evidence: [...(meta.evidence || [])] };
  headerEditable = canEditHeader;
  const isTask = meta.type === "task";
  document.getElementById("header-status-field").hidden = !isTask;
  document.getElementById("header-due-date-field").hidden = !isTask;
  document.getElementById("header-priority-field").hidden = !isTask;
  // only a task can ever be someone's Main task, so only a task can have
  // subtasks — this section is always empty (and un-addable) on a note
  document.getElementById("header-children-field").hidden = !isTask;
  // same reasoning in reverse: only a task ever has related notes pointing
  // at it (a note is never itself pointed at)
  document.getElementById("header-related-notes-field").hidden = !isTask;

  // "Assigned to" (a task) / "Users" (a note) — same field either way, see
  // check_body_save: a task with an empty list means "owner only"; a note
  // with an empty list means "anyone with access", same permissive-when-
  // unset default this whole app already uses for project/kb membership
  headerAssignedLabel.textContent = isTask ? "Assigned to" : "Users";
  renderAssignedChips();

  headerOwner.innerHTML = meta.owner ? avatarHTML(meta.owner, "avatar-owner") + ` ${displayNameFor(meta.owner)}` : "";

  if (isTask) {
    renderStatusOptions(scope.type === "project" ? effectiveKind(meta) : null, meta.status);
    headerDueDate.value = meta.due_date || "";
    headerPriority.innerHTML = priorityOptionsHTML(meta.priority);
    renderChildrenList(meta);
    renderRelatedNotesList(meta);
  }
  renderParentControl(meta);
  renderResearchFields(meta);
  headerSaveStatus.textContent = "";

  const tagsRes = await fetch(tagsUrl());
  projectTagsCache = tagsRes.ok ? await tagsRes.json() : [];
  renderTagChips();

  for (const el of headerFields) el.disabled = !canEditHeader;
  updateEditorNowButton();
  updateStatusRequestControls(meta, canEditHeader);
}

let headerSaveInFlight = false;
let headerSavePending = false;

async function saveHeader() {
  if (!currentId || !currentItemMeta) return;
  if (headerSaveInFlight) {
    // a field changed again while the previous header save was still in
    // transit — don't fire a second overlapping PUT (the slower response
    // could land last and silently undo the newer change); flush once more
    // right after the in-flight one finishes instead
    headerSavePending = true;
    return;
  }
  headerSaveInFlight = true;
  const payload = {
    tags: currentItemMeta.tags || [],
    parent: headerParentSelect.value || null,
    assigned_to: currentItemMeta.assigned_to || [], // "Assigned to" or "Users" — see renderHeaderPanel
  };
  if (currentItemMeta.type === "task") {
    payload.status = headerStatus.value;
    payload.due_date = headerDueDate.value || null;
    payload.priority = headerPriority.value || null;
  }
  if (currentItemMeta.type === "task" && isResearchScope()) {
    const kind = headerKind.value;
    payload.kind = kind;
    if (kind === "investigation") {
      payload.hypothesis = headerHypothesis.value;
      payload.proof_criterion = headerProof.value;
    }
    if (kind === "artifact") {
      payload.artifact_type = headerArtifactType.value;
      payload.evidence = currentItemMeta.evidence || [];
      payload.parent = null;
    }
  }
  headerSaveStatus.style.color = "var(--on-surface-variant)";
  headerSaveStatus.textContent = "Saving…";
  try {
    const res = await fetch(`${itemsBaseUrl()}/${currentId}/header`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    if (res.ok) {
      headerSaveStatus.style.color = "var(--success)";
      headerSaveStatus.textContent = "Saved.";
      await loadItems();
      const meta = itemsCache.find((m) => m.id === currentId);
      if (meta) {
        renderMetaSummary(meta);
        renderParentControl(meta); // the parent picker excludes items by id — itemsCache may have just changed
        renderChildrenList(meta);
        renderResearchFields(meta); // a kind change shows different fields
      }
    } else {
      const err = await res.json();
      headerSaveStatus.style.color = "var(--danger)";
      headerSaveStatus.textContent = err.detail || "Could not save header.";
      // e.g. a refused kind change — put the fields back to what's stored
      const stored = itemsCache.find((m) => m.id === currentId);
      if (stored && isResearchScope() && stored.type === "task") {
        currentItemMeta.kind = stored.kind;
        renderResearchFields(stored);
        renderStatusOptions(itemKind(stored), stored.status);
        renderParentControl(stored);
      }
    }
  } finally {
    headerSaveInFlight = false;
    if (headerSavePending) {
      headerSavePending = false;
      saveHeader();
    }
  }
}

for (const el of headerFields) {
  // tags/assigned_to/evidence commit through their own add/remove handlers
  if (el !== headerTagsInput && el !== headerAssignedAdd && el !== headerEvidenceAdd) el.addEventListener("change", saveHeader);
}

// F05: the compact Owner/Status/Due date summary bar (style.css) fills the
// Status pill with the same colour Kanban/List already use for it, kept in
// sync as the person changes the dropdown. A background fill (like the
// Kanban column header) rather than a thin dot/border: the default pastel
// status colors are pale enough that a hairline accent in that colour is
// barely visible against a white pill — a filled pill with readable text
// on top is the same trick the Kanban header already relies on.
function updateHeaderStatusColor() {
  const field = document.getElementById("header-status-field");
  const color = statusColorFor(headerStatus.value);
  if (color) {
    field.style.setProperty("--status-color", color);
    field.style.setProperty("--status-text-color", readableTextOn(color));
    field.classList.add("has-status-color");
  } else {
    field.classList.remove("has-status-color");
  }
}
headerStatus.addEventListener("change", updateHeaderStatusColor);

async function openItem(id) {
  // switching to a different document while the dialog is already open (a
  // parent/subtask/reference link, all added after body-only editing
  // existed) would otherwise silently drop whatever hadn't autosaved yet
  if ((repoFile || (currentId && currentId !== id)) && !(await readyToLeaveDoc())) return;

  const res = await fetch(`${itemsBaseUrl()}/${id}`);
  if (!res.ok) return;
  const data = await res.json();
  leaveRepoFileMode();
  currentId = id;
  currentVersion = data.version;
  docDirty = false;
  cancelPendingAutosave(); // e.g. reopening the same item right after a transfer-ownership call
  cm.setValue(data.body);
  saveStatus.textContent = "";
  hideEditorBanner(); // a stale notice from whatever was open before this doesn't belong on a fresh item
  const meta = itemsCache.find((m) => m.id === id) || data.metadata;
  renderMetaSummary(meta);

  // server-computed, not re-derived client-side: combines the scope-wide
  // editor-or-above check with the item's own owner/assigned_to rules, so
  // a button here can never show something the API would then 403/409 —
  // see _get_item's docstring in main.py
  const perms = data.permissions;
  currentPermissions = perms;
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

saveBtn.addEventListener("click", saveCurrentDoc);

// --- nav tree (Home / Projects / Note Bases, ClickUp-style) ---

// A group's own toggle row reads icon, then name, then the expand/collapse
// caret last — a fixed representative icon per *kind* of group (not yet a
// per-project custom one — that'd need its own picker/config field, not
// built here), in the same Material Symbols family as every other icon in
// the app rather than a raw emoji.
function groupToggleHTML(icon, name, expanded) {
  return `<span class="material-symbols-outlined icon-inline" aria-hidden="true">${icon}</span>` +
    `<span class="nav-item-label">${name}</span>` +
    `<span class="material-symbols-outlined icon-inline" aria-hidden="true">${expanded ? "expand_more" : "chevron_right"}</span>`;
}

// Projects start collapsed — a research project has four entries under it.
// The one being viewed opens on its own; what someone opens or closes by
// hand is remembered for the session, across nav re-renders.
const expandedProjects = new Set();

function renderProjectsNav(projects) {
  navProjects.innerHTML = "";
  if (!projects.length) {
    navProjects.innerHTML = '<div class="nav-empty">none yet</div>';
    return;
  }
  for (const p of projects) {
    const group = document.createElement("div");
    group.className = "nav-group";
    const icon = p.icon || "folder";

    const header = document.createElement("div");
    header.className = "nav-group-header";

    const toggle = document.createElement("button");
    toggle.className = "nav-item nav-project-toggle";
    if (scope && scope.type === "project" && scope.slug === p.slug) expandedProjects.add(p.slug);
    const expanded = expandedProjects.has(p.slug);
    toggle.innerHTML = groupToggleHTML(icon, p.name || p.slug, expanded);

    const settingsBtn = document.createElement("button");
    settingsBtn.className = "nav-gear-btn";
    settingsBtn.innerHTML = '<span class="material-symbols-outlined" aria-hidden="true">settings</span>';
    settingsBtn.title = "Project settings";
    settingsBtn.setAttribute("aria-label", `${p.name || p.slug} settings`);
    settingsBtn.dataset.type = "project-settings";
    settingsBtn.dataset.slug = p.slug;
    settingsBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      selectScope("project", p.slug, "settings");
    });

    header.append(toggle, settingsBtn);

    const children = document.createElement("div");
    children.className = "nav-children";
    children.hidden = !expanded;

    // a research project splits its tasks into three boards (see BOARD_KINDS)
    const boards = p.research ? ["investigations", "tasks", "artifacts"] : ["tasks"];
    const boardBtns = boards.map((board) => {
      const btn = document.createElement("button");
      btn.className = "nav-item nav-subitem";
      btn.textContent = BOARD_LABELS[board];
      btn.dataset.type = `project-${board}`;
      btn.dataset.slug = p.slug;
      btn.addEventListener("click", () => selectScope("project", p.slug, board));
      return btn;
    });

    const knowledgeBtn = document.createElement("button");
    knowledgeBtn.className = "nav-item nav-subitem";
    knowledgeBtn.textContent = "Notes";
    knowledgeBtn.dataset.type = "project-knowledge";
    knowledgeBtn.dataset.slug = p.slug;
    knowledgeBtn.addEventListener("click", () => selectScope("project", p.slug, "knowledge"));

    children.append(...boardBtns, knowledgeBtn);

    toggle.addEventListener("click", () => {
      children.hidden = !children.hidden;
      if (children.hidden) expandedProjects.delete(p.slug);
      else expandedProjects.add(p.slug);
      toggle.innerHTML = groupToggleHTML(icon, p.name || p.slug, !children.hidden);
    });

    group.append(header, children);
    navProjects.appendChild(group);
  }
}

function renderKbsNav(kbs) {
  navKbs.innerHTML = "";
  if (!kbs.length) {
    navKbs.innerHTML = '<div class="nav-empty">none yet</div>';
    return;
  }
  for (const k of kbs) {
    const group = document.createElement("div");
    group.className = "nav-group";
    const icon = k.icon || "menu_book";

    const header = document.createElement("div");
    header.className = "nav-group-header";

    const toggle = document.createElement("button");
    toggle.className = "nav-item nav-project-toggle";
    toggle.innerHTML = groupToggleHTML(icon, k.name, true);

    const settingsBtn = document.createElement("button");
    settingsBtn.className = "nav-gear-btn";
    settingsBtn.innerHTML = '<span class="material-symbols-outlined" aria-hidden="true">settings</span>';
    settingsBtn.title = "Note base settings";
    settingsBtn.setAttribute("aria-label", `${k.name} settings`);
    settingsBtn.dataset.type = "kb-settings";
    settingsBtn.dataset.slug = k.slug;
    settingsBtn.addEventListener("click", (e) => {
      e.stopPropagation();
      selectScope("kb", k.slug, "settings");
    });

    header.append(toggle, settingsBtn);

    const children = document.createElement("div");
    children.className = "nav-children";

    const notesBtn = document.createElement("button");
    notesBtn.className = "nav-item nav-subitem";
    notesBtn.textContent = "Notes";
    notesBtn.dataset.type = "kb-knowledge";
    notesBtn.dataset.slug = k.slug;
    notesBtn.addEventListener("click", () => selectScope("kb", k.slug, "knowledge"));

    children.append(notesBtn);

    toggle.addEventListener("click", () => {
      children.hidden = !children.hidden;
      toggle.innerHTML = groupToggleHTML(icon, k.name, !children.hidden);
    });

    group.append(header, children);
    navKbs.appendChild(group);
  }
}

// One flat list mixing archived projects and note bases together (unlike
// the expandable per-scope groups above) — this section is meant to stay
// out of the way, not offer the same Tasks/Notes sub-navigation. The main
// row opens straight into the scope's primary view; the gear still opens
// Settings, where the same toggle that archived it can unarchive it.
function renderArchivedNav(projects, kbs) {
  const entries = [
    ...projects.map((p) => ({ ...p, kind: "project" })),
    ...kbs.map((k) => ({ ...k, kind: "kb" })),
  ].sort((a, b) => (a.name || a.slug).localeCompare(b.name || b.slug));

  navArchivedSection.hidden = entries.length === 0;
  navArchived.innerHTML = "";
  for (const e of entries) {
    const row = document.createElement("div");
    row.className = "nav-group-header";

    const btn = document.createElement("button");
    btn.className = "nav-item nav-project-toggle nav-archived-item";
    const icon = e.icon || (e.kind === "kb" ? "menu_book" : "folder");
    btn.innerHTML = `<span class="material-symbols-outlined icon-inline" aria-hidden="true">${icon}</span>` +
      `<span class="nav-item-label">${e.name || e.slug}</span>`;
    const firstBoard = e.research ? "investigations" : "tasks";
    btn.dataset.type = e.kind === "kb" ? "kb-knowledge" : `project-${firstBoard}`;
    btn.dataset.slug = e.slug;
    btn.addEventListener("click", () => selectScope(e.kind, e.slug, e.kind === "kb" ? "knowledge" : firstBoard));

    const settingsBtn = document.createElement("button");
    settingsBtn.className = "nav-gear-btn";
    settingsBtn.innerHTML = '<span class="material-symbols-outlined" aria-hidden="true">settings</span>';
    settingsBtn.title = e.kind === "kb" ? "Note base settings" : "Project settings";
    settingsBtn.setAttribute("aria-label", `${e.name || e.slug} settings`);
    settingsBtn.dataset.type = e.kind === "kb" ? "kb-settings" : "project-settings";
    settingsBtn.dataset.slug = e.slug;
    settingsBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      selectScope(e.kind, e.slug, "settings");
    });

    row.append(btn, settingsBtn);
    navArchived.appendChild(row);
  }
}

// Refreshes just the nav tree's contents (e.g. after renaming a note base,
// so the new name shows up there) — unlike loadNav(), this never
// navigates anywhere, so it's safe to call while the user is looking at
// something other than Home.
async function refreshNavLists() {
  const user = currentUser();
  if (!user) {
    navProjects.innerHTML = "";
    navKbs.innerHTML = "";
    navArchived.innerHTML = "";
    navArchivedSection.hidden = true;
    return;
  }
  const [projectsRes, kbsRes] = await Promise.all([
    fetch("/api/projects"),
    fetch("/api/knowledge-bases"),
  ]);
  const projects = projectsRes.ok ? await projectsRes.json() : [];
  const kbs = kbsRes.ok ? await kbsRes.json() : [];
  renderProjectsNav(projects.filter((p) => !p.archived));
  renderKbsNav(kbs.filter((k) => !k.archived));
  renderArchivedNav(projects.filter((p) => p.archived), kbs.filter((k) => k.archived));
  updateNavActive();
}

async function loadNav() {
  await refreshNavLists();
  selectHome();
}

newProjectBtn.addEventListener("click", async () => {
  const name = prompt("Project name:");
  if (!name || !name.trim()) return;
  const res = await fetch("/api/projects", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: name.trim() }),
  });
  if (res.ok) {
    const created = await res.json();
    await refreshNavLists();
    selectScope("project", created.slug, "tasks");
  } else {
    alert((await res.json()).detail || "Could not create the project.");
  }
});

newKbBtn.addEventListener("click", async () => {
  const name = prompt("Note base name:");
  if (!name || !name.trim()) return;
  const res = await fetch("/api/knowledge-bases", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name: name.trim() }),
  });
  if (res.ok) {
    const created = await res.json();
    await refreshNavLists();
    selectScope("kb", created.slug, "knowledge");
  } else {
    alert((await res.json()).detail || "Could not create the note base.");
  }
});

function updateNavActive() {
  document.querySelectorAll(".nav-item, .nav-gear-btn").forEach((el) => {
    const key = el.dataset.type ? `${el.dataset.type}:${el.dataset.slug}` : el.dataset.nav;
    el.classList.toggle("active", key === activeNav);
  });
}

navHome.addEventListener("click", selectHome);

function selectHome() {
  disconnectScopeEvents();
  scope = null;
  contentFilter = null;
  activeNav = "home";
  updateNavActive();
  mainTitle.textContent = "Home";
  homeFilter.hidden = false;
  viewToggle.hidden = true;
  notesViewToggle.hidden = true;
  newMenuWrap.hidden = true;
  setView("home");
}

async function selectScope(type, slug, contentType) {
  scope = { type, slug };
  connectScopeEvents();
  const isSettings = contentType === "members" || contentType === "settings";
  contentFilter = isSettings ? null : contentType;
  activeNav = `${type === "project" ? `project-${contentType}` : `kb-${contentType}`}:${slug}`;
  currentId = null;
  currentVersion = null;
  currentNoteFolder = "";
  if (type === "project" && !expandedProjects.has(slug)) {
    // reached from its gear, Home or a new project — show where we are
    expandedProjects.add(slug);
    const gear = navProjects.querySelector(`.nav-gear-btn[data-slug="${CSS.escape(slug)}"]`);
    const group = gear && gear.closest(".nav-group");
    if (group) {
      group.querySelector(".nav-children").hidden = false;
      const toggle = group.querySelector(".nav-project-toggle");
      toggle.innerHTML = toggle.innerHTML.replace(">chevron_right<", ">expand_more<");
    }
  }
  updateNavActive();
  homeFilter.hidden = true;
  const isNotes = contentType === "knowledge";
  viewToggle.hidden = !(contentType in BOARD_KINDS);
  notesViewToggle.hidden = !isNotes;

  scopeConfig = null;
  if (type === "project") {
    const res = await fetch(`/api/projects/${slug}/config`);
    scopeConfig = res.ok ? await res.json() : null;
  } else if (type === "kb") {
    const res = await fetch(`/api/knowledge-bases/${slug}/config`);
    scopeConfig = res.ok ? await res.json() : null;
  }
  const canEdit = currentRoleForScope() !== "guest";
  const displayName = scopeConfig && scopeConfig.name ? scopeConfig.name : slug;

  if (isSettings) {
    mainTitle.textContent = `${displayName} — ${contentType === "settings" ? "Settings" : "Members"}`;
    newMenuWrap.hidden = true;
    setView("members");
  } else {
    // Notes overwrites this with the breadcrumb (renderNotesBreadcrumb,
    // called from renderNotesList/renderNotesGrid) as soon as loadItems()
    // below resolves — this plain version is only what's visible in the
    // brief gap before that, and the only version Tasks ever gets.
    mainTitle.textContent = `${displayName} — ${BOARD_LABELS[contentType] || "Notes"}`;
    newMenuWrap.hidden = !canEdit;
    setView(isNotes ? "notes-list" : "list");
    loadItems();
  }
}

const addMemberForm = document.getElementById("add-member-form");

// Members/Settings is shared between a project's own "Members" nav item
// and a note base's "Settings" (which also gets a name field — see
// scope-name-field) — same shape (a members dict of username -> role)
// either way now, just a different base URL and whether a name exists.
function scopeConfigUrl() {
  return scope.type === "project" ? `/api/projects/${scope.slug}/config` : `/api/knowledge-bases/${scope.slug}/config`;
}
function scopeMembersUrl() {
  return scope.type === "project" ? `/api/projects/${scope.slug}/members` : `/api/knowledge-bases/${scope.slug}/members`;
}
function scopeArchiveUrl() {
  return scope.type === "project" ? `/api/projects/${scope.slug}/archive` : `/api/knowledge-bases/${scope.slug}/archive`;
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

statusKindSelect.addEventListener("change", () => renderStatusesSection(scopeConfig, true));

function renderWorkflowSection(data, isAdmin) {
  scopeWorkflowFields.hidden = scope.type !== "project" || data.personal;
  researchWorkflowToggle.checked = !!data.research;
  researchWorkflowToggle.disabled = !isAdmin;
}

researchWorkflowToggle.addEventListener("change", async () => {
  const research = researchWorkflowToggle.checked;
  const res = await fetch(`/api/projects/${scope.slug}/workflow`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ research }),
  });
  if (res.ok) {
    scopeConfig = await res.json();
    statusKindSelect.value = research ? "investigation" : "task";
    renderStatusesSection(scopeConfig, true);
    await refreshNavLists(); // the project's boards in the sidebar change
    showToast(research ? "Research workflow on." : "Research workflow off.");
  } else {
    researchWorkflowToggle.checked = !research;
    showToast((await res.json()).detail || "Could not change the workflow.", "error");
  }
});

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

statusAddBtn.addEventListener("click", () => {
  statusDraft.push({ name: "", original: null, color: STATUS_PALETTE[statusDraft.length % STATUS_PALETTE.length], archived: false });
  renderStatusEditor();
  const inputs = statusEditorRows.querySelectorAll('input[type="text"]');
  inputs[inputs.length - 1].focus();
});

statusSaveBtn.addEventListener("click", async () => {
  const res = await fetch(`/api/projects/${scope.slug}/statuses`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      kind: statusKindSelect.value,
      statuses: statusDraft.map((e) => ({ name: e.name, original: e.original, color: e.color, archived: e.archived })),
    }),
  });
  if (res.ok) {
    scopeConfig = await res.json();
    renderStatusesSection(scopeConfig, true);
    showToast("Statuses saved.");
  } else {
    showToast((await res.json()).detail || "Could not save statuses.", "error");
  }
});

showArchivedToggle.addEventListener("change", () => {
  try { localStorage.setItem(showArchivedKey(), showArchivedToggle.checked ? "1" : "0"); } catch (e) { /* preference just won't persist */ }
});

async function renderMembers() {
  membersList.innerHTML = "Loading…";
  const res = await fetch(scopeConfigUrl());
  if (!res.ok) {
    membersList.innerHTML = "Could not load members.";
    return;
  }
  const data = await res.json();
  scopeConfig = data; // keep the cached scope config (role, statuses) in sync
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
  }

  scopeStatusesFields.hidden = scope.type !== "project";
  if (scope.type === "project") {
    renderWorkflowSection(data, isAdmin);
    renderStatusesSection(data, isAdmin);
  } else {
    scopeWorkflowFields.hidden = true;
  }

  // encryption is projects-only (see vault.py) — a note base's settings
  // panel never shows this section at all
  if (scope.type === "project") {
    await renderEncryptionSection(isAdmin);
  } else {
    scopeEncryptionFields.hidden = true;
  }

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
      `<span class="badge badge-status">${role}</span>`;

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
    const label = scope.type === "kb" ? "note base" : "project";
    membersList.innerHTML = `<p>No members — this ${label} is open to anyone right now (see docs/design/schema.md#permissions).</p>`;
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
  const label = scope.type === "kb" ? "note base" : "project";
  if (data.archived) {
    archiveStatusText.textContent = `This ${label} is archived — hidden from the main sidebar and from Home.`;
    archiveToggleBtn.innerHTML = '<span class="material-symbols-outlined icon-inline" aria-hidden="true">unarchive</span> Unarchive this ' + label;
  } else {
    archiveStatusText.textContent = `Archiving moves this ${label} to "Archived" at the bottom of the sidebar and stops its tasks showing up in Home. Nothing is deleted, and it can be unarchived any time.`;
    archiveToggleBtn.innerHTML = '<span class="material-symbols-outlined icon-inline" aria-hidden="true">archive</span> Archive this ' + label;
  }
}

archiveToggleBtn.addEventListener("click", async () => {
  const res = await fetch(scopeArchiveUrl(), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ archived: !scopeConfig.archived }),
  });
  if (res.ok) {
    scopeConfig = await res.json();
    renderArchiveSection(scopeConfig, true);
    await refreshNavLists();
    showToast(scopeConfig.archived ? "Archived." : "Unarchived.");
  } else {
    showToast((await res.json()).detail || "Could not update archive status.", "error");
  }
});

// Deleting the whole project/note base — admin-only, confirmed by typing its
// name (the server checks the same thing). Everything inside goes in one
// commit; see main.py's _delete_project for what else is cleaned up.
function renderDeleteSection(data, isAdmin) {
  scopeDeleteFields.hidden = !isAdmin || !!data.personal;
  if (scopeDeleteFields.hidden) return;
  const label = scope.type === "kb" ? "note base" : "project";
  const what = scope.type === "kb" ? "every note, folder and attachment" : "every task, note, folder and attachment";
  scopeDeleteText.textContent = `Deleting removes this ${label} and ${what} in it for everyone. ` +
    "Only someone who administers the server can bring it back from the history" +
    (scope.type === "project" ? ", and not at all if the project is encrypted" : "") +
    `. Type its name, ${data.name}, to confirm.`;
  scopeDeleteConfirm.value = "";
  scopeDeleteConfirm.placeholder = data.name;
  scopeDeleteBtn.disabled = true;
  document.getElementById("scope-delete-label").textContent = `Delete this ${label}`;
}

scopeDeleteConfirm.addEventListener("input", () => {
  scopeDeleteBtn.disabled = scopeDeleteConfirm.value.trim() !== (scopeConfig?.name || "").trim();
});

scopeDeleteForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (scopeDeleteBtn.disabled) return;
  const base = scope.type === "project" ? `/api/projects/${scope.slug}` : `/api/knowledge-bases/${scope.slug}`;
  scopeDeleteBtn.disabled = true;
  const res = await fetch(base, {
    method: "DELETE",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ confirm: scopeDeleteConfirm.value }),
  });
  if (res.ok) {
    const name = scopeConfig.name;
    selectHome();
    await refreshNavLists();
    showToast(`Deleted ${name}.`);
  } else {
    scopeDeleteBtn.disabled = false;
    showToast((await res.json().catch(() => ({}))).detail || "Could not delete.", "error");
  }
});

// Whole-project encryption at rest (see vault.py's module docstring for the
// design this implements) — admin-only, shown inside the same panel as
// members/name/icon. None of lock-status/encrypt/lock ever touch a
// project's actual content (only project.yml and the vault registry), so
// none of them can come back 423 — but they go through the same wrapped
// fetch as everything else in the app for consistency.
async function renderEncryptionSection(isAdmin) {
  scopeEncryptionFields.hidden = !isAdmin;
  if (!isAdmin) return;
  const res = await fetch(`/api/projects/${scope.slug}/lock-status`);
  if (!res.ok) {
    encryptionStatusText.textContent = "Could not check encryption status.";
    encryptProjectBtn.hidden = true;
    lockProjectBtn.hidden = true;
    return;
  }
  const { encrypted, open } = await res.json();
  if (!encrypted) {
    encryptionStatusText.textContent = "This project's content isn't encrypted yet — anyone with server/disk access can read it directly.";
    encryptProjectBtn.hidden = false;
    lockProjectBtn.hidden = true;
  } else {
    encryptionStatusText.textContent = open
      ? "Encrypted — currently unlocked (it reseals itself after a period of inactivity, or you can lock it now)."
      : "Encrypted — currently locked. Opening its tasks/notes will ask for its password.";
    encryptProjectBtn.hidden = true;
    lockProjectBtn.hidden = !open;
  }
}

encryptProjectBtn.addEventListener("click", async () => {
  if (!confirm(`Encrypt "${scopeConfig.name || scope.slug}"? A password will be generated and shown once — save it, because there's no way to recover the content without it.`)) return;
  encryptProjectBtn.disabled = true;
  const res = await fetch(`/api/projects/${scope.slug}/encrypt`, { method: "POST" });
  encryptProjectBtn.disabled = false;
  if (!res.ok) {
    alert((await res.json()).detail || "Could not encrypt this project.");
    return;
  }
  const { secret } = await res.json();
  vaultSecretProjectName.textContent = scopeConfig.name || scope.slug;
  vaultSecretValue.textContent = secret;
  vaultSecretDialog.showModal();
  await renderEncryptionSection(true);
});

lockProjectBtn.addEventListener("click", async () => {
  lockProjectBtn.disabled = true;
  const res = await fetch(`/api/projects/${scope.slug}/lock`, { method: "POST" });
  lockProjectBtn.disabled = false;
  if (res.ok) {
    await renderEncryptionSection(true);
    showToast(`"${scopeConfig.name || scope.slug}" is locked.`);
  } else {
    alert((await res.json()).detail || "Could not lock this project.");
  }
});

document.getElementById("vault-secret-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(vaultSecretValue.textContent);
    showToast("Copied.");
  } catch {
    // clipboard API can be unavailable (e.g. non-HTTPS) — the value is
    // select-all styled (see #vault-secret-value in style.css) for a
    // manual copy either way
  }
});

document.getElementById("vault-secret-done").addEventListener("click", () => vaultSecretDialog.close());
closeOnBackdropClick(vaultSecretDialog);

scopeNameSaveBtn.addEventListener("click", async () => {
  const name = scopeNameInput.value.trim();
  if (!name || !scope) return;
  const r = await fetch(scopeConfigUrl(), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name, icon: scopeIconSelect.value }),
  });
  if (r.ok) {
    const updated = await r.json();
    scopeConfig.name = updated.name; // renderMembers() re-fetches anyway, but the page title below needs it now
    mainTitle.textContent = `${updated.name} — Settings`;
    await refreshNavLists(); // the new name (and icon) show up in the nav tree too
    renderMembers();
  } else {
    alert((await r.json()).detail || "Could not rename.");
  }
});

function escapeAttr(s) {
  return String(s).replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

let peopleCache = null; // GET /api/people — accounts here plus everyone metroon allows, merged by email
let peopleLoading = null;

// Who can be added as a member (see main.py's _people). Refetched each time
// Settings opens (forced) so someone who just signed in or was just allowed
// through metroon shows up without reloading the page; otherwise reused.
function loadPeople(force = false) {
  if (peopleLoading) return peopleLoading;
  if (peopleCache && !force) return Promise.resolve(peopleCache);
  peopleLoading = fetch("/api/people")
    .then((res) => (res.ok ? res.json() : peopleCache || []))
    .catch(() => peopleCache || [])
    .then((people) => {
      peopleCache = people;
      peopleLoading = null;
      // an open picker re-filters with the fresh list
      if (document.activeElement === addMemberInput) addMemberInput.dispatchEvent(new Event("input"));
      return people;
    });
  return peopleLoading;
}

// --- reusable "type to find a person" combobox ---------------------------
// One artifact behind every person-picker in the app: add-member,
// assigned-to, and transfer-ownership. It only ever renders/filters
// whatever candidate pool it's handed — project/kb membership
// (scopeConfig.members) and the metroon directory (GET /api/directory) are
// both already fetched from the server elsewhere, this doesn't re-fetch
// anything itself. A candidate is {id, primary, secondary?, avatarSeed, photo?}:
// `id` is what's handed to onSelect, `primary`/`secondary` are what's
// shown, `avatarSeed` is what avatarHTML() keys its photo/initials off of
// (or `photo`, for someone with no account here yet). getCandidates may
// return null while its list is still loading.
const userPickerRegistry = new WeakMap();

function attachUserPicker(input, { getCandidates, onSelect, maxResults = 8 }) {
  // pickUser() (see below) reattaches on the same <input> every time its
  // dialog opens — swap the live config instead of piling up a fresh menu
  // element and duplicate document-level listeners each time.
  const existing = userPickerRegistry.get(input);
  if (existing) {
    existing.getCandidates = getCandidates;
    existing.onSelect = onSelect;
    existing.maxResults = maxResults;
    return;
  }
  const config = { getCandidates, onSelect, maxResults };
  userPickerRegistry.set(input, config);

  const menu = document.createElement("div");
  menu.className = "user-picker-menu";
  menu.hidden = true;
  // A modal <dialog> lives in the browser's top layer, above everything else on
  // the page whatever its z-index — a menu appended to <body> would open behind
  // the editor/transfer dialogs and never be seen. Inside one, the menu has to
  // be a child of that dialog to be drawn over it (still position:fixed).
  (input.closest("dialog") || document.body).appendChild(menu);

  let activeIndex = -1;
  let currentMatches = [];

  function positionMenu() {
    const rect = input.getBoundingClientRect();
    menu.style.left = `${rect.left}px`;
    menu.style.width = `${Math.max(rect.width, 220)}px`;
    // the menu is position:fixed, so an input near the bottom of the
    // viewport (e.g. add-member, far down a long Settings page) would push
    // the list off-screen where it can't be scrolled to — open upward
    // instead when there's more room above, and cap the height either way
    const below = window.innerHeight - rect.bottom - 12;
    const above = rect.top - 12;
    const openUp = below < 160 && above > below;
    const room = Math.max(96, Math.min(240, openUp ? above : below));
    menu.style.maxHeight = `${room}px`;
    if (openUp) {
      menu.style.top = "auto";
      menu.style.bottom = `${window.innerHeight - rect.top + 4}px`;
    } else {
      menu.style.bottom = "auto";
      menu.style.top = `${rect.bottom + 4}px`;
    }
  }

  function closeMenu() {
    menu.hidden = true;
    activeIndex = -1;
  }

  function renderMenu() {
    const query = input.value.trim().toLowerCase();
    const pool = config.getCandidates();
    if (pool === null) {
      currentMatches = [];
      menu.innerHTML = '<div class="user-picker-empty">Loading people…</div>';
      positionMenu();
      menu.hidden = false;
      return;
    }
    currentMatches = (query
      ? pool.filter(
          (c) =>
            c.primary.toLowerCase().includes(query) ||
            (c.secondary || "").toLowerCase().includes(query) ||
            c.id.toLowerCase().includes(query)
        )
      : pool
    ).slice(0, config.maxResults);

    menu.innerHTML = currentMatches.length
      ? currentMatches
          .map(
            (c, i) =>
              `<div class="user-picker-option${i === activeIndex ? " active" : ""}" data-index="${i}">${c.photo ? `<span class="avatar avatar-photo"><img src="${escapeAttr(c.photo)}" alt="" /></span>` : avatarHTML(c.avatarSeed)}<span class="user-picker-text"><span>${escapeAttr(c.primary)}</span>${c.secondary ? `<span class="muted">${escapeAttr(c.secondary)}</span>` : ""}</span></div>`
          )
          .join("")
      : '<div class="user-picker-empty">No matches</div>';
    for (const el of menu.querySelectorAll(".user-picker-option")) {
      el.addEventListener("mousedown", (e) => {
        e.preventDefault(); // keep the input from blurring (and the menu closing) before the click registers
        selectMatch(Number(el.dataset.index));
      });
    }
    positionMenu();
    menu.hidden = false;
  }

  function selectMatch(i) {
    const candidate = currentMatches[i];
    if (!candidate) return;
    closeMenu();
    config.onSelect(candidate);
  }

  input.addEventListener("input", () => {
    activeIndex = -1;
    renderMenu();
  });
  input.addEventListener("focus", renderMenu);
  input.addEventListener("keydown", (e) => {
    if (menu.hidden) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      activeIndex = Math.min(activeIndex + 1, currentMatches.length - 1);
      renderMenu();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      activeIndex = Math.max(activeIndex - 1, 0);
      renderMenu();
    } else if (e.key === "Enter") {
      if (activeIndex >= 0) {
        e.preventDefault();
        selectMatch(activeIndex);
      }
    } else if (e.key === "Escape") {
      closeMenu();
    }
  });
  document.addEventListener("click", (e) => {
    if (e.target !== input && !menu.contains(e.target)) closeMenu();
  });
  window.addEventListener("resize", () => {
    if (!menu.hidden) positionMenu();
  });
  // #main (not the window) is what scrolls; capture catches any scroller.
  // Scrolling the menu's own list must not reposition or close it.
  window.addEventListener("scroll", (e) => {
    if (menu.hidden || menu.contains(e.target)) return;
    positionMenu();
  }, true);
}

// Current project/kb's members as picker candidates — the "is this person
// actually in that project" backend check the picker relies on is just
// scopeConfig itself, already fetched from GET .../config server-side.
function memberCandidates(excludeIds = []) {
  const members = scopeConfig ? Object.keys(scopeConfig.members) : [];
  return members
    .filter((u) => !excludeIds.includes(u))
    .map((u) => {
      const name = displayNameFor(u);
      return { id: u, primary: name, secondary: name !== u ? u : "", avatarSeed: u };
    });
}

attachUserPicker(headerAssignedAdd, {
  getCandidates: () => memberCandidates(currentItemMeta.assigned_to || []),
  onSelect: (candidate) => {
    currentItemMeta.assigned_to = [...(currentItemMeta.assigned_to || []), candidate.id];
    renderAssignedChips();
    saveHeader();
  },
});

// Who the "add member" field suggests: everyone in GET /api/people who
// isn't a member yet — people with an account here and people metroon
// allows who never signed in (added by email; the server makes their
// account). Named people first, then alphabetically.
function addMemberCandidates() {
  if (!peopleCache) return null;
  const members = new Set(scopeConfig ? Object.keys(scopeConfig.members) : []);
  return peopleCache
    .filter((p) => !(p.username && members.has(p.username)))
    .map((p) => ({
      id: p.username || p.email,
      primary: p.name || p.username || p.email,
      secondary: [p.name && p.username, p.email, !p.username && "hasn't used praxis yet"].filter(Boolean).join(" · "),
      avatarSeed: p.username || p.name || p.email,
      photo: p.photo || null,
      person: p,
    }))
    .sort((a, b) => (!!b.person.name - !!a.person.name) || a.primary.localeCompare(b.primary));
}

// --- a small reusable dialog wrapper around attachUserPicker, for the
// cases (transfer ownership) that need an explicit confirm step rather
// than picking straight into an inline field ---
const userPickDialog = document.getElementById("user-pick-dialog");
const userPickForm = document.getElementById("user-pick-form");
const userPickInput = document.getElementById("user-pick-input");
const userPickTitle = document.getElementById("user-pick-title");
const userPickConfirm = document.getElementById("user-pick-confirm");
const userPickStatus = document.getElementById("user-pick-status");
document.getElementById("user-pick-cancel").addEventListener("click", () => userPickDialog.close());

function pickUser({ title, getCandidates }) {
  return new Promise((resolve) => {
    userPickTitle.textContent = title;
    userPickInput.value = "";
    userPickStatus.textContent = "";
    userPickConfirm.disabled = true;
    let picked = null;

    attachUserPicker(userPickInput, {
      getCandidates,
      onSelect: (candidate) => {
        picked = candidate;
        userPickInput.value = candidate.primary;
        userPickConfirm.disabled = false;
      },
    });
    // typing again after picking someone invalidates that pick — they have
    // to choose again (from the list) before Confirm re-enables
    function onInput() {
      picked = null;
      userPickConfirm.disabled = true;
    }

    function onSubmit(e) {
      e.preventDefault();
      if (!picked) return;
      cleanup();
      userPickDialog.close();
      resolve(picked);
    }
    function onClose() {
      cleanup();
      resolve(null);
    }
    function cleanup() {
      userPickInput.removeEventListener("input", onInput);
      userPickForm.removeEventListener("submit", onSubmit);
      userPickDialog.removeEventListener("close", onClose);
    }
    userPickInput.addEventListener("input", onInput);
    userPickForm.addEventListener("submit", onSubmit);
    userPickDialog.addEventListener("close", onClose);
    userPickDialog.showModal();
    userPickInput.focus();
  });
}

// Adding a member: pick someone from the list (the field then shows their
// name), choose a role, Add. Without a pick, the typed text still works if
// it names exactly one person, or is an email; in dev mode, any username.
let pickedMember = null;
const addMemberInput = document.getElementById("add-member-input");
const addMemberStatus = document.getElementById("add-member-status");
const addMemberBtn = addMemberForm.querySelector('button[type="submit"]');
addMemberInput.addEventListener("focus", () => loadPeople());
addMemberInput.addEventListener("input", (e) => {
  if (e.isTrusted) pickedMember = null; // typing after a pick starts over
  addMemberStatus.textContent = "";
});
attachUserPicker(addMemberInput, {
  getCandidates: addMemberCandidates,
  maxResults: 50, // the whole list scrolls; typing narrows it
  onSelect: (candidate) => {
    pickedMember = candidate.person;
    addMemberInput.value = candidate.primary;
    addMemberStatus.textContent = "";
  },
});

function typedMember(text) {
  const t = text.trim().toLowerCase();
  if (!t) return null;
  const pool = (addMemberCandidates() || []).map((c) => c.person);
  const exact = pool.filter((p) => [p.username, p.email, p.name].some((v) => (v || "").toLowerCase() === t));
  if (exact.length === 1) return exact[0];
  if (t.includes("@")) return { email: t };
  if (authMode === "dev") return { username: t };
  return null;
}

addMemberForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!scope) return;
  const person = pickedMember || typedMember(addMemberInput.value);
  if (!person) {
    addMemberStatus.textContent = "Pick someone from the list.";
    addMemberInput.focus();
    return;
  }
  const role = document.getElementById("add-member-role").value;
  addMemberBtn.disabled = true;
  addMemberStatus.textContent = "Adding…";
  const res = await fetch(scopeMembersUrl(), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(person.username ? { username: person.username, role } : { email: person.email, role }),
  });
  addMemberBtn.disabled = false;
  if (res.ok) {
    const { username } = await res.json();
    addMemberInput.value = "";
    addMemberStatus.textContent = "";
    pickedMember = null;
    await renderMembers();
    showToast(`Added ${displayNameFor(username)} as ${role}.`);
  } else {
    addMemberStatus.textContent = (await res.json().catch(() => ({}))).detail || "Could not add member.";
  }
});

for (const btn of homeFilter.querySelectorAll("button")) {
  btn.addEventListener("click", () => {
    homeBucket = btn.dataset.bucket;
    for (const b of homeFilter.querySelectorAll("button")) b.classList.toggle("active", b === btn);
    renderHome();
  });
}

// today/this-week/others, based on the browser's local date — due_date is
// a plain YYYY-MM-DD with no time/timezone of its own
function dateBucket(dueDate) {
  if (!dueDate) return "others";
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const due = new Date(dueDate + "T00:00:00");
  const diffDays = Math.round((due - today) / 86400000);
  if (diffDays === 0) return "today";
  if (diffDays > 0 && diffDays <= 6) return "this_week";
  return "others";
}

// Personal tasks live inside Home itself, not as a project in the sidebar
// (see config.is_personal_project) — this is the one button that creates
// one, since there's no project screen to reach a "+ New" button from.
async function addPersonalTask() {
  const res = await fetch("/api/me/personal-project");
  if (!res.ok) return;
  const personal = await res.json();
  scope = { type: "project", slug: personal.slug };
  contentFilter = "tasks";
  openCreateDialog({ type: "task" });
}

async function openTaskInProject(project, taskId) {
  scope = { type: "project", slug: project };
  contentFilter = "tasks";
  const cfgRes = await fetch(`/api/projects/${project}/config`);
  scopeConfig = cfgRes.ok ? await cfgRes.json() : null;
  await loadItems();
  openItem(taskId);
}

async function renderHome() {
  homeView.innerHTML = "<p>Loading…</p>";
  await refreshHomeState();
  if (homeBucket === null) homeBucket = nowData.items.length ? "now" : "today";
  for (const b of homeFilter.querySelectorAll("button")) b.classList.toggle("active", b.dataset.bucket === homeBucket);

  homeView.innerHTML = "";
  if (homeBucket === "requests") {
    renderRequestsTab();
    return;
  }
  if (homeBucket === "to_close") {
    renderToCloseTab();
    return;
  }

  const addRow = document.createElement("div");
  addRow.id = "home-add-personal-task";
  addRow.innerHTML = `<button type="button" class="btn-tonal" id="add-personal-task-btn">+ Add personal task</button>`;
  homeView.appendChild(addRow);
  document.getElementById("add-personal-task-btn").addEventListener("click", addPersonalTask);

  if (homeBucket === "now") {
    renderNowTab();
    return;
  }

  const res = await fetch("/api/me/tasks");
  if (!res.ok) {
    homeView.innerHTML = "<p>Could not load your tasks.</p>";
    return;
  }
  const groups = await res.json();

  const filteredGroups = groups
    .map((g) => ({ project: g.project, name: g.name, tasks: g.tasks.filter((t) => dateBucket(t.due_date) === homeBucket) }))
    .filter((g) => g.tasks.length);
  if (!filteredGroups.length) {
    await renderHomeEmptyState(homeView, groups);
    return;
  }
  for (const group of filteredGroups) {
    const section = document.createElement("div");
    section.className = "home-project-group";
    section.innerHTML = `<h2>${group.name || group.project}</h2>`;
    for (const task of sortByPriority(group.tasks)) {
      const card = document.createElement("div");
      card.className = "item-card";
      const dueBit = task.due_date ? `<span class="item-meta">due ${task.due_date}</span>` : "";
      card.innerHTML = `<span class="item-title">${task.title || task.id}</span>${dueBit}` +
        badgesRowHTML(task) + peopleRowHTML(task);
      card.appendChild(makeCardActions(group.project, task));
      card.addEventListener("click", () => openTaskInProject(group.project, task.id));
      section.appendChild(card);
    }
    homeView.appendChild(section);
  }
}

// Investigations this person owns whose tasks are all done: time to write
// the outcome report and close them (research workflow only).
function renderToCloseTab() {
  if (!toCloseData.length) {
    homeView.innerHTML = '<p class="muted">No investigation waiting to be closed.</p>';
    return;
  }
  const intro = document.createElement("p");
  intro.className = "muted";
  intro.textContent = "Every task of these investigations is done — fill in the outcome report and close them.";
  homeView.appendChild(intro);
  for (const group of toCloseData) {
    const section = document.createElement("div");
    section.className = "home-project-group";
    section.innerHTML = `<h2>${escapeAttr(group.name || group.project)}</h2>`;
    for (const inv of group.tasks) {
      const card = document.createElement("div");
      card.className = "item-card";
      card.innerHTML = `<span class="item-title">${escapeAttr(inv.title || inv.id)}</span>` +
        (inv.hypothesis ? `<span class="research-line"><span class="material-symbols-outlined" aria-hidden="true">science</span> ${escapeAttr(inv.hypothesis)}</span>` : "") +
        `<span class="research-line"><span class="material-symbols-outlined" aria-hidden="true">checklist</span> ${inv.tasks_done}/${inv.tasks_done} tasks done</span>`;
      card.addEventListener("click", () => openTaskInProject(group.project, inv.id));
      section.appendChild(card);
    }
    homeView.appendChild(section);
  }
}

// --- Now: a private, per-person focus list (see app/state_db.py) ---

const nowKey = (project, taskId) => `${project}/${taskId}`;
const nowKeys = () => new Set(nowData.items.map((i) => nowKey(i.project, i.task.id)));

async function refreshNow() {
  const res = await fetch("/api/me/now");
  if (res.ok) nowData = await res.json();
}

async function refreshToClose() {
  const res = await fetch("/api/me/to-close");
  if (res.ok) toCloseData = await res.json();
}

async function refreshRequests() {
  const res = await fetch("/api/me/requests");
  if (res.ok) requestsData = await res.json();
}

function setBadge(el, count) {
  el.hidden = !count;
  el.textContent = count || "";
}

function updateHomeBadges() {
  setBadge(document.getElementById("badge-now"), nowData.items.length);
  setBadge(document.getElementById("badge-requests"), requestsData.attention);
  const toClose = toCloseData.reduce((n, g) => n + g.tasks.length, 0);
  setBadge(document.getElementById("badge-to-close"), toClose);
  // only someone with an investigation to close ever sees this tab
  document.getElementById("home-to-close-tab").hidden = !toClose && homeBucket !== "to_close";
}

async function refreshHomeState() {
  await Promise.all([refreshNow(), refreshRequests(), refreshToClose()]);
  updateHomeBadges();
}

// The buttons in a task card's corner: Now, and delete for the task's owner
// (the only one the server lets delete it). `canEdit` is false for a guest
// of the current project; on Home it isn't known, and the server decides.
function makeCardActions(project, task, canEdit = true) {
  const box = document.createElement("div");
  box.className = "card-actions";
  box.appendChild(makeNowButton(project, task.id));
  if (canEdit && task.owner === currentUser()) box.appendChild(makeDeleteTaskButton(project, task));
  return box;
}

function makeDeleteTaskButton(project, task) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "btn-icon card-delete-btn";
  btn.title = "Delete this task";
  btn.setAttribute("aria-label", "Delete this task");
  btn.innerHTML = '<span class="material-symbols-outlined" aria-hidden="true">delete</span>';
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    deleteTaskFromCard(project, task);
  });
  return btn;
}

async function deleteTaskFromCard(project, task) {
  const title = task.title || task.id;
  if (!confirm(`Delete "${title}"? This can't be undone.`)) return;
  const res = await fetch(`/api/projects/${encodeURIComponent(project)}/items/${encodeURIComponent(task.id)}`, { method: "DELETE" });
  if (!res.ok) {
    showToast((await res.json().catch(() => ({}))).detail || "Could not delete the task.", "error");
    return;
  }
  showToast(`Deleted "${title}".`);
  // Now and Home drop it on their next read; the open list reloads too
  await refreshHomeState();
  if (scope && scope.type === "project" && scope.slug === project) await loadItems();
  else renderCurrentView();
}

function makeNowButton(project, taskId) {
  const btn = document.createElement("button");
  btn.type = "button";
  const active = nowKeys().has(nowKey(project, taskId));
  btn.className = "btn-icon now-btn" + (active ? " active" : "");
  const label = active ? "Take out of Now" : "Do this now";
  btn.title = label;
  btn.setAttribute("aria-label", label);
  btn.innerHTML = '<span class="material-symbols-outlined" aria-hidden="true">timer</span>';
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleNow(project, taskId);
  });
  return btn;
}

async function toggleNow(project, taskId) {
  const inNow = nowKeys().has(nowKey(project, taskId));
  const res = inNow
    ? await fetch(`/api/me/now/${encodeURIComponent(project)}/${encodeURIComponent(taskId)}`, { method: "DELETE" })
    : await fetch("/api/me/now", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ project, task_id: taskId }),
      });
  if (!res.ok) {
    showToast((await res.json()).detail || "Could not update Now.", "error");
    return;
  }
  nowData = await res.json();
  updateHomeBadges();
  if (inNow) showToast("Taken out of Now.");
  else if (nowData.items.length > nowData.soft_limit) showToast(`Added to Now — that's ${nowData.items.length} things in focus.`);
  else showToast("Added to Now.");
  updateEditorNowButton();
  renderCurrentView();
}

function sinceText(iso) {
  const started = new Date(iso);
  if (isNaN(started)) return "";
  const mins = Math.max(0, Math.round((Date.now() - started.getTime()) / 60000));
  const time = started.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const sameDay = started.toDateString() === new Date().toDateString();
  const elapsed = mins < 60 ? `${mins} min` : mins < 1440 ? `${Math.floor(mins / 60)} h ${mins % 60} min` : `${Math.floor(mins / 1440)} d`;
  return `since ${sameDay ? time : started.toLocaleDateString() + " " + time} · ${elapsed}`;
}

function statusChipHTML(status, color) {
  const style = color ? ` style="background:${color};color:${readableTextOn(color)}"` : "";
  return `<span class="badge badge-status"${style}>${escapeAttr(status || "")}</span>`;
}

async function moveNowItem(index, delta) {
  const items = nowData.items.slice();
  const target = index + delta;
  if (target < 0 || target >= items.length) return;
  [items[index], items[target]] = [items[target], items[index]];
  const res = await fetch("/api/me/now/order", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ items: items.map((i) => ({ project: i.project, task_id: i.task.id })) }),
  });
  if (res.ok) {
    nowData = await res.json();
    renderHome();
  }
}

function renderNowTab() {
  const { items, soft_limit } = nowData;
  if (items.length > soft_limit) {
    const banner = document.createElement("div");
    banner.className = "now-banner";
    banner.textContent = `${items.length} things in focus — try to keep it to ${soft_limit} or fewer.`;
    homeView.appendChild(banner);
  }
  if (!items.length) {
    const empty = document.createElement("p");
    empty.className = "now-empty";
    empty.textContent = "Nothing in focus. Use the stopwatch on any task to put it here — this list is only yours.";
    homeView.appendChild(empty);
    return;
  }
  items.forEach((entry, i) => {
    const card = document.createElement("div");
    card.className = "now-card" + (entry.archived ? " archived" : "");
    card.innerHTML =
      `<div class="now-card-head"><span class="now-card-title">${escapeAttr(entry.task.title || entry.task.id)}</span>` +
      `<span class="now-card-project">${escapeAttr(entry.project_name)}</span>${priorityBadgeHTML(entry.task)}${statusChipHTML(entry.task.status, entry.status_color)}</div>`;
    card.querySelector(".now-card-title").addEventListener("click", () => openTaskInProject(entry.project, entry.task.id));

    const foot = document.createElement("div");
    foot.className = "now-card-foot";
    const since = document.createElement("span");
    since.textContent = sinceText(entry.started_at);
    const spacer = document.createElement("span");
    spacer.className = "spacer";
    foot.append(since, spacer);
    const iconBtn = (icon, title, handler, disabled = false) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "btn-icon";
      b.title = title;
      b.setAttribute("aria-label", title);
      b.disabled = disabled;
      b.innerHTML = `<span class="material-symbols-outlined" aria-hidden="true">${icon}</span>`;
      b.addEventListener("click", handler);
      return b;
    };
    foot.append(
      iconBtn("arrow_upward", "Move up", () => moveNowItem(i, -1), i === 0),
      iconBtn("arrow_downward", "Move down", () => moveNowItem(i, 1), i === items.length - 1),
      iconBtn("check", "Take out of Now", async () => {
        await toggleNow(entry.project, entry.task.id);
      })
    );
    card.appendChild(foot);
    homeView.appendChild(card);
  });
}

// --- status-change requests: only the owner ever writes a task's header, so
// an assigned person asks and the owner accepts or rejects (state_db.py) ---

async function requestAction(url, options, doneMessage) {
  const res = await fetch(url, options);
  if (!res.ok) {
    showToast((await res.json()).detail || "That didn't work.", "error");
    await refreshRequests();
  } else {
    requestsData = await res.json();
    if (doneMessage) showToast(doneMessage);
  }
  updateHomeBadges();
  renderHome();
}

function requestCard(r, kind) {
  const card = document.createElement("div");
  card.className = "request-card" + (r.state === "rejected" ? " rejected" : "");
  const who = kind === "received" ? `${escapeAttr(displayNameFor(r.requester))} asks` : `You asked ${escapeAttr(displayNameFor(r.owner || ""))}`;
  card.innerHTML =
    `<span class="request-title">${escapeAttr(r.task.title || r.task.id)} <span class="now-card-project">· ${escapeAttr(r.project_name)}</span></span>` +
    `<div class="request-line">${who}: ${statusChipHTML(r.from_status, null)} <span class="material-symbols-outlined" aria-hidden="true">arrow_forward</span> ${statusChipHTML(r.to_status, r.to_status_color)}` +
    (r.task.status !== r.from_status ? ` <span>(now ${statusChipHTML(r.task.status, r.status_color)})</span>` : "") + `</div>` +
    (r.note ? `<div class="request-note">“${escapeAttr(r.note)}”</div>` : "") +
    (r.state === "rejected" ? `<div class="request-note">Rejected${r.decision_note ? `: ${escapeAttr(r.decision_note)}` : "."}</div>` : "");
  card.querySelector(".request-title").addEventListener("click", () => openTaskInProject(r.project, r.task.id));
  const actions = document.createElement("div");
  actions.className = "request-actions";
  const btn = (label, cls, handler) => {
    const b = document.createElement("button");
    b.type = "button";
    if (cls) b.className = cls;
    b.textContent = label;
    b.addEventListener("click", handler);
    actions.appendChild(b);
  };
  const base = `/api/me/requests/${r.id}`;
  if (kind === "received") {
    btn("Reject", "", () => {
      const reason = prompt("Reason (optional):", "");
      if (reason === null) return;
      requestAction(`${base}/reject`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ note: reason }) }, "Request rejected.");
    });
    btn("Accept", "btn-primary", () => requestAction(`${base}/accept`, { method: "POST" }, `Moved to ${r.to_status}.`));
  } else if (r.state === "rejected") {
    btn("Dismiss", "", () => requestAction(base, { method: "DELETE" }, ""));
  } else {
    btn("Cancel request", "", () => requestAction(base, { method: "DELETE" }, "Request cancelled."));
  }
  card.appendChild(actions);
  return card;
}

function renderRequestsTab() {
  const section = (title, list, kind, empty) => {
    const wrap = document.createElement("div");
    wrap.className = "request-section";
    wrap.innerHTML = `<h2>${title} (${list.length})</h2>`;
    if (!list.length) {
      const p = document.createElement("p");
      p.className = "now-empty";
      p.textContent = empty;
      wrap.appendChild(p);
    }
    for (const r of list) wrap.appendChild(requestCard(r, kind));
    homeView.appendChild(wrap);
  };
  section("Received", requestsData.received, "received", "Nobody is asking you to change a status.");
  section("Sent", requestsData.sent, "sent", "You haven't asked anyone to change a status.");
}

// the editor's own controls for both features
const nowBtn = document.getElementById("now-btn");
const statusRequestRow = document.getElementById("status-request-row");
const statusRequestBtn = document.getElementById("status-request-btn");
const statusRequestNote = document.getElementById("status-request-note");
const statusRequestDialog = document.getElementById("status-request-dialog");
const statusRequestSelect = document.getElementById("status-request-select");
const statusRequestText = document.getElementById("status-request-text");

function updateEditorNowButton() {
  const isTask = !!(currentItemMeta && currentItemMeta.type === "task" && scope && scope.type === "project" && currentId);
  nowBtn.hidden = !isTask;
  if (!isTask) return;
  const active = nowKeys().has(nowKey(scope.slug, currentId));
  nowBtn.classList.toggle("active", active);
  const label = active ? "Take out of Now" : "Do this now";
  nowBtn.title = label;
  nowBtn.setAttribute("aria-label", label);
}

nowBtn.addEventListener("click", () => {
  if (currentId && scope && scope.type === "project") toggleNow(scope.slug, currentId);
});

async function updateStatusRequestControls(meta, canEditHeader) {
  const canAsk = meta.type === "task" && !canEditHeader && scope && scope.type === "project" && (meta.assigned_to || []).includes(currentUser());
  statusRequestRow.hidden = !canAsk;
  statusRequestNote.hidden = true;
  if (!canAsk) return;
  await refreshRequests();
  const pending = requestsData.sent.find((r) => r.project === scope.slug && r.task.id === meta.id);
  statusRequestNote.hidden = !pending;
  if (pending) {
    statusRequestNote.textContent = pending.state === "rejected" ? `Rejected: → ${pending.to_status}` : `Requested: → ${pending.to_status}`;
  }
  statusRequestBtn.lastChild.textContent = pending && pending.state === "pending" ? " Change request…" : " Ask owner to change…";
}

statusRequestBtn.addEventListener("click", () => {
  const current = currentItemMeta.status;
  statusRequestSelect.innerHTML = statusesFor(effectiveKind(currentItemMeta))
    .filter((st) => st !== current)
    .map((st) => `<option value="${st}">${st}</option>`)
    .join("");
  document.getElementById("status-request-intro").textContent = `${displayNameFor(currentItemMeta.owner)} owns this task and decides its status. Now: ${current}.`;
  statusRequestText.value = "";
  statusRequestDialog.showModal();
});
document.getElementById("status-request-cancel").addEventListener("click", () => statusRequestDialog.close());
closeOnBackdropClick(statusRequestDialog);
document.getElementById("status-request-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const res = await fetch(`/api/projects/${scope.slug}/items/${currentId}/status-requests`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ to_status: statusRequestSelect.value, note: statusRequestText.value }),
  });
  if (res.ok) {
    requestsData = await res.json();
    statusRequestDialog.close();
    showToast(`Request sent to ${displayNameFor(currentItemMeta.owner)}.`);
    updateStatusRequestControls(currentItemMeta, false);
  } else {
    showToast((await res.json()).detail || "Could not send the request.", "error");
  }
});

// counters stay fresh without a live channel: refetch when the tab regains focus
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && currentView === "home" && sessionUser) renderHome();
});

// F01: A fresh login (or an empty due-date bucket) used to show a bare
// "Nothing here." even with projects and note bases populated in the
// sidebar, so the app read as empty/broken. Instead, name the due-date
// filter and surface the workspace the person actually has as quick-access
// cards. (Recent-notes / last-touched shortcuts still need a dedicated
// backend endpoint — see review F01.)
async function renderHomeEmptyState(container, taskGroups) {
  const hasAnyTasks = (taskGroups || []).some((g) => (g.tasks || []).length);
  const [pRes, kRes] = await Promise.all([
    fetch("/api/projects"),
    fetch("/api/knowledge-bases"),
  ]);
  const projects = pRes.ok ? await pRes.json() : [];
  const kbs = kRes.ok ? await kRes.json() : [];

  const note = document.createElement("p");
  note.className = "home-empty-note";
  note.textContent = hasAnyTasks
    ? "Nothing due in this window \u2014 your other tasks live under their projects."
    : "No tasks are assigned to you yet.";
  container.appendChild(note);

  const makeGroup = (title, items, icon, onOpen) => {
    if (!items.length) return;
    const grp = document.createElement("div");
    grp.className = "home-project-group";
    grp.innerHTML = `<h2>${title}</h2>`;
    const grid = document.createElement("div");
    grid.className = "home-quick-grid";
    for (const it of items) {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "home-quick-card";
      card.innerHTML =
        `<span class="material-symbols-outlined" aria-hidden="true">${icon}</span>` +
        `<span class="home-quick-name">${it.name || it.slug}</span>`;
      card.addEventListener("click", () => onOpen(it));
      grid.appendChild(card);
    }
    grp.appendChild(grid);
    container.appendChild(grp);
  };

  makeGroup("Projects", projects, "science", (p) => selectScope("project", p.slug, "tasks"));
  makeGroup("Note bases", kbs, "menu_book", (k) => selectScope("kb", k.slug, "knowledge"));

  if (!projects.length && !kbs.length) {
    const hint = document.createElement("p");
    hint.className = "home-empty-note";
    hint.textContent = "Create a project or note base from the sidebar to get started.";
    container.appendChild(hint);
  }
}

// --- list / kanban views ---

async function loadItems() {
  if (!scope) return;
  const res = await fetch(itemsBaseUrl());
  if (!res.ok) {
    itemsCache = [];
    listView.innerHTML = "";
    return;
  }
  itemsCache = await res.json();
  if (isNotesContext()) await loadNoteFolders();
  renderCurrentView();
}

function renderCurrentView() {
  if (currentView === "home") renderHome();
  else if (currentView === "kanban") renderKanban();
  else if (currentView === "members") renderMembers();
  else if (currentView === "notes-list") renderNotesList();
  else if (currentView === "notes-grid") renderNotesGrid();
  else renderListView();
}

// --- avatars: a real photo when the user has set one (see the profile
// dialog); otherwise the initials-in-a-circle placeholder ---

function avatarColor(name) {
  let hash = 0;
  for (let i = 0; i < name.length; i++) hash = name.charCodeAt(i) + ((hash << 5) - hash);
  return `hsl(${Math.abs(hash) % 360}, 55%, 42%)`;
}

function initialsFor(username) {
  const displayName = displayNameFor(username);
  const parts = displayName.trim().split(/\s+/);
  return parts.length > 1
    ? (parts[0][0] + parts[parts.length - 1][0]).toUpperCase()
    : displayName.slice(0, 2).toUpperCase();
}

function avatarHTML(name, extraClass) {
  const profile = userProfiles[name];
  const title = profile && profile.full_name ? `${profile.full_name} (${name})` : name;
  if (profile && profile.photo) {
    return `<span class="avatar avatar-photo ${extraClass || ""}" title="${title}"><img src="${profile.photo}" alt="${name}" /></span>`;
  }
  return `<span class="avatar ${extraClass || ""}" style="background:${avatarColor(name)}" title="${title}">${initialsFor(name)}</span>`;
}

function peopleHTML(item) {
  let html = "";
  if (item.owner) html += avatarHTML(item.owner, "avatar-owner");
  if (item.assigned_to && item.assigned_to.length) {
    html += `<span class="avatar-stack">${item.assigned_to.map((n) => avatarHTML(n)).join("")}</span>`;
  }
  return html;
}

function peopleRowHTML(item) {
  const html = peopleHTML(item);
  return html ? `<div class="card-people-row">${html}</div>` : "";
}

// Per-status color (config.status_color server-side) — null for a kb
// scope, which has no statuses/status_colors at all, or before scopeConfig
// has loaded; either way the caller falls back to the plain CSS class.
// "Show archived" is a per-viewer preference (this browser, this project),
// not project config — the archived flag itself is what the admin sets.
function showArchivedKey() {
  return `praxis.showArchived.${scope ? scope.slug : ""}`;
}
function showArchivedOn() {
  try { return localStorage.getItem(showArchivedKey()) === "1"; } catch (e) { return false; }
}
// Research workflow (see docs/design/schema.md#research-workflow): a
// project with `research` on splits its tasks into three kinds, each with
// its own board and status list. Anywhere else every task is a plain task.
function isResearchScope() {
  return !!(scope && scope.type === "project" && scopeConfig && scopeConfig.research);
}
function itemKind(item) {
  return ["investigation", "task", "artifact"].includes(item.kind) ? item.kind : "task";
}
function effectiveKind(item) {
  return isResearchScope() ? itemKind(item) : "task";
}
// the kind the current board shows
function boardKind() {
  return isResearchScope() ? BOARD_KINDS[contentFilter] || "task" : "task";
}
function boardTasks() {
  return itemsCache.filter((i) => i.type === "task" && effectiveKind(i) === boardKind());
}
function statusesFor(kind) {
  if (!scopeConfig) return [];
  if (isResearchScope() && scopeConfig.kinds) return scopeConfig.kinds[kind].statuses;
  return scopeConfig.statuses || [];
}
function isArchivedStatus(status, kind = boardKind()) {
  if (!scopeConfig) return false;
  const archived = isResearchScope() && scopeConfig.kinds ? scopeConfig.kinds[kind].archived_statuses : scopeConfig.archived_statuses;
  return (archived || []).includes(status);
}
function visibleStatuses(kind = boardKind()) {
  if (!(scope && scope.type === "project" && scopeConfig)) return [];
  const all = statusesFor(kind);
  return showArchivedOn() ? all : all.filter((s) => !isArchivedStatus(s, kind));
}
const investigations = () => itemsCache.filter((i) => i.type === "task" && itemKind(i) === "investigation");
const itemTitle = (id) => {
  const item = itemsCache.find((i) => i.id === id);
  return item ? item.title || item.id : id;
};

// One extra line on a card, for what the kind is about: an investigation's
// hypothesis and how many of its tasks are done; a task's investigation (or
// a warning when it has none); an artifact's type and evidence count.
function researchLineHTML(item) {
  if (!isResearchScope() || item.type !== "task") return "";
  const kind = itemKind(item);
  const line = (icon, text) => `<span class="research-line"><span class="material-symbols-outlined" aria-hidden="true">${icon}</span> ${escapeAttr(text)}</span>`;
  if (kind === "investigation") {
    const tasks = itemsCache.filter((i) => i.type === "task" && itemKind(i) === "task" && i.parent === item.id);
    const doneStatus = statusesFor("task").slice(-1)[0];
    const done = tasks.filter((t) => t.status === doneStatus).length;
    return (item.hypothesis ? line("science", item.hypothesis) : "") +
      line("checklist", tasks.length ? `${done}/${tasks.length} tasks done` : "no tasks yet");
  }
  if (kind === "task") {
    const parent = itemsCache.find((i) => i.id === item.parent);
    return parent && itemKind(parent) === "investigation" ? line("subdirectory_arrow_right", parent.title || parent.id) : "";
  }
  const evidence = (item.evidence || []).length;
  return line("inventory_2", `${ARTIFACT_LABELS[item.artifact_type] || "No type"} · ${evidence} investigation${evidence === 1 ? "" : "s"}`);
}

function isOrphanTask(item) {
  if (!isResearchScope() || item.type !== "task" || itemKind(item) !== "task") return false;
  const parent = itemsCache.find((i) => i.id === item.parent);
  return !parent || itemKind(parent) !== "investigation";
}

function statusColorFor(status) {
  return (scopeConfig && scopeConfig.status_colors && scopeConfig.status_colors[status]) || null;
}

// Picks readable text (this app's own on-surface dark, or white) for an
// arbitrary background hex — covers both the curated pastel defaults and
// whatever a project admin picks via the color input, without needing a
// paired "on-color" stored alongside every custom color.
function readableTextOn(hexColor) {
  const hex = hexColor.replace("#", "");
  const r = parseInt(hex.slice(0, 2), 16);
  const g = parseInt(hex.slice(2, 4), 16);
  const b = parseInt(hex.slice(4, 6), 16);
  const luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255;
  return luminance > 0.6 ? "#1c1b1f" : "#ffffff";
}

// Task priority, most urgent first — that order is also the sort order inside
// every bucket (Home tabs, List sections, Kanban columns); a task with none
// set sorts after all of them. Mirrors config.PRIORITIES server-side.
const PRIORITIES = [
  { value: "urgent", label: "Urgent" },
  { value: "high", label: "High" },
  { value: "normal", label: "Normal" },
  { value: "low", label: "Low" },
];
const PRIORITY_RANK = Object.fromEntries(PRIORITIES.map((p, i) => [p.value, i]));
const priorityRank = (task) => (task.priority in PRIORITY_RANK ? PRIORITY_RANK[task.priority] : PRIORITIES.length);
// stable: tasks of equal priority keep the order they already had
const sortByPriority = (tasks) => tasks.slice().sort((a, b) => priorityRank(a) - priorityRank(b));
const priorityOptionsHTML = (selected) =>
  '<option value="">— none —</option>' +
  PRIORITIES.map((p) => `<option value="${p.value}"${p.value === selected ? " selected" : ""}>${p.label}</option>`).join("");

function priorityBadgeHTML(task) {
  const p = PRIORITIES.find((x) => x.value === task.priority);
  if (!p) return "";
  return `<span class="badge badge-priority priority-${p.value}" title="Priority: ${p.label}">` +
    `<span class="material-symbols-outlined" aria-hidden="true">flag</span>${p.label}</span>`;
}

function badgesHTML(item) {
  const badges = [];
  if (isOrphanTask(item)) badges.push('<span class="badge badge-orphan" title="Every task must belong to an investigation">no investigation</span>');
  if (item.priority) badges.push(priorityBadgeHTML(item));
  if (item.status) {
    const bg = statusColorFor(item.status);
    const style = bg ? ` style="background:${bg};color:${readableTextOn(bg)}"` : "";
    badges.push(`<span class="badge badge-status"${style}>${item.status}</span>`);
  }
  for (const tag of item.tags || []) badges.push(`<span class="badge">${tag}</span>`);
  return badges.join("");
}

function badgesRowHTML(item) {
  const html = badgesHTML(item);
  return html ? `<div class="card-meta-row">${html}</div>` : "";
}

function makeItemCard(item, canEdit) {
  const card = document.createElement("div");
  card.className = "item-card";
  const dueBit = item.due_date ? `<span class="item-meta">due ${item.due_date}</span>` : "";
  card.innerHTML = `<span class="item-title">${item.title || item.id}</span>${dueBit}` +
    researchLineHTML(item) + badgesRowHTML(item) + peopleRowHTML(item);
  card.addEventListener("click", () => openItem(item.id));
  if (item.type === "task" && scope && scope.type === "project") card.appendChild(makeCardActions(scope.slug, item, canEdit));
  // only a task's owner can move it between statuses (the server refuses
  // anyone else), so only the owner's cards are draggable
  if (item.type === "task" && canEdit && item.owner === currentUser()) {
    card.draggable = true;
    card.addEventListener("dragstart", (e) => {
      card.classList.add("dragging");
      e.dataTransfer.setData("text/plain", item.id);
    });
    card.addEventListener("dragend", () => card.classList.remove("dragging"));
  }
  return card;
}

async function renderListView() {
  listView.innerHTML = "";
  const canEdit = currentRoleForScope() !== "guest";

  const statuses = visibleStatuses();
  const tasks = boardTasks();
  const addLabel = isResearchScope() ? `+ Add ${KIND_LABELS[boardKind()]}` : "+ Add task";
  for (const status of statuses) {
    const section = document.createElement("div");
    section.className = "status-section";
    const archived = isArchivedStatus(status);
    if (archived) section.classList.add("status-archived");
    const inStatus = tasks.filter((t) => t.status === status);
    section.innerHTML = `<h2>${status}${archived ? " · archived" : ""} (${inStatus.length})</h2>`;
    // F06: reuse the same status colour and the same full-band weight the
    // Kanban column header uses (not just a thin accent), so List and
    // Kanban read as one dataset, only reorganized.
    const _statusColor = statusColorFor(status);
    if (_statusColor) {
      section.style.setProperty("--status-color", _statusColor);
      section.style.setProperty("--status-text-color", readableTextOn(_statusColor));
      section.classList.add("has-status-color");
    }
    for (const task of sortByPriority(inStatus)) section.appendChild(makeItemCard(task, canEdit));

    if (canEdit) {
      const addRow = document.createElement("div");
      addRow.className = "status-add-row";
      addRow.textContent = addLabel;
      addRow.addEventListener("click", () => openCreateDialog({ status }));
      section.appendChild(addRow);

      section.addEventListener("dragover", (e) => {
        e.preventDefault();
        section.classList.add("drag-over");
      });
      section.addEventListener("dragleave", () => section.classList.remove("drag-over"));
      section.addEventListener("drop", async (e) => {
        e.preventDefault();
        section.classList.remove("drag-over");
        const taskId = e.dataTransfer.getData("text/plain");
        await moveTaskToStatus(taskId, status);
      });
    }

    listView.appendChild(section);
  }
}

// --- notes: List (Drive-style columns) / Grid (Drive-style tiles),
// organized into real folders on disk under knowledge/ (see _list_folders
// server-side) — folders are navigated in-place, not a separate route ---

function directSubfolders() {
  const prefix = currentNoteFolder ? `${currentNoteFolder}/` : "";
  return notesFoldersCache
    .filter((f) => (currentNoteFolder ? f.path.startsWith(prefix) && !f.path.slice(prefix.length).includes("/") : !f.path.includes("/")))
    .sort((a, b) => a.path.localeCompare(b.path));
}

function attachmentsBaseUrl() {
  if (!scope) return null;
  return scope.type === "project" ? `/api/projects/${scope.slug}/attachments` : `/api/knowledge-bases/${scope.slug}/attachments`;
}

function attachmentUrl(att) {
  return `${attachmentsBaseUrl()}/${encodeURIComponent(att.filename)}?folder=${encodeURIComponent(att.folder)}`;
}

function attachmentIconFor(filename) {
  return filename.toLowerCase().endsWith(".pdf") ? "picture_as_pdf" : "image";
}

async function loadNoteAttachments() {
  if (!attachmentsBaseUrl()) {
    notesAttachmentsCache = [];
    return;
  }
  const res = await fetch(`${attachmentsBaseUrl()}?folder=${encodeURIComponent(currentNoteFolder)}`);
  notesAttachmentsCache = res.ok ? await res.json() : [];
}

function attachmentsInCurrentFolder() {
  return notesAttachmentsCache.slice().sort((a, b) => a.filename.localeCompare(b.filename));
}

// Native browser viewer (no library), embedded in an in-app dialog instead
// of navigating away — the ask was specifically "opens as a window inside",
// not a new tab. iframe already renders a PDF with the browser's own
// built-in viewer; an <img> does the same for an image.
function openAttachmentViewer(att) {
  if (attachmentIconFor(att.filename) === "picture_as_pdf") {
    openPdfReader(att);
    return;
  }
  const url = attachmentUrl(att);
  attachmentViewerBody.innerHTML =
    attachmentIconFor(att.filename) === "picture_as_pdf"
      ? `<iframe src="${url}" title="${escapeAttr(att.filename)}" allowfullscreen></iframe>`
      : `<img src="${url}" alt="${escapeAttr(att.filename)}" />`;
  attachmentViewerDialog.showModal();
}

attachmentViewerCloseBtn.addEventListener("click", () => attachmentViewerDialog.close());
closeOnBackdropClick(attachmentViewerDialog);

// --- PDF reader: the PDF on the left; on the right its reference in Google
// Scholar's style and the reading notes (fichamento). Both live in the
// PDF's reading note, an ordinary note in the same folder whose header
// carries `pdf:` and `bibtex:` — see main.py's _reading_view. ---

const pdfReaderDialog = document.getElementById("pdf-reader-dialog");
const pdfRefSummary = document.getElementById("pdf-ref-summary");
const pdfRefState = document.getElementById("pdf-ref-state");
const pdfRefEdit = document.getElementById("pdf-ref-edit");
const pdfRefForm = document.getElementById("pdf-ref-form");
const pdfRefFields = [...pdfRefForm.querySelectorAll("[data-f]")];
const pdfRefBibtexInput = document.getElementById("pdf-ref-bibtex-input");
const pdfRefUndo = document.getElementById("pdf-ref-undo");
const pdfRefCopyRow = document.getElementById("pdf-ref-copy-row");
const pdfRefFindToggle = document.getElementById("pdf-ref-find-toggle");
const pdfRefSource = document.getElementById("pdf-ref-source");
const pdfRefSearch = document.getElementById("pdf-ref-search");
const pdfRefQuery = document.getElementById("pdf-ref-query");
const pdfRefFind = document.getElementById("pdf-ref-find");
const pdfRefStatus = document.getElementById("pdf-ref-status");
const pdfNotesTabs = document.getElementById("pdf-notes-tabs");
const pdfNotesOpen = document.getElementById("pdf-notes-open");
const pdfNotesHint = document.getElementById("pdf-notes-hint");
const pdfNotesEmpty = document.getElementById("pdf-notes-empty");
const pdfNotesStart = document.getElementById("pdf-notes-start");
const pdfNotesLive = document.getElementById("pdf-notes-live");
const pdfNotesEditorWrap = document.getElementById("pdf-notes-editor-wrap");
const pdfNotesStatus = document.getElementById("pdf-notes-status");
const pdfNotesEditor = createMarkdownEditor(document.getElementById("pdf-notes-editor"), {
  placeholder: "Summary, key contributions, method, quotes…",
});

let readerAtt = null; // the attachment open in the reader
let readerData = null; // GET .../attachments/{file}/reading
let readerNote = null; // { id, version } of the reading note, once loaded
let readerSaveTimer = null;
let readerSaving = null; // the in-flight save, so closing can wait for it
let readerLoading = false; // setValue while loading isn't an edit
let readerTab = "live"; // "live" (rendered, edited block by block) or "source"
let readerBlock = null; // { index, start, end } — the block whose markdown is open, as offsets into the note
let refMode = "fields"; // how the reference form edits: "fields" or "bibtex"
let refSaveTimer = null;
let refSaving = null;
let refDirty = false; // edited since the last save
let refBefore = null; // the BibTeX when editing began, for "Undo my changes"

function readingUrl(att, suffix = "") {
  return `${attachmentsBaseUrl()}/${encodeURIComponent(att.filename)}/reading${suffix}?folder=${encodeURIComponent(att.folder || "")}`;
}

function setReaderStatus(el, text, isError) {
  el.textContent = text || "";
  el.classList.toggle("error", !!isError);
}

function canEditReader() {
  return currentRoleForScope() !== "guest";
}

// Scholar's result line: "A Vaswani, N Shazeer, N Parmar… - Advances in neural …, 2017"
function scholarByline(record) {
  const authors = (record.authors || []).map((a) => {
    const initials = (a.given || "").split(/[\s.-]+/).filter(Boolean).map((p) => p[0]).join("");
    return `${initials} ${a.family}`.trim();
  });
  const shown = authors.slice(0, 3).join(", ") + (authors.length > 3 ? "…" : "");
  const venue = record.type === "preprint" ? (record.arxiv ? `arXiv preprint arXiv:${record.arxiv}` : record.venue || "Preprint") : record.venue;
  return [shown, [venue, record.year].filter(Boolean).join(", ")].filter(Boolean).join(" - ");
}

// the summary — the title and Scholar's one line of details, nothing more,
// so the notes keep the room; the BibTeX and the APA line are copied, not
// shown. The form, when open, stays as typed while its saves come back.
function renderReferenceView() {
  const data = readerData;
  const canEdit = canEditReader();
  if (data.record) {
    pdfRefSummary.innerHTML =
      `<p class="pdf-ref-title">${escapeAttr(data.record.title)}</p>` +
      `<p class="pdf-ref-byline">${escapeAttr(scholarByline(data.record))}</p>`;
    pdfRefSource.textContent = data.bib_source && data.bib_source !== "manual" ? `via ${data.bib_source}` : "edited by hand";
  } else {
    const h = data.hints || {};
    const found = [h.doi && `DOI ${h.doi}`, h.arxiv && `arXiv ${h.arxiv}`].filter(Boolean).join(" · ");
    pdfRefSummary.innerHTML = `<p class="pdf-ref-empty">No reference yet.` +
      (found ? ` This PDF mentions ${escapeAttr(found)}.` : "") +
      (canEdit ? " Find it below, or type it in with the pencil." : "") + `</p>`;
  }
  pdfRefCopyRow.hidden = !data.record || !pdfRefForm.hidden;
  pdfRefFindToggle.hidden = !canEdit || !data.record || !pdfRefForm.hidden;
  pdfRefSummary.classList.toggle("editable", canEdit);
  pdfRefSummary.title = canEdit ? "Click to edit the reference" : "";
}

function showRefSearch(show) {
  pdfRefSearch.hidden = !show;
  pdfRefFindToggle.setAttribute("aria-expanded", String(show));
  pdfRefFindToggle.classList.toggle("active", show);
}

function renderReaderReference() {
  const canEdit = canEditReader();
  pdfRefForm.hidden = true;
  pdfRefSummary.hidden = false;
  pdfRefEdit.hidden = !canEdit;
  setReaderStatus(pdfRefState, "");
  renderReferenceView();
  showRefSearch(canEdit && !readerData.record); // with a reference, the search waits behind its button
  const h = readerData.hints || {};
  pdfRefQuery.value = h.doi || (h.arxiv ? `arXiv:${h.arxiv}` : h.title || "");
}

pdfRefFindToggle.addEventListener("click", () => {
  showRefSearch(pdfRefSearch.hidden);
  if (!pdfRefSearch.hidden) pdfRefQuery.select();
});

// --- the reference form: its fields, or the BibTeX itself ---

function fieldsRecord() {
  const r = {};
  for (const el of pdfRefFields) r[el.dataset.f] = el.value.trim();
  r.authors = r.authors.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
    if (!l.includes(",")) {
      const parts = l.split(/\s+/);
      return { family: parts.pop(), given: parts.join(" ") };
    }
    const [family, ...given] = l.split(",");
    return { family: family.trim(), given: given.join(",").trim() };
  });
  return r;
}

function fillRefFields(record) {
  const r = record || { type: "article" };
  for (const el of pdfRefFields) {
    const f = el.dataset.f;
    el.value = f === "authors" ? (r.authors || []).map((a) => (a.given ? `${a.family}, ${a.given}` : a.family)).join("\n")
      : f === "type" ? r.type || "article" : r[f] == null ? "" : String(r[f]);
  }
  showRefType();
}

// the venue's label and the type's own fields follow the type
function showRefType() {
  const type = pdfRefForm.querySelector('[data-f="type"]').value;
  document.getElementById("pdf-ref-venue-label").textContent =
    type === "inproceedings" ? "Conference" : type === "preprint" ? "Repository (if not arXiv)" : "Journal";
  for (const el of pdfRefForm.querySelectorAll("[data-only]")) el.hidden = el.dataset.only !== type;
  for (const el of pdfRefForm.querySelectorAll("[data-not]")) el.hidden = el.dataset.not === type;
}

function setRefMode(mode) {
  refMode = mode;
  for (const b of pdfRefForm.querySelectorAll("[data-ref-mode]")) b.classList.toggle("active", b.dataset.refMode === mode);
  document.getElementById("pdf-ref-fields").hidden = mode !== "fields";
  document.getElementById("pdf-ref-raw").hidden = mode !== "bibtex";
  if (mode === "fields") fillRefFields(readerData.record);
  else pdfRefBibtexInput.value = readerData.bibtex;
}

async function openRefEditor(focusField) {
  if (!canEditReader() || !readerData) return;
  refBefore = readerData.bibtex;
  pdfRefUndo.hidden = true;
  pdfRefSummary.hidden = true;
  pdfRefEdit.hidden = pdfRefCopyRow.hidden = pdfRefFindToggle.hidden = true;
  showRefSearch(false);
  pdfRefForm.hidden = false;
  setRefMode(refMode);
  setReaderStatus(pdfRefStatus, "");
  const target = refMode === "fields" ? pdfRefForm.querySelector(`[data-f="${focusField || "title"}"]`) : pdfRefBibtexInput;
  target.focus();
}

async function closeRefEditor() {
  await flushReference();
  if (!pdfRefStatus.classList.contains("error")) renderReaderReference();
}

async function saveReference() {
  clearTimeout(refSaveTimer);
  refSaveTimer = null;
  if (!refDirty) return;
  refDirty = false;
  let url, body;
  if (refMode === "fields") {
    const record = fieldsRecord();
    if (!record.title) {
      setReaderStatus(pdfRefState, "Needs a title", true);
      return;
    }
    url = readingUrl(readerAtt, "/reference");
    body = record;
  } else {
    url = readingUrl(readerAtt, "/bibtex");
    body = { bibtex: pdfRefBibtexInput.value };
  }
  setReaderStatus(pdfRefState, "Saving…");
  refSaving = fetch(url, { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  try {
    const res = await refSaving;
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      setReaderStatus(pdfRefState, "Not saved", true);
      setReaderStatus(pdfRefStatus, (typeof data.detail === "string" && data.detail) || "Could not save the reference.", true);
      return;
    }
    const hadNote = readerData.note_id;
    readerData = data;
    adoptNoteVersion(data);
    renderReferenceView();
    setReaderStatus(pdfRefState, "Saved");
    setReaderStatus(pdfRefStatus, "");
    pdfRefUndo.hidden = data.bibtex === refBefore;
    if (!hadNote && data.note_id) {
      await loadReaderNote();
      loadItems(); // the reading note shows up in the folder
    }
  } finally {
    refSaving = null;
  }
}

function referenceEdited() {
  refDirty = true;
  setReaderStatus(pdfRefState, "Unsaved…");
  clearTimeout(refSaveTimer);
  refSaveTimer = setTimeout(saveReference, AUTOSAVE_DELAY);
}

async function flushReference() {
  if (refSaving) await refSaving;
  if (refDirty) await saveReference();
}

for (const el of pdfRefFields) {
  el.addEventListener("input", referenceEdited);
  if (el.dataset.f === "type") el.addEventListener("change", showRefType);
}
pdfRefBibtexInput.addEventListener("input", referenceEdited);
for (const b of pdfRefForm.querySelectorAll("[data-ref-mode]")) {
  b.addEventListener("click", async () => {
    if (b.dataset.refMode === refMode) return;
    await flushReference(); // the other mode starts from what was saved
    if (!pdfRefStatus.classList.contains("error")) setRefMode(b.dataset.refMode);
  });
}
pdfRefEdit.addEventListener("click", () => openRefEditor());
pdfRefSummary.addEventListener("click", (e) => {
  if (!canEditReader()) return;
  const field = e.target.closest(".pdf-ref-byline") ? "authors" : e.target.closest(".pdf-ref-citation") ? "venue" : "title";
  openRefEditor(field);
});
document.getElementById("pdf-ref-done").addEventListener("click", closeRefEditor);
pdfRefForm.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  e.preventDefault(); // Esc closes the form, not the reader
  e.stopPropagation();
  closeRefEditor().then(() => pdfRefEdit.focus());
});
pdfRefUndo.addEventListener("click", async () => {
  clearTimeout(refSaveTimer);
  refDirty = false;
  if (refSaving) await refSaving;
  const res = await fetch(readingUrl(readerAtt, "/bibtex"), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ bibtex: refBefore }),
  });
  if (!res.ok) return;
  readerData = await res.json();
  adoptNoteVersion(readerData);
  renderReferenceView();
  setRefMode(refMode);
  pdfRefUndo.hidden = true;
  setReaderStatus(pdfRefState, "Saved");
  setReaderStatus(pdfRefStatus, "");
});

// a reference change rewrites the note's header, so its version moves; the
// notes' next save starts from it unless body edits are already on their way
// (those are merged by the server instead)
function adoptNoteVersion(view) {
  if (readerNote && view.note_version && !readerSaveTimer && !readerSaving) readerNote.version = view.note_version;
}

async function loadReaderNote() {
  readerNote = null;
  readerBlock = null;
  pdfNotesEmpty.hidden = !!readerData.note_id;
  pdfNotesStart.hidden = !canEditReader();
  pdfNotesTabs.hidden = pdfNotesOpen.hidden = !readerData.note_id;
  pdfNotesLive.hidden = pdfNotesEditorWrap.hidden = pdfNotesHint.hidden = true;
  setReaderStatus(pdfNotesStatus, "");
  if (!readerData.note_id) return;
  const res = await fetch(`${itemsBaseUrl()}/${readerData.note_id}`);
  if (!res.ok) {
    setReaderStatus(pdfNotesStatus, "Could not load the reading notes.", true);
    return;
  }
  const note = await res.json();
  readerNote = { id: note.id, version: note.version };
  readerLoading = true;
  pdfNotesEditor.setValue(note.body);
  readerLoading = false;
  pdfNotesEditor.setOption("readOnly", !note.permissions.can_edit_body);
  showReaderTab(readerTab);
}

async function openPdfReader(att) {
  readerAtt = att;
  readerData = null;
  pdfReaderNameInput.hidden = true;
  pdfReaderName.hidden = false;
  showReaderName(att);
  showPdf(att);
  loadMarks(att);
  pdfRefSummary.innerHTML = '<p class="pdf-ref-empty">Loading…</p>';
  pdfRefSummary.hidden = false;
  pdfRefForm.hidden = pdfRefCopyRow.hidden = pdfRefEdit.hidden = pdfRefFindToggle.hidden = true;
  setReaderStatus(pdfRefStatus, "");
  setReaderStatus(pdfRefState, "");
  pdfNotesLive.hidden = pdfNotesEditorWrap.hidden = pdfNotesHint.hidden = pdfNotesEmpty.hidden = true;
  if (!pdfReaderDialog.open) pdfReaderDialog.showModal();
  const res = await fetch(readingUrl(att));
  if (!res.ok) {
    pdfRefSummary.innerHTML = '<p class="pdf-ref-empty">Could not read this PDF\'s details.</p>';
    return;
  }
  readerData = await res.json();
  renderReaderReference();
  await loadReaderNote();
}

// a lookup/start answers with the whole reading view again
async function applyReaderResponse(res, doneMessage) {
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    setReaderStatus(pdfRefStatus, (typeof body.detail === "string" && body.detail) || "Something went wrong.", true);
    return false;
  }
  const hadNote = readerData && readerData.note_id;
  readerData = body;
  adoptNoteVersion(body);
  renderReaderReference();
  if (!hadNote && body.note_id) await loadReaderNote();
  setReaderStatus(pdfRefStatus, doneMessage);
  // a success note goes away on its own — the panel's room is the notes'
  if (doneMessage) setTimeout(() => pdfRefStatus.textContent === doneMessage && setReaderStatus(pdfRefStatus, ""), 3000);
  loadItems(); // the reading note shows up in the folder
  return true;
}

pdfRefSearch.addEventListener("submit", async (e) => {
  e.preventDefault();
  pdfRefFind.disabled = true;
  await flushReference();
  setReaderStatus(pdfRefStatus, "Searching Crossref, arXiv, Semantic Scholar, OpenAlex…");
  try {
    const res = await fetch(readingUrl(readerAtt, "/lookup"), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ query: pdfRefQuery.value.trim() || null }),
    });
    await applyReaderResponse(res, "Reference found.");
  } finally {
    pdfRefFind.disabled = false;
  }
});

document.getElementById("pdf-ref-copy").addEventListener("click", () => copyText(readerData.bibtex, "BibTeX"));
document.getElementById("pdf-ref-copy-apa").addEventListener("click", () => {
  const c = readerData.citation;
  copyText(c.before + c.venue + c.after, "Citation");
});

pdfNotesStart.addEventListener("click", async () => {
  const res = await fetch(readingUrl(readerAtt), { method: "POST" });
  if ((await applyReaderResponse(res, "")) && readerTab === "source") pdfNotesEditor.focus();
});

// --- reading notes, live: the note rendered block by block (marked's
// top-level tokens); a click opens just that block's markdown. The note's
// text stays in the CodeMirror editor that Source shows, so both modes, the
// autosave and the merge work on the same text. ---

const LIVE_HINT = "Click a part to edit its markdown; <kbd>Esc</kbd> renders it, <kbd>↑</kbd> <kbd>↓</kbd> move between parts.";

// the blocks with their offsets in the note; null when the lexer's raw text
// doesn't add back up to the note (it normalized something), so offsets
// can't be trusted — Source is the way to edit that note
function noteBlocks(md) {
  const blocks = [];
  let pos = 0;
  for (const token of marked.lexer(md)) {
    const raw = token.raw.replace(/\n+$/, "");
    if (token.type !== "space" && raw.trim()) blocks.push({ start: pos, end: pos + raw.length, raw, token });
    pos += token.raw.length;
  }
  return pos === md.length ? blocks : null;
}

function blockKind(token) {
  if (token.type === "heading") return `Heading ${token.depth}`;
  if (token.type === "paragraph" && /^\$\$[\s\S]*\$\$$/.test(token.raw.trim())) return "Math";
  return { list: "List", table: "Table", blockquote: "Quote", code: "Code", hr: "Divider", html: "HTML" }[token.type] || "Paragraph";
}

function autosizeTextarea(ta) {
  ta.style.height = "auto";
  ta.style.height = `${ta.scrollHeight}px`;
}

function renderReaderLive(focus = null) {
  const md = pdfNotesEditor.getValue();
  const blocks = noteBlocks(md);
  if (!blocks) {
    showReaderTab("source");
    setReaderStatus(pdfNotesStatus, "This note can only be edited as source.");
    return;
  }
  const canEdit = !pdfNotesEditor.getOption("readOnly");
  readerBlock = null;
  pdfNotesLive.innerHTML = "";
  if (focus && focus.index >= blocks.length) {
    blocks.push({ start: md.length, end: md.length, raw: "", token: { type: "paragraph", raw: "" } });
    focus = { ...focus, index: blocks.length - 1 };
  }
  // the note's # title repeats the reference's title just above it — Source still shows it
  const first = readerData?.record && blocks[0]?.token.type === "heading" && blocks[0].token.depth === 1 ? 1 : 0;
  blocks.forEach((block, i) => {
    if (i < first) return;
    const el = document.createElement("div");
    el.className = "live-block";
    el.dataset.index = i;
    if (canEdit && focus && focus.index === i) {
      el.classList.add("editing");
      const kind = blockKind(block.token);
      el.innerHTML = `<span class="live-block-kind">${kind}</span>`;
      const ta = document.createElement("textarea");
      ta.value = block.raw;
      ta.spellcheck = false;
      ta.setAttribute("aria-label", `Markdown of this ${kind.toLowerCase()}`);
      el.appendChild(ta);
      readerBlock = { index: i, start: block.start, end: block.end, count: blocks.length, first };
      wireLiveBlock(ta);
      requestAnimationFrame(() => {
        autosizeTextarea(ta);
        ta.focus();
        const pos = focus.atEnd ? ta.value.length : 0;
        ta.setSelectionRange(pos, pos);
      });
    } else {
      el.innerHTML = linkifyReferences(renderMarkdownWithMath(block.raw));
      if (canEdit) {
        el.tabIndex = 0;
        el.classList.add("editable");
        el.addEventListener("mousedown", (e) => {
          if (e.button !== 0 || e.target.closest("a")) return;
          e.preventDefault();
          editLiveBlock(i, true);
        });
        el.addEventListener("keydown", (e) => {
          if (e.key !== "Enter") return;
          e.preventDefault();
          editLiveBlock(i, true);
        });
      }
    }
    pdfNotesLive.appendChild(el);
  });
  if (canEdit) {
    const add = document.createElement("button");
    add.type = "button";
    add.className = "live-add";
    add.textContent = "+ Add a paragraph";
    add.addEventListener("mousedown", (e) => {
      e.preventDefault();
      finishLiveBlock();
      const text = pdfNotesEditor.getValue();
      const gap = !text.trim() ? "" : text.endsWith("\n\n") ? "" : text.endsWith("\n") ? "\n" : "\n\n";
      if (gap) pdfNotesEditor.replaceRange(gap, pdfNotesEditor.posFromIndex(text.length));
      renderReaderLive({ index: Infinity, atEnd: true });
    });
    pdfNotesLive.appendChild(add);
  }
}

// typing goes straight into the note (and so to the autosave); the block is
// rendered again when it's left
function wireLiveBlock(ta) {
  ta.addEventListener("input", () => {
    autosizeTextarea(ta);
    const b = readerBlock;
    if (!b) return;
    pdfNotesEditor.replaceRange(ta.value, pdfNotesEditor.posFromIndex(b.start), pdfNotesEditor.posFromIndex(b.end));
    b.end = b.start + ta.value.length;
  });
  ta.addEventListener("blur", () => {
    setTimeout(() => {
      if (readerBlock && document.activeElement !== ta && ta.isConnected) {
        finishLiveBlock();
        renderReaderLive();
      }
    }, 0);
  });
  ta.addEventListener("keydown", (e) => {
    const b = readerBlock;
    if (!b) return;
    if (e.key === "Escape") {
      e.preventDefault(); // Esc renders the block, it doesn't close the reader
      e.stopPropagation();
      const index = b.index;
      finishLiveBlock();
      renderReaderLive();
      pdfNotesLive.querySelector(`.live-block[data-index="${index}"]`)?.focus();
    } else if (e.key === "ArrowUp" && ta.selectionStart === 0 && ta.selectionEnd === 0 && b.index > b.first) {
      e.preventDefault();
      editLiveBlock(b.index - 1, true);
    } else if (e.key === "ArrowDown" && ta.selectionStart === ta.value.length && b.index < b.count - 1) {
      e.preventDefault();
      editLiveBlock(b.index + 1, false);
    }
  });
}

// an emptied block leaves no blank lines behind
function finishLiveBlock() {
  const b = readerBlock;
  readerBlock = null;
  if (!b || b.end !== b.start) return;
  const text = pdfNotesEditor.getValue();
  let end = b.end;
  while (text[end] === "\n") end++;
  if (end > b.start) pdfNotesEditor.replaceRange("", pdfNotesEditor.posFromIndex(b.start), pdfNotesEditor.posFromIndex(end));
}

function editLiveBlock(index, atEnd) {
  const removed = readerBlock && readerBlock.end === readerBlock.start && readerBlock.index < index;
  finishLiveBlock();
  renderReaderLive({ index: removed ? index - 1 : index, atEnd });
}

pdfNotesLive.addEventListener("click", async (e) => {
  const link = e.target.closest(".ref-link");
  if (!link) return;
  await flushReaderNote();
  pdfReaderDialog.close();
  openItem(link.dataset.refId);
});

function showReaderTab(tab) {
  readerTab = tab;
  finishLiveBlock();
  for (const b of pdfNotesTabs.querySelectorAll("button")) b.classList.toggle("active", b.dataset.tab === tab);
  const live = tab === "live";
  pdfNotesLive.hidden = !live || !readerNote;
  pdfNotesEditorWrap.hidden = live || !readerNote;
  const canEdit = !pdfNotesEditor.getOption("readOnly");
  pdfNotesHint.hidden = !live || !readerNote || !canEdit;
  pdfNotesHint.innerHTML = LIVE_HINT;
  if (!readerNote) return;
  if (live) renderReaderLive();
  else requestAnimationFrame(() => pdfNotesEditor.refresh());
}
for (const b of pdfNotesTabs.querySelectorAll("button")) b.addEventListener("click", () => showReaderTab(b.dataset.tab));

// autosave like the main editor (same endpoint, same merge of concurrent
// edits), just without the conflict-resolution UI: a real conflict asks to
// reopen the notes in the full editor
async function saveReaderNote() {
  clearTimeout(readerSaveTimer);
  readerSaveTimer = null;
  if (!readerNote) return;
  const note = readerNote;
  setReaderStatus(pdfNotesStatus, "Saving…");
  readerSaving = fetch(`${itemsBaseUrl()}/${note.id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ body: pdfNotesEditor.getValue(), base_version: note.version }),
  });
  try {
    const res = await readerSaving;
    const body = await res.json().catch(() => ({}));
    if (res.ok) {
      note.version = body.version;
      if (body.merged && readerNote === note) {
        readerLoading = true;
        pdfNotesEditor.setValue(body.body);
        readerLoading = false;
        if (readerTab === "live") renderReaderLive(); // the open block's offsets no longer hold
      }
      setReaderStatus(pdfNotesStatus, body.merged ? "Saved — merged with someone else's edit." : "Saved.");
    } else {
      const detail = body.detail;
      setReaderStatus(pdfNotesStatus, (detail && (detail.reason || detail)) || "Could not save.", true);
    }
  } finally {
    readerSaving = null;
  }
}

pdfNotesEditor.on("change", () => {
  if (readerLoading || !readerNote) return;
  setReaderStatus(pdfNotesStatus, "Unsaved changes…");
  clearTimeout(readerSaveTimer);
  readerSaveTimer = setTimeout(saveReaderNote, AUTOSAVE_DELAY);
});

async function flushReaderNote() {
  finishLiveBlock();
  if (readerSaveTimer) await saveReaderNote();
  else if (readerSaving) await readerSaving;
}

pdfNotesOpen.addEventListener("click", async () => {
  await flushReaderNote();
  const id = readerData.note_id;
  pdfReaderDialog.close();
  await loadItems();
  openItem(id);
});

async function closePdfReader() {
  await Promise.all([flushReaderNote(), flushReference(), flushMarkComment()]);
  pdfReaderDialog.close();
}
document.getElementById("pdf-reader-close").addEventListener("click", closePdfReader);

const pdfReaderMaximize = document.getElementById("pdf-reader-maximize");
pdfReaderMaximize.addEventListener("click", () => {
  const on = pdfReaderDialog.classList.toggle("maximized");
  const label = on ? "Restore" : "Maximize";
  pdfReaderMaximize.querySelector(".material-symbols-outlined").textContent = on ? "fullscreen_exit" : "fullscreen";
  pdfReaderMaximize.title = label;
  pdfReaderMaximize.setAttribute("aria-label", label);
});

// --- renaming the PDF from the reader's title: the server keeps the
// extension and points the reading note and every embed at the new name ---
const pdfReaderName = document.getElementById("pdf-reader-name");
const pdfReaderNameInput = document.getElementById("pdf-reader-name-input");

function showReaderName(att) {
  pdfReaderName.textContent = att.filename;
  pdfReaderName.classList.toggle("editable", canEditReader());
  pdfReaderName.title = canEditReader() ? "Click to rename" : "";
  document.getElementById("pdf-reader-newtab").href = attachmentUrl(att);
}

pdfReaderName.addEventListener("click", () => {
  if (!canEditReader() || !readerAtt) return;
  pdfReaderNameInput.value = readerAtt.filename.replace(/\.[^.]+$/, "");
  pdfReaderName.hidden = true;
  pdfReaderNameInput.hidden = false;
  pdfReaderNameInput.focus();
  pdfReaderNameInput.select();
});

let renamingPdf = false;
async function finishPdfRename(save) {
  if (pdfReaderNameInput.hidden || renamingPdf) return;
  const att = readerAtt;
  const stem = pdfReaderNameInput.value.trim();
  if (save && stem && stem !== att.filename.replace(/\.[^.]+$/, "")) {
    renamingPdf = true;
    // pending reference/notes saves still address the old name
    await Promise.all([flushReaderNote(), flushReference(), flushMarkComment()]);
    const res = await fetch(`${attachmentsBaseUrl()}/${encodeURIComponent(att.filename)}/filename?folder=${encodeURIComponent(att.folder || "")}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ filename: stem }),
    });
    renamingPdf = false;
    if (res.ok) {
      att.filename = (await res.json()).filename;
      showPdf(att, pdfView?.viewer.currentPageNumber || 1); // pdf.js fetches by the old name otherwise
      renderMarksList();
      await loadNoteAttachments();
      renderCurrentView();
    } else {
      showToast((await res.json().catch(() => ({}))).detail || "Could not rename the file.", "error");
    }
  }
  pdfReaderNameInput.hidden = true;
  pdfReaderName.hidden = false;
  showReaderName(att);
}

pdfReaderNameInput.addEventListener("keydown", (e) => {
  if (e.key === "Enter") { e.preventDefault(); finishPdfRename(true); }
  if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); finishPdfRename(false); }
});
pdfReaderNameInput.addEventListener("blur", () => finishPdfRename(true));
pdfReaderDialog.addEventListener("cancel", (e) => {
  e.preventDefault(); // Esc: close the highlight's popover, or save first, then close
  if (!pdfMarkPopover.hidden) hideMarkPopover();
  else closePdfReader();
});
pdfReaderDialog.addEventListener("close", () => {
  closePdfDoc(); // stop holding the PDF in memory
  readerMarks = [];
  readerNote = null;
  readerBlock = null;
});

// --- the PDF itself, drawn by pdf.js (loaded the first time the reader
// opens) with the highlights over it. A highlight is kept beside the PDF,
// never in it — see app/highlights.py; the download button writes them
// into a copy, to send. ---

const PDFJS_BASE = "https://cdn.jsdelivr.net/npm/pdfjs-dist@4.10.38";
const MARK_COLORS = ["yellow", "green", "blue", "pink"];
const MARKS_OPEN_KEY = "praxis_pdf_marks_open";
const pdfViewerContainer = document.getElementById("pdf-viewer-container");
const pdfViewerEl = document.getElementById("pdf-viewer");
const pdfViewStatus = document.getElementById("pdf-view-status");
const pdfPageLabel = document.getElementById("pdf-page-label");
const pdfFindInput = document.getElementById("pdf-find-input");
const pdfFindCount = document.getElementById("pdf-find-count");
const pdfMarkPopover = document.getElementById("pdf-mark-popover");
const pdfMarkColors = document.getElementById("pdf-mark-colors");
const pdfMarkComment = document.getElementById("pdf-mark-comment");
const pdfMarkDelete = document.getElementById("pdf-mark-delete");
const pdfMarkText = document.getElementById("pdf-mark-text");
const pdfMarkMeta = document.getElementById("pdf-mark-meta");
const pdfMarksToggle = document.getElementById("pdf-marks-toggle");
const pdfMarksCount = document.getElementById("pdf-marks-count");
const pdfMarksCopy = document.getElementById("pdf-marks-copy");
const pdfMarksExport = document.getElementById("pdf-marks-export");
const pdfMarksEmpty = document.getElementById("pdf-marks-empty");
const pdfMarksList = document.getElementById("pdf-marks-list");

let pdfjs = null; // the promise of { lib, viewer }, once loading started
let pdfView = null; // { viewer, eventBus, linkService } — one viewer, reused for every PDF
let pdfDoc = null;
let pdfLoadSeq = 0; // a newer PDF opened while one was loading wins
let pdfStartPage = 1;
let readerMarks = []; // the open PDF's highlights
let markEditing = null; // the popover's subject: { mark } for a highlight, { parts } for a selection
let markColor = "yellow"; // the last color picked
let markPending = null; // { att, mark, comment } — typed but not saved yet
let markSaveTimer = null;

function loadPdfjs() {
  if (!pdfjs) {
    const css = document.createElement("link");
    css.rel = "stylesheet";
    css.href = `${PDFJS_BASE}/web/pdf_viewer.css`;
    document.head.appendChild(css);
    pdfjs = (async () => {
      const lib = await import(`${PDFJS_BASE}/build/pdf.min.mjs`);
      lib.GlobalWorkerOptions.workerSrc = `${PDFJS_BASE}/build/pdf.worker.min.mjs`;
      globalThis.pdfjsLib = lib; // pdf_viewer.mjs looks for it there
      return { lib, viewer: await import(`${PDFJS_BASE}/web/pdf_viewer.mjs`) };
    })();
    pdfjs.catch(() => { pdfjs = null; css.remove(); }); // try again next time
  }
  return pdfjs;
}

async function ensurePdfViewer() {
  const { viewer: V } = await loadPdfjs();
  if (pdfView) return pdfView;
  const eventBus = new V.EventBus();
  const linkService = new V.PDFLinkService({ eventBus });
  const findController = new V.PDFFindController({ eventBus, linkService });
  const viewer = new V.PDFViewer({ container: pdfViewerContainer, viewer: pdfViewerEl, eventBus, linkService, findController });
  linkService.setViewer(viewer);
  eventBus.on("pagesinit", () => {
    viewer.currentScaleValue = "page-width";
    if (pdfStartPage > 1) viewer.currentPageNumber = pdfStartPage;
  });
  eventBus.on("pagechanging", ({ pageNumber }) => showPageLabel(pageNumber));
  eventBus.on("pagerendered", ({ source }) => drawMarks(source));
  eventBus.on("scalechanging", hideMarkPopover);
  eventBus.on("updatefindmatchescount", ({ matchesCount }) => showFindCount(matchesCount));
  eventBus.on("updatefindcontrolstate", ({ matchesCount }) => showFindCount(matchesCount));
  // keep fitting the width as the reader is maximized or the window resized
  new ResizeObserver(() => {
    if (pdfDoc && viewer.currentScaleValue === "page-width") viewer.currentScaleValue = "page-width";
  }).observe(pdfViewerContainer);
  pdfView = { viewer, eventBus, linkService };
  return pdfView;
}

async function showPdf(att, page = 1) {
  const seq = ++pdfLoadSeq;
  closePdfDoc();
  pdfStartPage = page;
  pdfViewStatus.hidden = true;
  try {
    const { lib } = await loadPdfjs();
    const view = await ensurePdfViewer();
    const doc = await lib.getDocument({ url: attachmentUrl(att) }).promise;
    if (seq !== pdfLoadSeq) {
      doc.destroy();
      return;
    }
    pdfDoc = doc;
    view.viewer.setDocument(doc);
    view.linkService.setDocument(doc);
    showPageLabel(page);
  } catch {
    if (seq !== pdfLoadSeq) return;
    pdfViewStatus.innerHTML = `Could not show this PDF here — <a href="${escapeAttr(attachmentUrl(att))}" target="_blank" rel="noopener">open it in a new tab</a>.`;
    pdfViewStatus.hidden = false;
  }
}

function closePdfDoc() {
  hideMarkPopover();
  if (pdfView) {
    pdfView.viewer.setDocument(null);
    pdfView.linkService.setDocument(null);
  }
  if (pdfDoc) pdfDoc.destroy();
  pdfDoc = null;
  pdfPageLabel.textContent = pdfFindCount.textContent = "";
}

function showPageLabel(page) {
  pdfPageLabel.textContent = pdfDoc ? `${page} / ${pdfDoc.numPages}` : "";
}

document.getElementById("pdf-zoom-out").addEventListener("click", () => pdfView?.viewer.decreaseScale());
document.getElementById("pdf-zoom-in").addEventListener("click", () => pdfView?.viewer.increaseScale());
document.getElementById("pdf-zoom-fit").addEventListener("click", () => {
  if (pdfView) pdfView.viewer.currentScaleValue = "page-width";
});

// --- finding text: pdf.js's own find, highlighting every match ---

function runFind(again, previous = false) {
  pdfView?.eventBus.dispatch("find", {
    source: pdfFindInput, type: again ? "again" : "", query: pdfFindInput.value,
    caseSensitive: false, entireWord: false, highlightAll: true, findPrevious: previous, matchDiacritics: false,
  });
}

function showFindCount(count) {
  if (!count || !pdfFindInput.value) pdfFindCount.textContent = "";
  else pdfFindCount.textContent = count.total ? `${count.current} / ${count.total}` : "No match";
}

pdfFindInput.addEventListener("input", () => runFind(false));
pdfFindInput.addEventListener("keydown", (e) => {
  if (e.key !== "Enter") return;
  e.preventDefault();
  runFind(true, e.shiftKey);
});
document.getElementById("pdf-find").addEventListener("submit", (e) => e.preventDefault());
pdfReaderDialog.addEventListener("keydown", (e) => {
  // Ctrl+F finds in the PDF, unless typing in the side panel
  if ((e.ctrlKey || e.metaKey) && e.key === "f" && !e.target.closest("#pdf-reader-side")) {
    e.preventDefault();
    pdfFindInput.focus();
    pdfFindInput.select();
  }
});

// --- highlights: drawn over each page, in the PDF's own coordinates
// scaled to the page's size, so they follow every zoom ---

function marksUrl(att, suffix = "") {
  return `${attachmentsBaseUrl()}/${encodeURIComponent(att.filename)}/highlights${suffix}?folder=${encodeURIComponent(att.folder || "")}`;
}

async function loadMarks(att) {
  readerMarks = [];
  renderMarks();
  const res = await fetch(marksUrl(att));
  if (res.ok && att === readerAtt) {
    readerMarks = await res.json();
    renderMarks();
  }
}

function renderMarks() {
  if (pdfView && pdfDoc) {
    for (let i = 0; i < pdfView.viewer.pagesCount; i++) drawMarks(pdfView.viewer.getPageView(i));
  }
  renderMarksList();
}

function drawMarks(pageView) {
  if (!pageView?.div) return;
  pageView.div.querySelector(".pdf-mark-layer")?.remove();
  const marks = readerMarks.filter((m) => m.page === pageView.id);
  if (!marks.length) return;
  const { width, height } = pageView.viewport;
  const layer = document.createElement("div");
  layer.className = "pdf-mark-layer";
  for (const mark of marks) {
    for (const rect of mark.rects) {
      const [x1, y1, x2, y2] = pageView.viewport.convertToViewportRectangle(rect);
      const box = document.createElement("div");
      box.className = `pdf-mark mark-${mark.color}`;
      box.classList.toggle("active", markEditing?.mark?.id === mark.id);
      box.dataset.id = mark.id;
      box.style.left = `${(Math.min(x1, x2) / width) * 100}%`;
      box.style.top = `${(Math.min(y1, y2) / height) * 100}%`;
      box.style.width = `${(Math.abs(x2 - x1) / width) * 100}%`;
      box.style.height = `${(Math.abs(y2 - y1) / height) * 100}%`;
      layer.appendChild(box);
    }
  }
  // under the text layer, so selecting text over a highlight still works
  const canvas = pageView.div.querySelector(".canvasWrapper");
  if (canvas) canvas.after(layer);
  else pageView.div.prepend(layer);
}

// where a client-space point falls on a page, in the PDF's coordinates
function pdfPoint(pageView, clientX, clientY) {
  const box = pageView.div.getBoundingClientRect();
  return pageView.viewport.convertToPdfPoint(clientX - box.left - pageView.div.clientLeft, clientY - box.top - pageView.div.clientTop);
}

// the selection, page by page: the rectangles it covers, one per line, and its text
function selectionParts(range) {
  const parts = [];
  for (const pageDiv of pdfViewerEl.querySelectorAll(".page")) {
    const textLayer = pageDiv.querySelector(".textLayer");
    if (!textLayer || !range.intersectsNode(textLayer)) continue;
    const pageView = pdfView.viewer.getPageView(Number(pageDiv.dataset.pageNumber) - 1);
    const rects = [];
    let text = "";
    let last = null; // the previous piece's last client rect, to tell where words and lines break
    const walker = document.createTreeWalker(textLayer, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!range.intersectsNode(node)) continue;
      const piece = document.createRange();
      piece.selectNodeContents(node);
      if (range.comparePoint(node, 0) < 0) piece.setStart(range.startContainer, range.startOffset);
      if (range.comparePoint(node, node.length) > 0) piece.setEnd(range.endContainer, range.endOffset);
      const pieceRects = [...piece.getClientRects()].filter((r) => r.width > 0.5 && r.height > 0.5);
      const pieceText = piece.toString();
      if (!pieceRects.length || !pieceText.trim()) continue;
      const first = pieceRects[0];
      if (last && text && !/\s$/.test(text)) {
        const newLine = first.top > last.top + last.height / 2;
        const gap = first.left - last.right > last.height * 0.15;
        if ((newLine && !text.endsWith("-")) || (!newLine && gap)) text += " ";
      }
      text += pieceText;
      last = pieceRects[pieceRects.length - 1];
      for (const r of pieceRects) {
        const [ax, ay] = pdfPoint(pageView, r.left, r.top);
        const [bx, by] = pdfPoint(pageView, r.right, r.bottom);
        rects.push([Math.min(ax, bx), Math.min(ay, by), Math.max(ax, bx), Math.max(ay, by)]);
      }
    }
    if (rects.length) parts.push({ page: pageView.id, rects: mergeLines(rects), text: text.replace(/\s+/g, " ").trim() });
  }
  return parts;
}

// pdf.js splits a line into many spans; join the ones on the same line
function mergeLines(rects) {
  const lines = [];
  for (const r of rects.sort((a, b) => b[3] - a[3] || a[0] - b[0])) {
    const h = r[3] - r[1];
    const line = lines.find((l) => {
      const overlap = Math.min(l[3], r[3]) - Math.max(l[1], r[1]);
      return overlap > 0.5 * Math.min(h, l[3] - l[1]) && r[0] - l[2] < h && l[0] - r[2] < h;
    });
    if (line) {
      line[0] = Math.min(line[0], r[0]);
      line[1] = Math.min(line[1], r[1]);
      line[2] = Math.max(line[2], r[2]);
      line[3] = Math.max(line[3], r[3]);
    } else {
      lines.push([...r]);
    }
  }
  return lines.map((l) => l.map((v) => Math.round(v * 100) / 100));
}

pdfViewerEl.addEventListener("mouseup", () => setTimeout(offerHighlight)); // once the selection settles

function offerHighlight() {
  if (!canEditReader() || !pdfDoc) return;
  const sel = getSelection();
  if (sel.isCollapsed || !sel.rangeCount) return;
  const range = sel.getRangeAt(0);
  if (!pdfViewerEl.contains(range.commonAncestorContainer)) return;
  const parts = selectionParts(range);
  if (parts.length) openMarkPopover(null, parts);
}

// a click (not a drag) on a highlight opens it
pdfViewerEl.addEventListener("click", (e) => {
  if (!getSelection().isCollapsed || e.target.closest("a, .annotationLayer section")) return;
  const pageDiv = e.target.closest(".page");
  if (!pageDiv || !pdfView) return;
  const pageView = pdfView.viewer.getPageView(Number(pageDiv.dataset.pageNumber) - 1);
  const [x, y] = pdfPoint(pageView, e.clientX, e.clientY);
  const hit = [...readerMarks].reverse().find((m) =>
    m.page === pageView.id && m.rects.some((r) => x >= r[0] && x <= r[2] && y >= r[1] && y <= r[3]));
  if (hit) openMarkPopover(hit);
});

// --- the popover under a selection (pick a color to highlight it) or
// under a highlight (its color, comment and who made it) ---

function openMarkPopover(mark, parts = null) {
  hideMarkPopover();
  markEditing = mark ? { mark } : { parts };
  const editable = mark ? mark.mine : canEditReader();
  pdfMarkColors.innerHTML = MARK_COLORS.map((c) => {
    const label = c[0].toUpperCase() + c.slice(1);
    return `<button type="button" class="pdf-mark-dot mark-${c}${mark?.color === c ? " active" : ""}" data-color="${c}" title="${label}" aria-label="${label}"></button>`;
  }).join("");
  pdfMarkColors.hidden = !editable;
  pdfMarkComment.hidden = !!mark;
  pdfMarkDelete.hidden = !mark?.mine;
  pdfMarkText.hidden = !mark || (!mark.mine && !mark.comment);
  pdfMarkText.readOnly = !mark?.mine;
  pdfMarkText.value = mark?.comment || "";
  pdfMarkMeta.hidden = !mark;
  pdfMarkMeta.textContent = mark ? `${mark.author} · ${mark.created}` : "";
  for (const box of pdfViewerEl.querySelectorAll(".pdf-mark")) box.classList.toggle("active", box.dataset.id === mark?.id);
  pdfMarkPopover.hidden = false;
  placeMarkPopover(mark || parts[parts.length - 1]);
}

// just under the lowest line, inside the scrolling area so it scrolls along
function placeMarkPopover({ page, rects }) {
  const pageView = pdfView.viewer.getPageView(page - 1);
  const lowest = rects.reduce((a, b) => (b[1] < a[1] ? b : a));
  const [x1, y1, x2, y2] = pageView.viewport.convertToViewportRectangle(lowest);
  const pageBox = pageView.div.getBoundingClientRect();
  const area = pdfViewerContainer.getBoundingClientRect();
  const left = pageBox.left - area.left + pdfViewerContainer.scrollLeft + pageView.div.clientLeft + Math.min(x1, x2);
  const top = pageBox.top - area.top + pdfViewerContainer.scrollTop + pageView.div.clientTop + Math.max(y1, y2) + 6;
  const maxLeft = pdfViewerContainer.scrollLeft + pdfViewerContainer.clientWidth - pdfMarkPopover.offsetWidth - 8;
  pdfMarkPopover.style.left = `${Math.max(8, Math.min(left, maxLeft))}px`;
  pdfMarkPopover.style.top = `${top}px`;
}

function hideMarkPopover() {
  if (pdfMarkPopover.hidden) return;
  flushMarkComment();
  pdfMarkPopover.hidden = true;
  markEditing = null;
  for (const box of pdfViewerEl.querySelectorAll(".pdf-mark.active")) box.classList.remove("active");
}

// clicking anywhere else closes it
pdfReaderDialog.addEventListener("mousedown", (e) => {
  if (!pdfMarkPopover.hidden && !pdfMarkPopover.contains(e.target)) hideMarkPopover();
});

async function createMarks(color, comment) {
  const { parts } = markEditing;
  const att = readerAtt;
  hideMarkPopover();
  getSelection().removeAllRanges();
  let first = null;
  for (const part of parts) {
    const res = await fetch(marksUrl(att), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...part, color }),
    });
    if (!res.ok) {
      showToast((await res.json().catch(() => ({}))).detail || "Could not save the highlight.", "error");
      break;
    }
    const marks = await res.json();
    if (att !== readerAtt) return;
    readerMarks = marks;
    first = first || marks[marks.length - 1];
  }
  renderMarks();
  if (!first) return;
  openMarkPopover(first);
  if (comment) pdfMarkText.focus();
}

async function saveMark(att, mark, change) {
  const res = await fetch(marksUrl(att, `/${encodeURIComponent(mark.id)}`), {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(change),
  });
  if (!res.ok) {
    showToast((await res.json().catch(() => ({}))).detail || "Could not save the highlight.", "error");
    return;
  }
  const marks = await res.json();
  if (att !== readerAtt) return;
  readerMarks = marks;
  if (markEditing?.mark?.id === mark.id) markEditing.mark = marks.find((m) => m.id === mark.id) || markEditing.mark;
  renderMarks();
}

function flushMarkComment() {
  clearTimeout(markSaveTimer);
  markSaveTimer = null;
  const pending = markPending;
  markPending = null;
  return pending ? saveMark(pending.att, pending.mark, { comment: pending.comment }) : Promise.resolve();
}

pdfMarkColors.addEventListener("click", (e) => {
  const color = e.target.closest("[data-color]")?.dataset.color;
  if (!color || !markEditing) return;
  markColor = color;
  if (!markEditing.mark) {
    createMarks(color, false);
    return;
  }
  for (const dot of pdfMarkColors.children) dot.classList.toggle("active", dot.dataset.color === color);
  saveMark(readerAtt, markEditing.mark, { color });
});
pdfMarkComment.addEventListener("click", () => createMarks(markColor, true));
pdfMarkText.addEventListener("input", () => {
  if (!markEditing?.mark) return;
  markPending = { att: readerAtt, mark: markEditing.mark, comment: pdfMarkText.value };
  clearTimeout(markSaveTimer);
  markSaveTimer = setTimeout(flushMarkComment, AUTOSAVE_DELAY);
});
pdfMarkDelete.addEventListener("click", async () => {
  const mark = markEditing?.mark;
  if (!mark) return;
  const att = readerAtt;
  markPending = null;
  hideMarkPopover();
  const res = await fetch(marksUrl(att, `/${encodeURIComponent(mark.id)}`), { method: "DELETE" });
  if (!res.ok) {
    showToast((await res.json().catch(() => ({}))).detail || "Could not remove the highlight.", "error");
    return;
  }
  const marks = await res.json();
  if (att !== readerAtt) return;
  readerMarks = marks;
  renderMarks();
});

// --- the side panel's list: every highlight in reading order, to jump
// to; copied as markdown or downloaded inside a copy of the PDF ---

function marksInOrder() {
  return [...readerMarks].sort((a, b) => a.page - b.page || Math.max(...b.rects.map((r) => r[3])) - Math.max(...a.rects.map((r) => r[3])));
}

function marksOpen() {
  try { return localStorage.getItem(MARKS_OPEN_KEY) === "1"; } catch (e) { return false; }
}

function renderMarksList() {
  const marks = marksInOrder();
  const open = marksOpen();
  pdfMarksToggle.setAttribute("aria-expanded", String(open));
  pdfMarksCount.textContent = marks.length ? `· ${marks.length}` : "";
  pdfMarksEmpty.textContent = canEditReader() ? "Select text in the PDF to highlight it." : "No highlights yet.";
  pdfMarksEmpty.hidden = marks.length > 0;
  pdfMarksCopy.hidden = pdfMarksExport.hidden = !marks.length;
  if (readerAtt) pdfMarksExport.href = `${attachmentsBaseUrl()}/${encodeURIComponent(readerAtt.filename)}/annotated?folder=${encodeURIComponent(readerAtt.folder || "")}`;
  pdfMarksList.hidden = !open || !marks.length;
  pdfMarksList.innerHTML = marks.map((m) =>
    `<li><button type="button" class="pdf-mark-item mark-${m.color}" data-id="${escapeAttr(m.id)}">` +
    `<span class="pdf-mark-page">p. ${m.page}</span><span class="pdf-mark-quote">${escapeAttr(m.text || "…")}</span>` +
    (m.comment ? `<span class="pdf-mark-note">${escapeAttr(m.comment)}</span>` : "") +
    `</button></li>`).join("");
}

pdfMarksToggle.addEventListener("click", () => {
  try { localStorage.setItem(MARKS_OPEN_KEY, marksOpen() ? "0" : "1"); } catch (e) { /* stays as it is */ }
  renderMarksList();
});

pdfMarksList.addEventListener("click", (e) => {
  const id = e.target.closest("[data-id]")?.dataset.id;
  const mark = readerMarks.find((m) => m.id === id);
  if (!mark || !pdfDoc) return;
  const top = Math.max(...mark.rects.map((r) => r[3]));
  pdfView.viewer.scrollPageIntoView({ pageNumber: mark.page, destArray: [null, { name: "XYZ" }, null, top + 60, null] });
  openMarkPopover(mark);
});

pdfMarksCopy.addEventListener("click", () => {
  const md = marksInOrder().map((m) => `> ${m.text} (p. ${m.page})` + (m.comment ? `\n\n${m.comment}` : "")).join("\n\n");
  copyText(md, "Highlights");
});

pdfMarksExport.addEventListener("click", async (e) => {
  // a comment still being typed goes into the copy too
  if (!markPending) return;
  e.preventDefault();
  await flushMarkComment();
  window.location.href = pdfMarksExport.href;
});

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

uploadAttachmentBtn.addEventListener("click", () => attachmentFileInput.click());
attachmentFileInput.addEventListener("change", async () => {
  const file = attachmentFileInput.files[0];
  attachmentFileInput.value = "";
  if (!file) return;
  const formData = new FormData();
  formData.append("folder", currentNoteFolder);
  formData.append("file", file);
  const inRepo = !!submoduleFolderFor(currentNoteFolder);
  const res = await fetch(inRepo ? submoduleUploadUrl() : attachmentsBaseUrl(), { method: "POST", body: formData });
  if (res.ok) {
    if (!inRepo) await loadNoteAttachments();
    renderCurrentView();
  } else {
    showToast((await res.json()).detail || "Could not upload file.", "error");
  }
});

// --- folder settings (gear icon): write-ACL (users) for a normal folder,
// or the git remote link for a submodule one — see docs/design/schema.md ---

let folderSettingsPath = null;
let folderSettingsUsers = [];

// A person as a chip: avatar, name, and a small badge (owner / admin / editor / guest).
function personChipHTML(username, badge, removable) {
  return `<span class="tag-chip person-chip">${avatarHTML(username)} ${displayNameFor(username)}` +
    (badge ? `<span class="role-badge role-${badge}">${badge}</span>` : "") +
    (removable ? `<button type="button" data-user="${username}" aria-label="Remove ${displayNameFor(username)}">&times;</button>` : "") +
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
  const members = scopeConfig ? scopeConfig.members : {};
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

attachUserPicker(folderUsersAdd, {
  // guests can't write anywhere, so naming one here would mean nothing
  getCandidates: () => memberCandidates([
    ...folderSettingsUsers,
    ...(folderSettingsFolder && folderSettingsFolder.owner ? [folderSettingsFolder.owner] : []),
    ...Object.keys(scopeConfig ? scopeConfig.members : {}).filter((u) => scopeConfig.members[u] === "guest"),
  ]),
  onSelect: (candidate) => {
    folderSettingsUsers = [...folderSettingsUsers, candidate.id];
    renderFolderUsersChips();
  },
});

function openFolderSettings(folder) {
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

  const members = scopeConfig ? scopeConfig.members : {};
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
  if (currentNoteFolder === oldPath || currentNoteFolder.startsWith(`${oldPath}/`)) {
    currentNoteFolder = folder.path + currentNoteFolder.slice(oldPath.length);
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
    if (currentNoteFolder === path || currentNoteFolder.startsWith(`${path}/`)) {
      currentNoteFolder = path.split("/").slice(0, -1).join("/");
    }
    await loadNoteFolders();
    await loadItems();
    folderSettingsDialog.close();
  } else {
    folderSettingsStatus.textContent = (await res.json()).detail || "Could not delete this folder.";
  }
});

function notesInCurrentFolder() {
  return itemsCache
    .filter((i) => i.type === "knowledge" && (i.folder || "") === currentNoteFolder)
    .sort((a, b) => (a.title || a.id).localeCompare(b.title || b.id));
}

function renderNotesBreadcrumb() {
  // Lives in #main-title itself (not a separate row below the toolbar) —
  // "back + full path" replaces the plain "{scope} — Notes" text selectScope
  // sets, so the path reads as part of the title instead of a second line.
  const displayName = scopeConfig && scopeConfig.name ? scopeConfig.name : (scope ? scope.slug : "");
  const parts = currentNoteFolder ? currentNoteFolder.split("/") : [];
  let acc = "";
  const segments = [{ label: `${displayName} — Notes`, path: "" }];
  for (const part of parts) {
    acc = acc ? `${acc}/${part}` : part;
    segments.push({ label: part, path: acc });
  }

  // one level up from wherever we are now — "" (root) if already at a
  // top-level folder; hidden entirely at the root, where there's no "up"
  const parentPath = parts.slice(0, -1).join("/");
  const backHTML = currentNoteFolder
    ? '<button type="button" id="notes-back-btn" class="btn-icon" title="Back" aria-label="Back to parent folder">' +
      '<span class="material-symbols-outlined" aria-hidden="true">arrow_back</span></button>'
    : "";

  mainTitle.innerHTML = backHTML + segments
    .map((s) => `<button type="button" class="breadcrumb-item" data-path="${s.path}">${s.label}</button>`)
    .join('<span class="breadcrumb-sep">/</span>');

  const backBtn = document.getElementById("notes-back-btn");
  if (backBtn) {
    backBtn.addEventListener("click", () => {
      currentNoteFolder = parentPath;
      renderCurrentView();
    });
    makeFolderDropTarget(backBtn, parentPath); // drop-to-move-up-a-level too
  }
  for (const btn of mainTitle.querySelectorAll(".breadcrumb-item")) {
    btn.addEventListener("click", () => {
      currentNoteFolder = btn.dataset.path;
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
    currentNoteFolder = folderPath;
    renderCurrentView();
  };
}

// --- notes drag-and-drop: move a note into a folder (List and Grid both
// call these on their own row/tile elements) — the server-side endpoint
// (PUT .../items/{id}/folder) already existed; this is its first UI
// trigger, mirroring the same dragstart/dragover/drop shape moveTaskToStatus
// already established for the Kanban/status-section drop targets ---

function makeNoteDraggable(el, note) {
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

function makeFolderDropTarget(el, folderPath) {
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
  const note = itemsCache.find((i) => i.id === noteId);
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

function rowDeleteButtonHTML(label) {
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

// --- submodule folders: the repo's files, read straight from its checkout
// (kept in sync with Forgejo by the server) — read-only, a file opens on
// archeion itself. Clone URLs (https and ssh) sit above the listing. ---

async function copyText(text, label) {
  try {
    await navigator.clipboard.writeText(text);
    showToast(`${label} copied`);
  } catch {
    showToast("Could not copy — select the text and copy it by hand.", "error");
  }
}

for (const btn of document.querySelectorAll(".copy-btn[data-copy-from]")) {
  btn.addEventListener("click", () => {
    const value = document.getElementById(btn.dataset.copyFrom).value;
    if (value) copyText(value, "Clone URL");
  });
}

function submoduleFolderFor(path) {
  return notesFoldersCache.find((f) => f.type === "submodule" && (path === f.path || path.startsWith(`${f.path}/`))) || null;
}

function submoduleFilesUrl() {
  return scope.type === "project" ? `/api/projects/${scope.slug}/submodule-files` : `/api/knowledge-bases/${scope.slug}/submodule-files`;
}

function formatBytes(n) {
  if (n == null) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

let activeSubmodule = ""; // path of the submodule folder being browsed (see renderSubmoduleBrowser)

function submoduleFileUrl(repoPath) {
  const base = scope.type === "project" ? `/api/projects/${scope.slug}/submodule-file` : `/api/knowledge-bases/${scope.slug}/submodule-file`;
  return `${base}?path=${encodeURIComponent(`${activeSubmodule}/${repoPath}`)}`;
}

function submoduleKindFor(name) {
  const ext = (name.split(".").pop() || "").toLowerCase();
  if (ext === "md" || ext === "markdown") return "md";
  if (ext === "pdf") return "pdf";
  if (["png", "jpg", "jpeg", "gif", "webp", "svg"].includes(ext)) return "image";
  return null;
}

// Allowlist cleaner for markdown that came out of a git repo: only ordinary
// document tags survive, with only the attributes a document needs, and links
// and images only to http(s)/relative/mailto (images also to inline pictures)
// — no script, no event handlers, no javascript: URLs, no iframes or forms.
const SAFE_TAGS = new Set(["A", "P", "BR", "HR", "H1", "H2", "H3", "H4", "H5", "H6", "UL", "OL", "LI", "BLOCKQUOTE", "PRE", "CODE", "EM", "STRONG", "DEL", "S", "B", "I", "U", "SUP", "SUB", "TABLE", "THEAD", "TBODY", "TR", "TH", "TD", "IMG", "SPAN", "DIV", "INPUT", "DETAILS", "SUMMARY", "KBD"]);
const SAFE_ATTRS = new Set(["href", "src", "alt", "title", "colspan", "rowspan", "align", "start", "type", "checked", "disabled", "width"]);

function sanitizeRepoHtml(html, fileDir) {
  const tpl = document.createElement("template");
  tpl.innerHTML = html;
  const resolveRepoPath = (ref) => {
    // a reference relative to the file's own directory → a path inside the repo
    try {
      const u = new URL(ref, `http://x/${fileDir ? fileDir + "/" : ""}`);
      if (u.origin !== "http://x") return null;
      return decodeURIComponent(u.pathname.replace(/^\//, ""));
    } catch {
      return null;
    }
  };
  const walk = (node) => {
    for (const el of [...node.children]) {
      if (!SAFE_TAGS.has(el.tagName)) {
        if (["SCRIPT", "STYLE", "IFRAME", "OBJECT", "EMBED", "FORM", "LINK", "META", "SVG", "MATH"].includes(el.tagName)) el.remove();
        else { walk(el); el.replaceWith(...el.childNodes); }
        continue;
      }
      for (const attr of [...el.attributes]) {
        if (!SAFE_ATTRS.has(attr.name)) el.removeAttribute(attr.name);
      }
      if (el.tagName === "INPUT" && el.getAttribute("type") !== "checkbox") { el.remove(); continue; }
      if (el.hasAttribute("width") && !/^\d{1,4}%?$/.test(el.getAttribute("width"))) el.removeAttribute("width");
      if (el.tagName === "IMG") {
        const src = el.getAttribute("src") || "";
        if (/^https?:\/\//i.test(src)) { /* remote picture, as in any note */ }
        else if (/^data:image\/(png|jpeg|gif|webp);/i.test(src)) { /* inline picture */ }
        else if (!/^[a-z][a-z0-9+.-]*:/i.test(src) && resolveRepoPath(src) !== null) el.setAttribute("src", submoduleFileUrl(resolveRepoPath(src)));
        else el.removeAttribute("src");
      }
      if (el.tagName === "A") {
        const href = el.getAttribute("href") || "";
        if (/^https?:\/\//i.test(href) || /^mailto:/i.test(href)) {
          el.setAttribute("target", "_blank");
          el.setAttribute("rel", "noopener noreferrer");
        } else if (href.startsWith("#")) {
          el.removeAttribute("href");
        } else if (!/^[a-z][a-z0-9+.-]*:/i.test(href) && resolveRepoPath(href.split("#")[0]) !== null) {
          el.dataset.repoPath = resolveRepoPath(href.split("#")[0]);
          el.setAttribute("href", "#");
        } else {
          el.removeAttribute("href");
        }
      }
      walk(el);
    }
  };
  walk(tpl.content);
  const box = document.createElement("div");
  box.appendChild(tpl.content);
  return box.innerHTML;
}

// Opens one file of the submodule in the same viewer dialog attachments use.
async function openSubmoduleFile(repoPath) {
  const kind = submoduleKindFor(repoPath);
  const url = submoduleFileUrl(repoPath);
  const name = repoPath.split("/").pop();
  if (kind === "pdf") {
    attachmentViewerBody.innerHTML = `<iframe src="${url}" title="${escapeAttr(name)}" allowfullscreen></iframe>`;
  } else if (kind === "image") {
    attachmentViewerBody.innerHTML = `<img src="${url}" alt="${escapeAttr(name)}" />`;
  } else if (kind === "md") {
    return openRepoFile(repoPath);
  } else {
    return;
  }
  attachmentViewerBody.classList.remove("is-document");
  if (!attachmentViewerDialog.open) attachmentViewerDialog.showModal();
}

// --- a markdown file of a submodule's repo, in the same editor as any note ---
// Same editor, same toolbar (attach a note or a file, history, rename,
// delete, read mode, fullscreen) and same autosave with merge (see
// saveCurrentDoc). What's different is underneath: every change is a commit
// on the repository itself, the history is the repo's, and a repo has no
// item header — ownership, status, tags — to show.

function submoduleFileBase() {
  return scope.type === "project" ? `/api/projects/${scope.slug}/submodule-file` : `/api/knowledge-bases/${scope.slug}/submodule-file`;
}

function submoduleHistoryBase() {
  return scope.type === "project" ? `/api/projects/${scope.slug}/submodule-history` : `/api/knowledge-bases/${scope.slug}/submodule-history`;
}

function repoFileDir() {
  return repoFile.path.includes("/") ? repoFile.path.slice(0, repoFile.path.lastIndexOf("/")) : "";
}

// a link the repo itself understands (relative to the note, as on Forgejo) — the preview resolves it the same way
function repoRelativeLink(name) {
  return encodeURI(name).replace(/\(/g, "%28").replace(/\)/g, "%29");
}

// The attach-note / attach-file pickers for a repo note: the other notes, or
// the pictures and PDFs, in the note's own folder of the repo (an item's
// pickers likewise list its own folder's attachments).
async function renderRepoPickerList(mode, filterText) {
  const dir = repoFileDir();
  const res = await fetch(`${submoduleFilesUrl()}?folder=${encodeURIComponent(dir ? `${activeSubmodule}/${dir}` : activeSubmodule)}`);
  const entries = res.ok ? (await res.json()).entries : [];
  const self = repoFile.path.split("/").pop();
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
  metaSummary.innerHTML = `<span class="meta-title type-title-m">${escapeAttr(repoFile.path.split("/").pop())}</span><span class="meta-id">git repository · ${escapeAttr(activeSubmodule)}/${escapeAttr(repoFile.path)}</span>`;
}

async function renameRepoFile() {
  const current = repoFile.path.split("/").pop();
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
    body: JSON.stringify({ path: `${activeSubmodule}/${repoFile.path}`, to: `${activeSubmodule}/${newPath}` }),
  });
  if (r.ok) {
    repoFile.path = newPath;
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
  if (!confirm(`Delete ${repoFile.path.split("/").pop()}? This becomes a commit on the repository (the history keeps it).`)) return;
  const r = await fetch(`${submoduleEntriesUrl()}?path=${encodeURIComponent(`${activeSubmodule}/${repoFile.path}`)}`, { method: "DELETE" });
  if (r.ok) {
    cancelPendingAutosave(); // nothing left to flush on close — the file's gone
    docDirty = false;
    editorDialog.close();
    renderCurrentView();
  } else {
    const detail = (await r.json().catch(() => ({}))).detail;
    saveStatus.style.color = "var(--danger)";
    saveStatus.textContent = (typeof detail === "string" && detail) || "Could not delete this file.";
  }
}

function leaveRepoFileMode() {
  if (!repoFile) return;
  for (const [el, wasHidden] of repoFile.hidden) el.hidden = wasHidden;
  repoFile = null;
}

async function openRepoFile(repoPath) {
  if ((repoFile || currentId) && !(await readyToLeaveDoc())) return;
  const res = await fetch(submoduleFileUrl(repoPath));
  if (!res.ok) {
    showToast((await res.json().catch(() => ({}))).detail || "Could not open this file.", "error");
    return;
  }
  const text = await res.text();
  cancelPendingAutosave();
  stopPresence();
  currentId = null;
  const canEdit = currentRoleForScope() !== "guest";
  if (!repoFile) {
    // only what a repo has no counterpart for: an owner to transfer, a task's Now, who else has it open
    const controls = [transferOwnerBtn, nowBtn, presenceIndicator];
    repoFile = { hidden: new Map(controls.map((el) => [el, el.hidden])) };
    for (const el of controls) el.hidden = true;
  }
  repoFile.path = repoPath;
  currentVersion = res.headers.get("X-Content-Version") || "";
  docDirty = false;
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

// a link inside the preview to another file of the same repo opens it in place
preview.addEventListener("click", (e) => {
  const a = repoFile && e.target.closest("a[data-repo-path]");
  if (!a) return;
  e.preventDefault();
  const path = a.dataset.repoPath;
  const kind = submoduleKindFor(path);
  if (kind === "md") openRepoFile(path);
  else if (kind) openSubmoduleFile(path);
});

function submoduleUploadUrl() {
  return scope.type === "project" ? `/api/projects/${scope.slug}/submodule-upload` : `/api/knowledge-bases/${scope.slug}/submodule-upload`;
}

function submoduleEntriesUrl() {
  return scope.type === "project" ? `/api/projects/${scope.slug}/submodule-entries` : `/api/knowledge-bases/${scope.slug}/submodule-entries`;
}

function isRepoPath(path) {
  return !!activeSubmodule && (path === activeSubmodule || path.startsWith(`${activeSubmodule}/`));
}

async function repoRequest(method, url, body) {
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
  if (await repoRequest("DELETE", `${submoduleEntriesUrl()}?path=${encodeURIComponent(`${currentNoteFolder}/${entry.name}`)}`)) renderCurrentView();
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
  const from = `${currentNoteFolder}/${entry.name}`;
  if (await repoRequest("POST", `${submoduleEntriesUrl()}/move`, { path: from, to: `${currentNoteFolder}/${name}` })) renderCurrentView();
}

async function moveRepoEntry(fullPath, destFolder) {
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
  if (userProfiles[author]) return avatarHTML(author, "avatar-owner") + " " + displayNameFor(author);
  return escapeAttr(author);
}

function repoEntryIcon(kind) {
  return { dir: "folder", md: "description", pdf: "picture_as_pdf", image: "image" }[kind];
}

function openRepoEntry(entry, data) {
  if (entry.kind === "dir") {
    currentNoteFolder = `${currentNoteFolder}/${entry.name}`;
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
    e.dataTransfer.setData("text/plain", `repo:${currentNoteFolder}/${entry.name}`);
  });
  el.addEventListener("dragend", () => el.classList.remove("dragging"));
}

// The same list/grid, breadcrumb, new note / folder / upload, rename, delete and drag-to-move as a normal folder — on the repository, where every change is a commit. (No owner header, no per-folder permissions: anyone who can edit here can push.)
async function renderSubmoduleBrowser(container, mode) {
  container.innerHTML = '<p class="muted">Loading…</p>';
  renderNotesBreadcrumb();
  const res = await fetch(`${submoduleFilesUrl()}?folder=${encodeURIComponent(currentNoteFolder)}`);
  if (!res.ok) {
    container.innerHTML = `<p class="muted">${escapeAttr((await res.json()).detail || "Could not load this repository.")}</p>`;
    return;
  }
  const data = await res.json();
  activeSubmodule = data.submodule;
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
  if (settingsBtn) settingsBtn.addEventListener("click", () => openFolderSettings(submoduleFolderFor(currentNoteFolder)));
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
    if (entry.kind === "dir") makeFolderDropTarget(el, `${currentNoteFolder}/${entry.name}`);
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
        `<span>${repoAuthorHTML(entry.author)}</span><span>${entry.modified || ""}</span>`;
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

async function renderNotesList() {
  if (submoduleFolderFor(currentNoteFolder)) return renderSubmoduleBrowser(notesListView, "list");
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
      `<span class="notes-name-cell"><span class="material-symbols-outlined icon-inline" aria-hidden="true">${icon}</span> ${folder.path.split("/").pop()}${canEditScope ? rowSettingsButtonHTML("Folder settings") : ""}</span><span></span><span></span>`;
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
      `<span class="notes-name-cell"><span class="material-symbols-outlined icon-inline" aria-hidden="true">description</span> ${note.title || note.id}${isOwner ? rowDeleteButtonHTML("Delete note") : ""}</span>` +
      `<span>${note.owner ? avatarHTML(note.owner, "avatar-owner") + " " + displayNameFor(note.owner) : ""}</span>` +
      `<span>${note.updated || ""}</span>`;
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
      `<span class="notes-name-cell"><span class="material-symbols-outlined icon-inline" aria-hidden="true">${attachmentIconFor(att.filename)}</span> ${att.filename}${isOwner ? rowDeleteButtonHTML("Delete attachment") : ""}</span>` +
      `<span>${att.owner ? avatarHTML(att.owner, "avatar-owner") + " " + displayNameFor(att.owner) : ""}</span>` +
      `<span>${att.uploaded || ""}</span>`;
    row.addEventListener("click", () => openAttachmentViewer(att));
    if (isOwner) row.querySelector(".row-delete-btn").addEventListener("click", (e) => deleteAttachment(att, e));
    table.appendChild(row);
  }
  notesListView.appendChild(table);
}

async function renderNotesGrid() {
  if (submoduleFolderFor(currentNoteFolder)) return renderSubmoduleBrowser(notesGridView, "grid");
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
      `<div class="notes-tile-name">${folder.path.split("/").pop()}</div>` +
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
      `<span class="notes-tile-name">${note.title || note.id}</span>` +
      `</div>` +
      `<div class="notes-tile-preview">${note.excerpt || ""}</div>` +
      `<div class="notes-tile-footer">${note.owner ? avatarHTML(note.owner, "avatar-owner") + `<span class="notes-tile-owner-name">${displayNameFor(note.owner)}</span>` : ""}</div>` +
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
      `<span class="notes-tile-name">${att.filename}</span>` +
      `</div>` +
      `<div class="notes-tile-footer">${att.owner ? avatarHTML(att.owner, "avatar-owner") + `<span class="notes-tile-owner-name">${displayNameFor(att.owner)}</span>` : ""}</div>` +
      (isOwner ? rowDeleteButtonHTML("Delete attachment") : "");
    tile.addEventListener("click", () => openAttachmentViewer(att));
    if (isOwner) tile.querySelector(".row-delete-btn").addEventListener("click", (e) => deleteAttachment(att, e));
    grid.appendChild(tile);
  }
  notesGridView.appendChild(grid);
}

newFolderBtn.addEventListener("click", async () => {
  const name = prompt("New folder name:");
  if (!name || !name.trim()) return;
  const path = currentNoteFolder ? `${currentNoteFolder}/${name.trim()}` : name.trim();
  if (submoduleFolderFor(currentNoteFolder)) {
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

// Admin-only, matching the server's own require_project_admin gate on
// PUT .../statuses/{status}/color — not worth letting an editor/guest see
// a control the API would just 403 anyway.
async function setStatusColor(status, color) {
  const res = await fetch(`/api/projects/${scope.slug}/statuses/${encodeURIComponent(status)}/color`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ color }),
  });
  if (res.ok) {
    scopeConfig.status_colors = (await res.json()).status_colors;
    renderCurrentView();
  } else {
    showToast((await res.json()).detail || "Could not save that color.", "error");
  }
}

async function renderKanban() {
  kanbanView.innerHTML = "";
  const canEdit = currentRoleForScope() !== "guest";
  const canManageColors = currentRoleForScope() === "admin";
  const statuses = visibleStatuses();
  const tasks = boardTasks();
  for (const status of statuses) {
    const column = document.createElement("div");
    column.className = "kanban-column";
    if (isArchivedStatus(status)) column.classList.add("status-archived");
    column.dataset.status = status;
    const cardsWrap = document.createElement("div");
    cardsWrap.className = "kanban-cards";
    const inColumn = tasks.filter((t) => t.status === status);

    const bg = statusColorFor(status) || "transparent";
    if (statusColorFor(status)) {
      column.classList.add("has-status-color");
      column.style.setProperty("--col-color", bg);
    }
    const header = document.createElement("div");
    header.className = "kanban-column-header";
    header.style.background = bg;
    header.style.color = statusColorFor(status) ? readableTextOn(bg) : "var(--on-surface-variant)";
    header.innerHTML = `<h3>${status}${isArchivedStatus(status) ? " · archived" : ""} (${inColumn.length})</h3>`;
    if (canManageColors) {
      const colorInput = document.createElement("input");
      colorInput.type = "color";
      colorInput.className = "status-color-input";
      colorInput.value = statusColorFor(status) || "#ffffff";
      colorInput.title = `Color for "${status}"`;
      colorInput.addEventListener("input", () => {
        header.style.background = colorInput.value;
        header.style.color = readableTextOn(colorInput.value);
        column.classList.add("has-status-color");
        column.style.setProperty("--col-color", colorInput.value);
      });
      colorInput.addEventListener("change", () => setStatusColor(status, colorInput.value));
      header.appendChild(colorInput);
    }
    column.appendChild(header);

    for (const task of sortByPriority(inColumn)) {
      const card = document.createElement("div");
      card.className = "kanban-card";
      const canMove = canEdit && task.owner === currentUser(); // see makeItemCard
      card.draggable = canMove;
      card.dataset.id = task.id;
      const dueBit = task.due_date ? `<span class="card-meta">due ${task.due_date}</span>` : "";
      card.innerHTML = `${task.title || task.id}${dueBit}` + researchLineHTML(task) + badgesRowHTML(task) + peopleRowHTML(task);
      card.addEventListener("click", () => openItem(task.id));
      if (task.type === "task" && scope && scope.type === "project") card.appendChild(makeCardActions(scope.slug, task, canEdit));
      if (canMove) {
        card.addEventListener("dragstart", (e) => {
          card.classList.add("dragging");
          e.dataTransfer.setData("text/plain", task.id);
        });
        card.addEventListener("dragend", () => card.classList.remove("dragging"));
      }
      cardsWrap.appendChild(card);
    }

    if (canEdit) {
      const addRow = document.createElement("div");
      addRow.className = "status-add-row";
      addRow.textContent = "+ Add";
      addRow.addEventListener("click", () => openCreateDialog({ status }));
      cardsWrap.appendChild(addRow);
    }

    column.appendChild(cardsWrap);

    if (canEdit) {
      column.addEventListener("dragover", (e) => {
        e.preventDefault();
        column.classList.add("drag-over");
      });
      column.addEventListener("dragleave", () => column.classList.remove("drag-over"));
      column.addEventListener("drop", async (e) => {
        e.preventDefault();
        column.classList.remove("drag-over");
        const taskId = e.dataTransfer.getData("text/plain");
        await moveTaskToStatus(taskId, status);
      });
    }

    kanbanView.appendChild(column);
  }
}

async function moveTaskToStatus(taskId, newStatus) {
  // itemsCache already carries the full frontmatter (see _list_items server
  // side), so the header endpoint's full-replace contract just needs that
  // plus the one field being dragged-and-dropped into a new value
  const item = itemsCache.find((i) => i.id === taskId);
  if (!item || item.status === newStatus) return;

  const saveRes = await fetch(`${itemsBaseUrl()}/${taskId}/header`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      status: newStatus,
      due_date: item.due_date || null,
      priority: item.priority || null,
      tags: item.tags || [],
      assigned_to: item.assigned_to || [],
      parent: item.parent || null,
    }),
  });
  if (saveRes.ok) {
    await loadItems();
  } else {
    const err = await saveRes.json();
    showToast(err.detail || "Could not change status.", "error");
  }
}

function setView(view) {
  currentView = view;
  homeView.hidden = view !== "home";
  listView.hidden = view !== "list";
  kanbanView.hidden = view !== "kanban";
  membersView.hidden = view !== "members";
  notesListView.hidden = view !== "notes-list";
  notesGridView.hidden = view !== "notes-grid";
  for (const btn of viewToggle.querySelectorAll("button")) {
    btn.classList.toggle("active", btn.dataset.view === view);
  }
  for (const btn of notesViewToggle.querySelectorAll("button")) {
    btn.classList.toggle("active", btn.dataset.view === view);
  }
  renderCurrentView();
}

for (const btn of viewToggle.querySelectorAll("button")) {
  btn.addEventListener("click", () => setView(btn.dataset.view));
}
for (const btn of notesViewToggle.querySelectorAll("button")) {
  btn.addEventListener("click", () => setView(btn.dataset.view));
}

// --- creating a new item ---

const dialog = document.getElementById("new-dialog");
const newTitle = document.getElementById("new-title");
const newTemplate = document.getElementById("new-template");
const newPriority = document.getElementById("new-priority");
const newPriorityLabel = document.getElementById("new-priority-label");

let pendingCreateType = "task";
let pendingCreateStatus = null;
let pendingCreateParent = null;
let pendingCreateFolder = null;
let pendingCreateKind = null; // research workflow only — see openCreateDialog
const newParent = document.getElementById("new-parent");
const newHypothesis = document.getElementById("new-hypothesis");
const newProof = document.getElementById("new-proof");
const newArtifactType = document.getElementById("new-artifact-type");

// where this dialog's templates live — an investigation/artifact has its own folder (config.template_dir_for)
function templateTypeKey() {
  return pendingCreateType === "task" && ["investigation", "artifact"].includes(pendingCreateKind) ? pendingCreateKind : pendingCreateType;
}

// --- template picker + its create/edit dialog (a template is global, not
// scoped to a project/kb — see docs/design/schema.md#templates) ---

async function refreshTemplateOptions(selectName) {
  const res = await fetch("/api/templates");
  const data = await res.json();
  const options = data[templateTypeKey()] || [];
  newTemplate.innerHTML = '<option value="">— none —</option>' +
    options.map((name) => `<option value="${name}">${name}</option>`).join("");
  if (selectName && options.includes(selectName)) newTemplate.value = selectName;
  templateEditBtn.disabled = !newTemplate.value;
}

async function openCreateDialog(opts) {
  if (!scope) return;
  opts = opts || {};
  document.getElementById("new-form-status").textContent = "";
  pendingCreateType = opts.type || (scope.type === "kb" ? "knowledge" : (contentFilter in BOARD_KINDS ? "task" : "knowledge"));
  pendingCreateStatus = opts.status || null;
  pendingCreateParent = opts.parent || null;
  pendingCreateFolder = opts.folder !== undefined ? opts.folder : (pendingCreateType === "knowledge" ? currentNoteFolder : null);

  newTitle.value = "";
  // a note in a git repo folder is a bare .md file: no template, no header
  newTemplate.closest("label").hidden = !!(pendingCreateType === "knowledge" && submoduleFolderFor(pendingCreateFolder || ""));
  newPriority.innerHTML = priorityOptionsHTML("");
  newPriorityLabel.hidden = pendingCreateType !== "task";

  pendingCreateKind = pendingCreateType === "task" && scope.type === "project" && scopeConfig && scopeConfig.research
    ? opts.kind || boardKind()
    : null;
  // a task always belongs to an investigation — picked here, not afterwards
  const needsParent = pendingCreateKind === "task";
  document.getElementById("new-parent-label").hidden = !needsParent;
  newParent.required = needsParent;
  if (needsParent) {
    newParent.innerHTML = '<option value="">— pick an investigation —</option>' +
      investigations().map((i) => `<option value="${escapeAttr(i.id)}">${escapeAttr(i.title || i.id)}</option>`).join("");
    newParent.value = pendingCreateParent || "";
  }
  document.getElementById("new-hypothesis-label").hidden = pendingCreateKind !== "investigation";
  document.getElementById("new-proof-label").hidden = pendingCreateKind !== "investigation";
  document.getElementById("new-artifact-type-label").hidden = pendingCreateKind !== "artifact";
  newHypothesis.value = "";
  newProof.value = "";
  newArtifactType.value = "paper";
  await refreshTemplateOptions(pendingCreateKind ? { investigation: "investigation.md", artifact: `${newArtifactType.value}.md`, task: "engineering.md" }[pendingCreateKind] : null);

  dialog.showModal();
  newTitle.focus();
}

const templateEditorDialog = document.getElementById("template-editor-dialog");
const templateEditorTitle = document.getElementById("template-editor-title");
const templateEditorName = document.getElementById("template-editor-name");
// same Markdown editor as notes (see createMarkdownEditor), not a bare textarea
const templateEditor = createMarkdownEditor(document.getElementById("template-editor-body"), {
  placeholder: "Markdown the new item starts with — frontmatter, headings, $math$…",
});
const templateEditorStatus = document.getElementById("template-editor-status");
const templateEditBtn = document.getElementById("template-edit-btn");

newTemplate.addEventListener("change", () => { templateEditBtn.disabled = !newTemplate.value; });
// each artifact type has a template of the same name — follow the type unless one was picked by hand
newArtifactType.addEventListener("change", () => {
  const options = [...newTemplate.options].map((o) => o.value);
  if (!newTemplate.value || ["paper.md", "patent.md", "release.md"].includes(newTemplate.value)) {
    const match = `${newArtifactType.value}.md`;
    if (options.includes(match)) newTemplate.value = match;
    templateEditBtn.disabled = !newTemplate.value;
  }
});

document.getElementById("template-new-btn").addEventListener("click", () => {
  templateEditorTitle.textContent = `New ${templateTypeKey()} template`;
  templateEditorName.value = "";
  templateEditorName.disabled = false;
  templateEditor.setValue("");
  templateEditorStatus.textContent = "";
  templateEditorDialog.showModal();
  templateEditor.refresh(); // laid out while the dialog was closed — remeasure now that it's visible
  templateEditorName.focus();
});

templateEditBtn.addEventListener("click", async () => {
  if (!newTemplate.value) return;
  const name = newTemplate.value;
  templateEditorTitle.textContent = `Edit ${name}`;
  templateEditorName.value = name;
  // renaming here would just create a second file under the new name (the
  // server has no separate rename op — see config.set_template) rather
  // than rename the existing one, so this stays disabled to avoid that
  // surprise; delete + re-create under a new name if that's really wanted.
  templateEditorName.disabled = true;
  templateEditor.setValue("");
  templateEditorStatus.textContent = "Loading…";
  templateEditorDialog.showModal();
  templateEditor.refresh();
  const res = await fetch(`/api/templates/${templateTypeKey()}/${encodeURIComponent(name)}`);
  if (res.ok) {
    templateEditor.setValue((await res.json()).body);
    templateEditorStatus.textContent = "";
  } else {
    templateEditorStatus.textContent = "Could not load this template.";
  }
});

document.getElementById("template-editor-cancel").addEventListener("click", () => templateEditorDialog.close());
closeOnBackdropClick(templateEditorDialog);

document.getElementById("template-editor-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = templateEditorName.value.trim();
  if (!name) {
    templateEditorStatus.textContent = "Name can't be empty.";
    return;
  }
  const res = await fetch(`/api/templates/${templateTypeKey()}/${encodeURIComponent(name)}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ body: templateEditor.getValue() }),
  });
  if (res.ok) {
    const saved = await res.json();
    templateEditorDialog.close();
    await refreshTemplateOptions(saved.name);
  } else {
    templateEditorStatus.textContent = (await res.json()).detail || "Could not save template.";
  }
});

// Notes has three things "+" can create (note/folder/upload), so it opens
// a small menu; Tasks only ever has the one (a task), so it skips the menu
// and creates directly, same as before this button grew a dropdown.
newBtn.addEventListener("click", () => {
  if (isNotesContext()) {
    newMenu.hidden = !newMenu.hidden;
  } else {
    openCreateDialog();
  }
});
newNoteMenuItem.addEventListener("click", () => {
  newMenu.hidden = true;
  openCreateDialog();
});
newMenu.addEventListener("click", (e) => {
  if (e.target.closest(".dropdown-menu-item")) newMenu.hidden = true;
});
document.addEventListener("click", (e) => {
  if (!newMenu.hidden && !newMenuWrap.contains(e.target)) newMenu.hidden = true;
});

document.getElementById("new-cancel").addEventListener("click", () => dialog.close());
closeOnBackdropClick(dialog);

document.getElementById("new-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const body = {
    type: pendingCreateType,
    title: newTitle.value.trim(),
    template: newTemplate.value || null,
  };
  if (pendingCreateType === "task" && newPriority.value) body.priority = newPriority.value;
  if (pendingCreateStatus) body.status = pendingCreateStatus;
  if (pendingCreateParent) body.parent = pendingCreateParent;
  if (pendingCreateFolder) body.folder = pendingCreateFolder;
  if (pendingCreateKind) {
    body.kind = pendingCreateKind;
    if (pendingCreateKind === "task") body.parent = newParent.value || null;
    if (pendingCreateKind === "investigation") {
      body.hypothesis = newHypothesis.value;
      body.proof_criterion = newProof.value;
    }
    if (pendingCreateKind === "artifact") {
      body.artifact_type = newArtifactType.value;
      delete body.parent;
    }
  }
  if (pendingCreateType === "knowledge" && submoduleFolderFor(pendingCreateFolder || "")) {
    // a note in a git repo folder: a plain .md file (no header), committed there
    const slug = body.title.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "note";
    const r = await fetch(submoduleEntriesUrl(), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: `${pendingCreateFolder}/${slug}.md`, kind: "note", content: `# ${body.title}\n\n` }),
    });
    if (r.ok) {
      dialog.close();
      renderCurrentView();
      openSubmoduleFile(`${(await r.json()).path}`);
    } else {
      const err = await r.json().catch(() => ({}));
      document.getElementById("new-form-status").textContent = (typeof err.detail === "string" && err.detail) || "Could not create the note.";
    }
    return;
  }
  const res = await fetch(itemsBaseUrl(), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (res.ok) {
    const created = await res.json();
    dialog.close();
    await loadItems();
    openItem(created.id);
  } else {
    const err = await res.json();
    // inline, not a toast: this dialog can now open nested inside the
    // editor dialog (creating a subtask) — a toast would render behind
    // both dialogs' backdrops (see closeOnBackdropClick's comment on
    // <dialog> stacking), same reason transfer-ownership's error stayed
    // as an inline/native prompt instead
    document.getElementById("new-form-status").textContent = err.detail || "Error while creating the item.";
  }
});

checkSession();
