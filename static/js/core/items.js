// core/items.js — item kinds, statuses and priorities: pure helpers and their HTML badges

import { escapeAttr } from "./dom.js";
import { state } from "./state.js";

// a project's task boards, by nav entry — only a research project has more than "tasks"
export const BOARD_KINDS = { investigations: "investigation", tasks: "task", artifacts: "artifact" };
export const BOARD_LABELS = { investigations: "Investigations", tasks: "Tasks", artifacts: "Artifacts" };
export const KIND_LABELS = { investigation: "investigation", task: "task", artifact: "artifact" };
const ARTIFACT_LABELS = { paper: "Paper", patent: "Patent / IP", release: "Software release" };

// Per-status color (config.status_color server-side) — null for a kb
// scope, which has no statuses/status_colors at all, or before scopeConfig
// has loaded; either way the caller falls back to the plain CSS class.
// "Show archived" is a per-viewer preference (this browser, this project),
// not project config — the archived flag itself is what the admin sets.
export function showArchivedKey() {
  return `praxis.showArchived.${state.scope ? state.scope.slug : ""}`;
}
export function showArchivedOn() {
  try { return localStorage.getItem(showArchivedKey()) === "1"; } catch (e) { return false; }
}
// Research workflow (see docs/design/schema.md#research-workflow): a
// project with `research` on splits its tasks into three kinds, each with
// its own board and status list. Anywhere else every task is a plain task.
export function isResearchScope() {
  return !!(state.scope && state.scope.type === "project" && state.scopeConfig && state.scopeConfig.research);
}
export function itemKind(item) {
  return ["investigation", "task", "artifact"].includes(item.kind) ? item.kind : "task";
}
export function effectiveKind(item) {
  return isResearchScope() ? itemKind(item) : "task";
}
// the kind the current board shows
export function boardKind() {
  return isResearchScope() ? BOARD_KINDS[state.contentFilter] || "task" : "task";
}
export function boardTasks() {
  return state.itemsCache.filter((i) => i.type === "task" && effectiveKind(i) === boardKind());
}
export function statusesFor(kind) {
  if (!state.scopeConfig) return [];
  if (isResearchScope() && state.scopeConfig.kinds) return state.scopeConfig.kinds[kind].statuses;
  return state.scopeConfig.statuses || [];
}
export function isArchivedStatus(status, kind = boardKind()) {
  if (!state.scopeConfig) return false;
  const archived = isResearchScope() && state.scopeConfig.kinds ? state.scopeConfig.kinds[kind].archived_statuses : state.scopeConfig.archived_statuses;
  return (archived || []).includes(status);
}
export function visibleStatuses(kind = boardKind()) {
  if (!(state.scope && state.scope.type === "project" && state.scopeConfig)) return [];
  const all = statusesFor(kind);
  return showArchivedOn() ? all : all.filter((s) => !isArchivedStatus(s, kind));
}
export const investigations = () => state.itemsCache.filter((i) => i.type === "task" && itemKind(i) === "investigation");
export const itemTitle = (id) => {
  const item = state.itemsCache.find((i) => i.id === id);
  return item ? item.title || item.id : id;
};

// One extra line on a card, for what the kind is about: an investigation's
// hypothesis and how many of its tasks are done; a task's investigation (or
// a warning when it has none); an artifact's type and evidence count.
export function researchLineHTML(item) {
  if (!isResearchScope() || item.type !== "task") return "";
  const kind = itemKind(item);
  const line = (icon, text) => `<span class="research-line"><span class="material-symbols-outlined" aria-hidden="true">${icon}</span> ${escapeAttr(text)}</span>`;
  if (kind === "investigation") {
    const tasks = state.itemsCache.filter((i) => i.type === "task" && itemKind(i) === "task" && i.parent === item.id);
    const doneStatus = statusesFor("task").slice(-1)[0];
    const done = tasks.filter((t) => t.status === doneStatus).length;
    return (item.hypothesis ? line("science", item.hypothesis) : "") +
      line("checklist", tasks.length ? `${done}/${tasks.length} tasks done` : "no tasks yet");
  }
  if (kind === "task") {
    const parent = state.itemsCache.find((i) => i.id === item.parent);
    return parent && itemKind(parent) === "investigation" ? line("subdirectory_arrow_right", parent.title || parent.id) : "";
  }
  const evidence = (item.evidence || []).length;
  return line("inventory_2", `${ARTIFACT_LABELS[item.artifact_type] || "No type"} · ${evidence} investigation${evidence === 1 ? "" : "s"}`);
}

function isOrphanTask(item) {
  if (!isResearchScope() || item.type !== "task" || itemKind(item) !== "task") return false;
  const parent = state.itemsCache.find((i) => i.id === item.parent);
  return !parent || itemKind(parent) !== "investigation";
}

export function statusColorFor(status) {
  return (state.scopeConfig && state.scopeConfig.status_colors && state.scopeConfig.status_colors[status]) || null;
}

// Picks readable text (this app's own on-surface dark, or white) for an
// arbitrary background hex — covers both the curated pastel defaults and
// whatever a project admin picks via the color input, without needing a
// paired "on-color" stored alongside every custom color.
export function readableTextOn(hexColor) {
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
export const sortByPriority = (tasks) => tasks.slice().sort((a, b) => priorityRank(a) - priorityRank(b));
export const priorityOptionsHTML = (selected) =>
  '<option value="">— none —</option>' +
  PRIORITIES.map((p) => `<option value="${p.value}"${p.value === selected ? " selected" : ""}>${p.label}</option>`).join("");

export function priorityBadgeHTML(task) {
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
    badges.push(`<span class="badge badge-status"${style}>${escapeAttr(item.status)}</span>`);
  }
  for (const tag of item.tags || []) badges.push(`<span class="badge">${escapeAttr(tag)}</span>`);
  return badges.join("");
}

export function badgesRowHTML(item) {
  const html = badgesHTML(item);
  return html ? `<div class="card-meta-row">${html}</div>` : "";
}
