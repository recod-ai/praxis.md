// views/kanban.js — the kanban view

import { escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { currentUser } from "../core/session.js";
import { currentRoleForScope, itemsBaseUrl } from "../core/scope.js";
import {
  badgesRowHTML, boardTasks, isArchivedStatus, readableTextOn, researchLineHTML, sortByPriority,
  statusColorFor, visibleStatuses,
} from "../core/items.js";
import { showToast } from "../ui/toast.js";
import { peopleRowHTML } from "../ui/avatars.js";
import { openItem } from "../editor/open-item.js";
import { makeCardActions } from "./now.js";
import { loadItems, renderCurrentView } from "./current.js";
import { openCreateDialog } from "./create.js";

export const kanbanView = document.getElementById("kanban-view");

// Admin-only, matching the server's own require_project_admin gate on
// PUT .../statuses/{status}/color — not worth letting an editor/guest see
// a control the API would just 403 anyway.
async function setStatusColor(status, color) {
  const res = await fetch(`/api/projects/${state.scope.slug}/statuses/${encodeURIComponent(status)}/color`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ color }),
  });
  if (res.ok) {
    state.scopeConfig.status_colors = (await res.json()).status_colors;
    renderCurrentView();
  } else {
    showToast((await res.json()).detail || "Could not save that color.", "error");
  }
}

export async function renderKanban() {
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
    header.innerHTML = `<h3>${escapeAttr(status)}${isArchivedStatus(status) ? " · archived" : ""} (${inColumn.length})</h3>`;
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
      const dueBit = task.due_date ? `<span class="card-meta">due ${escapeAttr(task.due_date)}</span>` : "";
      card.innerHTML = `${escapeAttr(task.title || task.id)}${dueBit}` + researchLineHTML(task) + badgesRowHTML(task) + peopleRowHTML(task);
      card.addEventListener("click", () => openItem(task.id));
      if (task.type === "task" && state.scope && state.scope.type === "project") card.appendChild(makeCardActions(state.scope.slug, task, canEdit));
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

export async function moveTaskToStatus(taskId, newStatus) {
  // itemsCache already carries the full frontmatter (see _list_items server
  // side), so the header endpoint's full-replace contract just needs that
  // plus the one field being dragged-and-dropped into a new value
  const item = state.itemsCache.find((i) => i.id === taskId);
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
