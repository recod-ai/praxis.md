// views/current.js — loading items and switching between views

import { state } from "../core/state.js";
import { isNotesContext, itemsBaseUrl, loadNoteFolders } from "../core/scope.js";
import { notesViewToggle, viewToggle } from "./nav.js";
import { renderMembers } from "./scope-settings.js";
import { homeView, renderHome } from "./home.js";
import { renderListView } from "./list.js";
import { kanbanView, renderKanban } from "./kanban.js";
import { notesGridView, notesListView, renderNotesGrid, renderNotesList } from "./notes.js";

export const listView = document.getElementById("list-view");
const membersView = document.getElementById("members-view");

// --- list / kanban views ---

export async function loadItems() {
  if (!state.scope) return;
  const res = await fetch(itemsBaseUrl());
  if (!res.ok) {
    state.itemsCache = [];
    listView.innerHTML = "";
    return;
  }
  state.itemsCache = await res.json();
  if (isNotesContext()) await loadNoteFolders();
  renderCurrentView();
}

export function renderCurrentView() {
  if (state.currentView === "home") renderHome();
  else if (state.currentView === "kanban") renderKanban();
  else if (state.currentView === "members") renderMembers();
  else if (state.currentView === "notes-list") renderNotesList();
  else if (state.currentView === "notes-grid") renderNotesGrid();
  else renderListView();
}

export function setView(view) {
  state.currentView = view;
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

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  for (const btn of viewToggle.querySelectorAll("button")) {
    btn.addEventListener("click", () => setView(btn.dataset.view));
  }
  for (const btn of notesViewToggle.querySelectorAll("button")) {
    btn.addEventListener("click", () => setView(btn.dataset.view));
  }
}
