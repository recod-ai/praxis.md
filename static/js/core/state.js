// core/state.js — app-wide state: the current scope, view, open item and caches

// Shared mutable state: a module cannot assign to a binding it imports, so the
// values several modules write live on this object (read and written as state.name).
export const state = {
  scope: null, // { type: "project" | "kb", slug: string } — null while on Home
  contentFilter: null, // "investigations" | "tasks" | "artifacts" | "knowledge" — which sub-section of the scope we're viewing
  activeNav: "home", // "home" | "project-tasks:<slug>" | "project-knowledge:<slug>" | "kb-knowledge:<slug>" | "kb-settings:<slug>"
  itemsCache: [],
  currentId: null,
  // While the editor dialog holds a note of a submodule's git repo instead of a
  // praxis.md item: {path (inside the repo), hidden (controls to restore)}. See openRepoFile.
  // Either way the editing itself (autosave, merge, conflicts) is the same — see saveCurrentDoc.
  repoFile: null,
  currentVersion: null, // the open document's blob version last seen from the server — sent back on save so a concurrent edit can be merged instead of overwritten, see saveCurrentDoc
  docDirty: false, // the editor holds edits the server hasn't accepted yet
  currentPermissions: null, // the open item's server-computed permissions (see _get_item) — used by the history panel's Restore button
  currentView: "home", // "home" | "list" | "kanban" | "notes-list" | "notes-grid" | "members"
  homeBucket: null, // "now" | "today" | "this_week" | "others" | "requests" | "to_close" — Home tab; null until the first Home render picks a default (Now if it has anything, else Today)
  nowData: { items: [], soft_limit: 3, hard_limit: 20 }, // private focus list, see app/state_db.py
  requestsData: { received: [], sent: [], attention: 0 }, // status-change requests, visible only to owner and requester
  toCloseData: [], // investigations whose tasks are all done — see /api/me/to-close
  scopeConfig: null, // { statuses, members, role } for the current project scope — null for kb/home
  currentNoteFolder: "", // relative path under notes root; "" = root — see selectScope/selectHome
  notesFoldersCache: [], // every folder in the current scope, flat — {path, owner, type, users, remote} (see loadNoteFolders)
  notesAttachmentsCache: [], // attachments in currentNoteFolder only, not recursive (see loadNoteAttachments)
  activeSubmodule: "", // path of the submodule folder being browsed (see renderSubmoduleBrowser)
};
