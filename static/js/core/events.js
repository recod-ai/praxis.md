// core/events.js — real-time updates (SSE), presence and the editor's banners

import { state } from "./state.js";
import { currentUser } from "./session.js";
import { itemsBaseUrl } from "./scope.js";
import { showToast } from "../ui/toast.js";
import { editorDialog } from "../editor/editor.js";
import { openItem } from "../editor/open-item.js";
import { refreshNavLists, selectHome } from "../views/nav.js";
import { loadItems } from "../views/current.js";

// --- real-time: presence + live updates (SSE) ---
// One EventSource per open scope (project or note base) — every client
// looking at that scope's items gets pushed an event on every save, so
// lists refresh and the open item (if any) can offer a reload instead of
// the old status quo of only ever finding out on the next manual refresh.

export const presenceIndicator = document.getElementById("presence-indicator");
const editorBanner = document.getElementById("editor-banner");
const editorBannerText = document.getElementById("editor-banner-text");
const editorBannerActions = document.getElementById("editor-banner-actions");

let scopeEventSource = null;
let presenceTimer = null;
let presenceItemId = null;

function scopeEventsUrl() {
  if (!state.scope) return null;
  return state.scope.type === "project" ? `/api/projects/${state.scope.slug}/events` : `/api/knowledge-bases/${state.scope.slug}/events`;
}

export function connectScopeEvents() {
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
      if (data.id && data.id === state.currentId) showRemoteUpdateBanner();
    } else if (data.type === "scope_deleted") {
      if (data.by === currentUser()) return; // our own delete — already back on Home
      const name = state.scopeConfig?.name || "This project";
      editorDialog.close();
      selectHome();
      refreshNavLists();
      showToast(`${name} was deleted by ${data.by}.`, "error");
    } else if (data.type === "presence" && data.item_id === state.currentId) {
      renderPresence(data.users.filter((u) => u !== currentUser()));
    }
  };
}

export function disconnectScopeEvents() {
  if (scopeEventSource) {
    scopeEventSource.close();
    scopeEventSource = null;
  }
}

export function startPresence(id) {
  stopPresence();
  presenceItemId = id;
  const beat = async () => {
    if (presenceItemId !== id || !state.scope) return;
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

export function stopPresence() {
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

export function showEditorBanner(message, variant, actions = []) {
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

export function hideEditorBanner() {
  editorBanner.hidden = true;
}

function showRemoteUpdateBanner() {
  showEditorBanner("Someone else just updated this item.", "info", [
    { label: "Reload", onClick: () => { hideEditorBanner(); openItem(state.currentId); } },
    { label: "Dismiss", onClick: hideEditorBanner },
  ]);
}
