// views/now.js — Now: the private focus list, and Home's counters

import { escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { currentUser } from "../core/session.js";
import { priorityBadgeHTML, readableTextOn } from "../core/items.js";
import { showToast } from "../ui/toast.js";
import { homeView, openTaskInProject, renderHome } from "./home.js";
import { updateEditorNowButton } from "./requests.js";
import { loadItems, renderCurrentView } from "./current.js";

// --- Now: a private, per-person focus list (see app/state_db.py) ---

export const nowKey = (project, taskId) => `${project}/${taskId}`;
export const nowKeys = () => new Set(state.nowData.items.map((i) => nowKey(i.project, i.task.id)));

async function refreshNow() {
  const res = await fetch("/api/me/now");
  if (res.ok) state.nowData = await res.json();
}

async function refreshToClose() {
  const res = await fetch("/api/me/to-close");
  if (res.ok) state.toCloseData = await res.json();
}

export async function refreshRequests() {
  const res = await fetch("/api/me/requests");
  if (res.ok) state.requestsData = await res.json();
}

function setBadge(el, count) {
  el.hidden = !count;
  el.textContent = count || "";
}

export function updateHomeBadges() {
  setBadge(document.getElementById("badge-now"), state.nowData.items.length);
  setBadge(document.getElementById("badge-requests"), state.requestsData.attention);
  const toClose = state.toCloseData.reduce((n, g) => n + g.tasks.length, 0);
  setBadge(document.getElementById("badge-to-close"), toClose);
  // only someone with an investigation to close ever sees this tab
  document.getElementById("home-to-close-tab").hidden = !toClose && state.homeBucket !== "to_close";
}

export async function refreshHomeState() {
  await Promise.all([refreshNow(), refreshRequests(), refreshToClose()]);
  updateHomeBadges();
}

// The buttons in a task card's corner: Now, and delete for the task's owner
// (the only one the server lets delete it). `canEdit` is false for a guest
// of the current project; on Home it isn't known, and the server decides.
export function makeCardActions(project, task, canEdit = true) {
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
  if (state.scope && state.scope.type === "project" && state.scope.slug === project) await loadItems();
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

export async function toggleNow(project, taskId) {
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
  state.nowData = await res.json();
  updateHomeBadges();
  if (inNow) showToast("Taken out of Now.");
  else if (state.nowData.items.length > state.nowData.soft_limit) showToast(`Added to Now — that's ${state.nowData.items.length} things in focus.`);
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

export function statusChipHTML(status, color) {
  const style = color ? ` style="background:${color};color:${readableTextOn(color)}"` : "";
  return `<span class="badge badge-status"${style}>${escapeAttr(status || "")}</span>`;
}

async function moveNowItem(index, delta) {
  const items = state.nowData.items.slice();
  const target = index + delta;
  if (target < 0 || target >= items.length) return;
  [items[index], items[target]] = [items[target], items[index]];
  const res = await fetch("/api/me/now/order", {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ items: items.map((i) => ({ project: i.project, task_id: i.task.id })) }),
  });
  if (res.ok) {
    state.nowData = await res.json();
    renderHome();
  }
}

export function renderNowTab() {
  const { items, soft_limit } = state.nowData;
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
