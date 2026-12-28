// views/nav.js — the sidebar navigation tree and scope selection

import { escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { currentUser } from "../core/session.js";
import { currentRoleForScope, sectionScopes } from "../core/scope.js";
import { BOARD_KINDS, BOARD_LABELS } from "../core/items.js";
import { connectScopeEvents, disconnectScopeEvents } from "../core/events.js";
import { homeFilter } from "./home.js";
import { loadItems, setView } from "./current.js";

// --- the sidebar's elements, and the main toolbar's that switch views ---

const navHome = document.getElementById("nav-home");
const navProjects = document.getElementById("nav-projects");
const navKbs = document.getElementById("nav-kbs");
const newProjectBtn = document.getElementById("new-project-btn");
const newKbBtn = document.getElementById("new-kb-btn");
export const viewToggle = document.getElementById("view-toggle");
export const mainTitle = document.getElementById("main-title");
export const notesViewToggle = document.getElementById("notes-view-toggle");
export const newMenuWrap = document.getElementById("new-menu-wrap");
const navArchivedSection = document.getElementById("nav-archived-section");
const navArchived = document.getElementById("nav-archived");
const navHiddenSection = document.getElementById("nav-hidden-section");
const navHidden = document.getElementById("nav-hidden");

// --- nav tree (Home / Projects / Note Bases, ClickUp-style) ---

// A group's own toggle row reads icon, then name, then the expand/collapse
// caret last — a fixed representative icon per *kind* of group (not yet a
// per-project custom one — that'd need its own picker/config field, not
// built here), in the same Material Symbols family as every other icon in
// the app rather than a raw emoji.
function groupToggleHTML(icon, name, expanded) {
  return `<span class="material-symbols-outlined icon-inline" aria-hidden="true">${escapeAttr(icon)}</span>` +
    `<span class="nav-item-label">${escapeAttr(name)}</span>` +
    `<span class="material-symbols-outlined icon-inline" aria-hidden="true">${expanded ? "expand_more" : "chevron_right"}</span>`;
}

// Projects start collapsed — a research project has four entries under it.
// The one being viewed opens on its own; what someone opens or closes by
// hand is remembered for the session, across nav re-renders.
const expandedProjects = new Set();

function projectNavEl(p) {
  const group = document.createElement("div");
  group.className = "nav-group";
  const icon = p.icon || "folder";

  const header = document.createElement("div");
  header.className = "nav-group-header";

  const toggle = document.createElement("button");
  toggle.className = "nav-item nav-project-toggle";
  if (state.scope && state.scope.type === "project" && state.scope.slug === p.slug) expandedProjects.add(p.slug);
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
  return group;
}

function renderProjectsNav(projects) {
  renderSectioned(navProjects, "projects", projects, projectNavEl);
}

function kbNavEl(k) {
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
  return group;
}

function renderKbsNav(kbs) {
  renderSectioned(navKbs, "kbs", kbs, kbNavEl);
}

// --- Phase 3: pinned first, then one collapsible section per group ---

// One key for every collapsed sidebar section, under the praxis.<area>.<name>
// scheme spec/07 C14 asks for: a JSON list of "<list>:<section>" ids.
const NAV_COLLAPSED_KEY = "praxis.nav.collapsed";

function collapsedSections() {
  try {
    return new Set(JSON.parse(localStorage.getItem(NAV_COLLAPSED_KEY) || "[]"));
  } catch {
    return new Set();
  }
}

function setSectionCollapsed(id, collapsed) {
  const set = collapsedSections();
  if (collapsed) set.add(id);
  else set.delete(id);
  localStorage.setItem(NAV_COLLAPSED_KEY, JSON.stringify([...set]));
}

function renderSectioned(container, list, entries, makeEl) {
  container.innerHTML = "";
  if (!entries.length) {
    container.innerHTML = '<div class="nav-empty">none yet</div>';
    return;
  }
  const collapsed = collapsedSections();
  for (const section of sectionScopes(entries)) {
    if (!section.title) {
      for (const e of section.items) container.appendChild(makeEl(e));
      continue;
    }
    const id = `${list}:${section.id}`;
    const wrap = document.createElement("div");
    wrap.className = "nav-subsection";
    const head = document.createElement("button");
    head.type = "button";
    head.className = "nav-subsection-title";
    const body = document.createElement("div");
    body.className = "nav-subsection-body";
    const paint = () => {
      const open = !body.hidden;
      head.setAttribute("aria-expanded", String(open));
      head.innerHTML = `<span class="material-symbols-outlined icon-inline" aria-hidden="true">${open ? "expand_more" : "chevron_right"}</span>` +
        `<span>${escapeAttr(section.title)}</span><span class="nav-subsection-count">${section.items.length}</span>`;
    };
    // the section holding the scope being viewed always opens
    const holdsCurrent = section.items.some((e) => state.scope && state.scope.slug === e.slug);
    body.hidden = collapsed.has(id) && !holdsCurrent;
    paint();
    head.addEventListener("click", () => {
      body.hidden = !body.hidden;
      setSectionCollapsed(id, body.hidden);
      paint();
    });
    for (const e of section.items) body.appendChild(makeEl(e));
    wrap.append(head, body);
    container.appendChild(wrap);
  }
}

// One flat list mixing archived projects and note bases together (unlike
// the expandable per-scope groups above) — this section is meant to stay
// out of the way, not offer the same Tasks/Notes sub-navigation. The main
// row opens straight into the scope's primary view; the gear still opens
// Settings, where the same toggle that archived it can unarchive it.
function renderArchivedNav(projects, kbs, section = navArchivedSection, list = navArchived) {
  const entries = [
    ...projects.map((p) => ({ ...p, kind: "project" })),
    ...kbs.map((k) => ({ ...k, kind: "kb" })),
  ].sort((a, b) => (a.name || a.slug).localeCompare(b.name || b.slug));

  section.hidden = entries.length === 0;
  list.innerHTML = "";
  for (const e of entries) {
    const row = document.createElement("div");
    row.className = "nav-group-header";

    const btn = document.createElement("button");
    btn.className = "nav-item nav-project-toggle nav-archived-item";
    const icon = e.icon || (e.kind === "kb" ? "menu_book" : "folder");
    btn.innerHTML = `<span class="material-symbols-outlined icon-inline" aria-hidden="true">${escapeAttr(icon)}</span>` +
      `<span class="nav-item-label">${escapeAttr(e.name || e.slug)}</span>`;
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
    list.appendChild(row);
  }
}

// Refreshes just the nav tree's contents (e.g. after renaming a note base,
// so the new name shows up there) — unlike loadNav(), this never
// navigates anywhere, so it's safe to call while the user is looking at
// something other than Home.
export async function refreshNavLists() {
  const user = currentUser();
  if (!user) {
    navProjects.innerHTML = "";
    navKbs.innerHTML = "";
    navArchived.innerHTML = "";
    navArchivedSection.hidden = true;
    navHidden.innerHTML = "";
    navHiddenSection.hidden = true;
    return;
  }
  const [projectsRes, kbsRes] = await Promise.all([
    fetch("/api/projects"),
    fetch("/api/knowledge-bases"),
  ]);
  const projects = projectsRes.ok ? await projectsRes.json() : [];
  const kbs = kbsRes.ok ? await kbsRes.json() : [];
  // archived wins over hidden: an archived scope is listed under Archived only
  renderProjectsNav(projects.filter((p) => !p.archived && !p.hidden));
  renderKbsNav(kbs.filter((k) => !k.archived && !k.hidden));
  renderArchivedNav(projects.filter((p) => p.archived), kbs.filter((k) => k.archived));
  renderArchivedNav(projects.filter((p) => p.hidden && !p.archived), kbs.filter((k) => k.hidden && !k.archived), navHiddenSection, navHidden);
  updateNavActive();
}

export async function loadNav() {
  await refreshNavLists();
  selectHome();
}

function updateNavActive() {
  document.querySelectorAll(".nav-item, .nav-gear-btn").forEach((el) => {
    const key = el.dataset.type ? `${el.dataset.type}:${el.dataset.slug}` : el.dataset.nav;
    el.classList.toggle("active", key === state.activeNav);
  });
}

export function selectHome() {
  disconnectScopeEvents();
  state.scope = null;
  state.contentFilter = null;
  state.activeNav = "home";
  updateNavActive();
  mainTitle.textContent = "Home";
  homeFilter.hidden = false;
  viewToggle.hidden = true;
  notesViewToggle.hidden = true;
  newMenuWrap.hidden = true;
  setView("home");
}

export async function selectScope(type, slug, contentType) {
  state.scope = { type, slug };
  connectScopeEvents();
  const isSettings = contentType === "members" || contentType === "settings";
  state.contentFilter = isSettings ? null : contentType;
  state.activeNav = `${type === "project" ? `project-${contentType}` : `kb-${contentType}`}:${slug}`;
  state.currentId = null;
  state.currentVersion = null;
  state.currentNoteFolder = "";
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

  state.scopeConfig = null;
  if (type === "project") {
    const res = await fetch(`/api/projects/${slug}/config`);
    state.scopeConfig = res.ok ? await res.json() : null;
  } else if (type === "kb") {
    const res = await fetch(`/api/knowledge-bases/${slug}/config`);
    state.scopeConfig = res.ok ? await res.json() : null;
  }
  const canEdit = currentRoleForScope() !== "guest";
  const displayName = state.scopeConfig && state.scopeConfig.name ? state.scopeConfig.name : slug;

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

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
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

  navHome.addEventListener("click", selectHome);
}
