// views/list.js — the list view and item cards

import { escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { currentUser } from "../core/session.js";
import { currentRoleForScope } from "../core/scope.js";
import {
  badgesRowHTML, boardKind, boardTasks, isArchivedStatus, isResearchScope, KIND_LABELS, readableTextOn,
  researchLineHTML, sortByPriority, statusColorFor, visibleStatuses,
} from "../core/items.js";
import { peopleRowHTML } from "../ui/avatars.js";
import { openItem } from "../editor/open-item.js";
import { makeCardActions } from "./now.js";
import { listView } from "./current.js";
import { moveTaskToStatus } from "./kanban.js";
import { openCreateDialog } from "./create.js";

function makeItemCard(item, canEdit) {
  const card = document.createElement("div");
  card.className = "item-card";
  const dueBit = item.due_date ? `<span class="item-meta">due ${escapeAttr(item.due_date)}</span>` : "";
  card.innerHTML = `<span class="item-title">${escapeAttr(item.title || item.id)}</span>${dueBit}` +
    researchLineHTML(item) + badgesRowHTML(item) + peopleRowHTML(item);
  card.addEventListener("click", () => openItem(item.id));
  if (item.type === "task" && state.scope && state.scope.type === "project") card.appendChild(makeCardActions(state.scope.slug, item, canEdit));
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

export async function renderListView() {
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
    section.innerHTML = `<h2>${escapeAttr(status)}${archived ? " · archived" : ""} (${inStatus.length})</h2>`;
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
