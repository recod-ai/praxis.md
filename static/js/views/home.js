// views/home.js — Home: buckets, personal tasks, empty states

import { escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { badgesRowHTML, sortByPriority } from "../core/items.js";
import { sectionScopes } from "../core/scope.js";
import { peopleRowHTML } from "../ui/avatars.js";
import { openItem } from "../editor/open-item.js";
import { selectScope } from "./nav.js";
import { makeCardActions, refreshHomeState, renderNowTab } from "./now.js";
import { renderRequestsTab } from "./requests.js";
import { loadItems } from "./current.js";
import { openCreateDialog } from "./create.js";

export const homeFilter = document.getElementById("home-filter");
export const homeView = document.getElementById("home-view");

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
  state.scope = { type: "project", slug: personal.slug };
  state.contentFilter = "tasks";
  openCreateDialog({ type: "task" });
}

export async function openTaskInProject(project, taskId) {
  state.scope = { type: "project", slug: project };
  state.contentFilter = "tasks";
  const cfgRes = await fetch(`/api/projects/${project}/config`);
  state.scopeConfig = cfgRes.ok ? await cfgRes.json() : null;
  await loadItems();
  openItem(taskId);
}

export async function renderHome() {
  homeView.innerHTML = "<p>Loading…</p>";
  await refreshHomeState();
  if (state.homeBucket === null) state.homeBucket = state.nowData.items.length ? "now" : "today";
  for (const b of homeFilter.querySelectorAll("button")) b.classList.toggle("active", b.dataset.bucket === state.homeBucket);

  homeView.innerHTML = "";
  if (state.homeBucket === "requests") {
    renderRequestsTab();
    return;
  }
  if (state.homeBucket === "to_close") {
    renderToCloseTab();
    return;
  }

  const addRow = document.createElement("div");
  addRow.id = "home-add-personal-task";
  addRow.innerHTML = `<button type="button" class="btn-tonal" id="add-personal-task-btn">+ Add personal task</button>`;
  homeView.appendChild(addRow);
  document.getElementById("add-personal-task-btn").addEventListener("click", addPersonalTask);

  if (state.homeBucket === "now") {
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
    .map((g) => ({ project: g.project, name: g.name, tasks: g.tasks.filter((t) => dateBucket(t.due_date) === state.homeBucket) }))
    .filter((g) => g.tasks.length);
  if (!filteredGroups.length) {
    await renderHomeEmptyState(homeView, groups);
    return;
  }
  for (const group of filteredGroups) {
    const section = document.createElement("div");
    section.className = "home-project-group";
    section.innerHTML = `<h2>${escapeAttr(group.name || group.project)}</h2>`;
    for (const task of sortByPriority(group.tasks)) {
      const card = document.createElement("div");
      card.className = "item-card";
      const dueBit = task.due_date ? `<span class="item-meta">due ${escapeAttr(task.due_date)}</span>` : "";
      card.innerHTML = `<span class="item-title">${escapeAttr(task.title || task.id)}</span>${dueBit}` +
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
  if (!state.toCloseData.length) {
    homeView.innerHTML = '<p class="muted">No investigation waiting to be closed.</p>';
    return;
  }
  const intro = document.createElement("p");
  intro.className = "muted";
  intro.textContent = "Every task of these investigations is done — fill in the outcome report and close them.";
  homeView.appendChild(intro);
  for (const group of state.toCloseData) {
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
  // what the sidebar shows: not archived, not hidden by this person
  const shown = (e) => !e.archived && !e.hidden;
  const projects = (pRes.ok ? await pRes.json() : []).filter(shown);
  const kbs = (kRes.ok ? await kRes.json() : []).filter(shown);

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
        `<span class="material-symbols-outlined" aria-hidden="true">${escapeAttr(icon)}</span>` +
        `<span class="home-quick-name">${escapeAttr(it.name || it.slug)}</span>`;
      card.addEventListener("click", () => onOpen(it));
      grid.appendChild(card);
    }
    grp.appendChild(grid);
    container.appendChild(grp);
  };

  // Pinned first, then by group, as in the sidebar (sectionScopes)
  for (const [label, list, icon, open] of [
    ["Projects", projects, "science", (p) => selectScope("project", p.slug, "tasks")],
    ["Note bases", kbs, "menu_book", (k) => selectScope("kb", k.slug, "knowledge")],
  ]) {
    for (const section of sectionScopes(list)) {
      makeGroup(section.title ? `${label} \u00b7 ${escapeAttr(section.title)}` : label, section.items, icon, open);
    }
  }

  if (!projects.length && !kbs.length) {
    const hint = document.createElement("p");
    hint.className = "home-empty-note";
    hint.textContent = "Create a project or note base from the sidebar to get started.";
    container.appendChild(hint);
  }
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  for (const btn of homeFilter.querySelectorAll("button")) {
    btn.addEventListener("click", () => {
      state.homeBucket = btn.dataset.bucket;
      for (const b of homeFilter.querySelectorAll("button")) b.classList.toggle("active", b === btn);
      renderHome();
    });
  }
}
