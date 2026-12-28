// core/scope.js — URLs and roles for the scope (project or note base) being viewed

import { state } from "./state.js";

export function itemsBaseUrl() {
  if (!state.scope) return null;
  return state.scope.type === "project"
    ? `/api/projects/${state.scope.slug}/items`
    : `/api/knowledge-bases/${state.scope.slug}/items`;
}

export function foldersUrl() {
  if (!state.scope) return null;
  return state.scope.type === "project" ? `/api/projects/${state.scope.slug}/folders` : `/api/knowledge-bases/${state.scope.slug}/folders`;
}

// standalone note bases hold nothing but notes; a project's own "Notes" tab
// is contentFilter === "knowledge" — either way, folders/list-grid apply
export function isNotesContext() {
  return !!state.scope && (state.scope.type === "kb" || state.contentFilter === "knowledge");
}

export async function loadNoteFolders() {
  const res = await fetch(foldersUrl());
  state.notesFoldersCache = res.ok ? await res.json() : [];
}

// note bases now have real members/roles too (see kb_config in main.py),
// fetched into scopeConfig the same way a project's are — the "editor"
// fallback only covers the brief window before that fetch resolves, not a
// standing policy anymore
export function currentRoleForScope() {
  if (!state.scope) return "guest";
  if (state.scopeConfig) return state.scopeConfig.role;
  return state.scope.type === "kb" ? "editor" : "guest";
}

// Pinned scopes first, then each group (alphabetical), then the ungrouped
// ones. With no pins and no groups this is the plain list it always was.
export function sectionScopes(entries) {
  const byName = (a, b) => (a.name || a.slug).localeCompare(b.name || b.slug);
  const sections = [];
  const pinned = entries.filter((e) => e.pinned).sort(byName);
  if (pinned.length) sections.push({ id: "pinned", title: "Pinned", items: pinned });
  const rest = entries.filter((e) => !e.pinned);
  const groups = [...new Set(rest.map((e) => e.group).filter(Boolean))].sort((a, b) => a.localeCompare(b));
  for (const g of groups) sections.push({ id: `group:${g}`, title: g, items: rest.filter((e) => e.group === g).sort(byName) });
  const ungrouped = rest.filter((e) => !e.group).sort(byName);
  if (ungrouped.length) sections.push({ id: "other", title: sections.length ? "Other" : null, items: ungrouped });
  return sections;
}
