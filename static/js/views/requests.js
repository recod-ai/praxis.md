// views/requests.js — status-change requests

import { closeOnBackdropClick, escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { currentUser, displayNameFor, sessionUser } from "../core/session.js";
import { effectiveKind, statusesFor } from "../core/items.js";
import { showToast } from "../ui/toast.js";
import { currentItemMeta } from "../editor/header-panel.js";
import { homeView, openTaskInProject, renderHome } from "./home.js";
import { nowKey, nowKeys, refreshRequests, statusChipHTML, toggleNow, updateHomeBadges } from "./now.js";

// --- status-change requests: only the owner ever writes a task's header, so
// an assigned person asks and the owner accepts or rejects (state_db.py) ---

async function requestAction(url, options, doneMessage) {
  const res = await fetch(url, options);
  if (!res.ok) {
    showToast((await res.json()).detail || "That didn't work.", "error");
    await refreshRequests();
  } else {
    state.requestsData = await res.json();
    if (doneMessage) showToast(doneMessage);
  }
  updateHomeBadges();
  renderHome();
}

function requestCard(r, kind) {
  const card = document.createElement("div");
  card.className = "request-card" + (r.state === "rejected" ? " rejected" : "");
  const who = kind === "received" ? `${escapeAttr(displayNameFor(r.requester))} asks` : `You asked ${escapeAttr(displayNameFor(r.owner || ""))}`;
  card.innerHTML =
    `<span class="request-title">${escapeAttr(r.task.title || r.task.id)} <span class="now-card-project">· ${escapeAttr(r.project_name)}</span></span>` +
    `<div class="request-line">${who}: ${statusChipHTML(r.from_status, null)} <span class="material-symbols-outlined" aria-hidden="true">arrow_forward</span> ${statusChipHTML(r.to_status, r.to_status_color)}` +
    (r.task.status !== r.from_status ? ` <span>(now ${statusChipHTML(r.task.status, r.status_color)})</span>` : "") + `</div>` +
    (r.note ? `<div class="request-note">“${escapeAttr(r.note)}”</div>` : "") +
    (r.state === "rejected" ? `<div class="request-note">Rejected${r.decision_note ? `: ${escapeAttr(r.decision_note)}` : "."}</div>` : "");
  card.querySelector(".request-title").addEventListener("click", () => openTaskInProject(r.project, r.task.id));
  const actions = document.createElement("div");
  actions.className = "request-actions";
  const btn = (label, cls, handler) => {
    const b = document.createElement("button");
    b.type = "button";
    if (cls) b.className = cls;
    b.textContent = label;
    b.addEventListener("click", handler);
    actions.appendChild(b);
  };
  const base = `/api/me/requests/${r.id}`;
  if (kind === "received") {
    btn("Reject", "", () => {
      const reason = prompt("Reason (optional):", "");
      if (reason === null) return;
      requestAction(`${base}/reject`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ note: reason }) }, "Request rejected.");
    });
    btn("Accept", "btn-primary", () => requestAction(`${base}/accept`, { method: "POST" }, `Moved to ${r.to_status}.`));
  } else if (r.state === "rejected") {
    btn("Dismiss", "", () => requestAction(base, { method: "DELETE" }, ""));
  } else {
    btn("Cancel request", "", () => requestAction(base, { method: "DELETE" }, "Request cancelled."));
  }
  card.appendChild(actions);
  return card;
}

export function renderRequestsTab() {
  const section = (title, list, kind, empty) => {
    const wrap = document.createElement("div");
    wrap.className = "request-section";
    wrap.innerHTML = `<h2>${title} (${list.length})</h2>`;
    if (!list.length) {
      const p = document.createElement("p");
      p.className = "now-empty";
      p.textContent = empty;
      wrap.appendChild(p);
    }
    for (const r of list) wrap.appendChild(requestCard(r, kind));
    homeView.appendChild(wrap);
  };
  section("Received", state.requestsData.received, "received", "Nobody is asking you to change a status.");
  section("Sent", state.requestsData.sent, "sent", "You haven't asked anyone to change a status.");
}

// the editor's own controls for both features
export const nowBtn = document.getElementById("now-btn");
const statusRequestRow = document.getElementById("status-request-row");
const statusRequestBtn = document.getElementById("status-request-btn");
const statusRequestNote = document.getElementById("status-request-note");
const statusRequestDialog = document.getElementById("status-request-dialog");
const statusRequestSelect = document.getElementById("status-request-select");
const statusRequestText = document.getElementById("status-request-text");

export function updateEditorNowButton() {
  const isTask = !!(currentItemMeta && currentItemMeta.type === "task" && state.scope && state.scope.type === "project" && state.currentId);
  nowBtn.hidden = !isTask;
  if (!isTask) return;
  const active = nowKeys().has(nowKey(state.scope.slug, state.currentId));
  nowBtn.classList.toggle("active", active);
  const label = active ? "Take out of Now" : "Do this now";
  nowBtn.title = label;
  nowBtn.setAttribute("aria-label", label);
}

export async function updateStatusRequestControls(meta, canEditHeader) {
  const canAsk = meta.type === "task" && !canEditHeader && state.scope && state.scope.type === "project" && (meta.assigned_to || []).includes(currentUser());
  statusRequestRow.hidden = !canAsk;
  statusRequestNote.hidden = true;
  if (!canAsk) return;
  await refreshRequests();
  const pending = state.requestsData.sent.find((r) => r.project === state.scope.slug && r.task.id === meta.id);
  statusRequestNote.hidden = !pending;
  if (pending) {
    statusRequestNote.textContent = pending.state === "rejected" ? `Rejected: → ${pending.to_status}` : `Requested: → ${pending.to_status}`;
  }
  statusRequestBtn.lastChild.textContent = pending && pending.state === "pending" ? " Change request…" : " Ask owner to change…";
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  nowBtn.addEventListener("click", () => {
    if (state.currentId && state.scope && state.scope.type === "project") toggleNow(state.scope.slug, state.currentId);
  });

  statusRequestBtn.addEventListener("click", () => {
    const current = currentItemMeta.status;
    statusRequestSelect.innerHTML = statusesFor(effectiveKind(currentItemMeta))
      .filter((st) => st !== current)
      .map((st) => `<option value="${st}">${st}</option>`)
      .join("");
    document.getElementById("status-request-intro").textContent = `${displayNameFor(currentItemMeta.owner)} owns this task and decides its status. Now: ${current}.`;
    statusRequestText.value = "";
    statusRequestDialog.showModal();
  });
  document.getElementById("status-request-cancel").addEventListener("click", () => statusRequestDialog.close());
  closeOnBackdropClick(statusRequestDialog);
  document.getElementById("status-request-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const res = await fetch(`/api/projects/${state.scope.slug}/items/${state.currentId}/status-requests`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ to_status: statusRequestSelect.value, note: statusRequestText.value }),
    });
    if (res.ok) {
      state.requestsData = await res.json();
      statusRequestDialog.close();
      showToast(`Request sent to ${displayNameFor(currentItemMeta.owner)}.`);
      updateStatusRequestControls(currentItemMeta, false);
    } else {
      showToast((await res.json()).detail || "Could not send the request.", "error");
    }
  });

  // counters stay fresh without a live channel: refetch when the tab regains focus
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && state.currentView === "home" && sessionUser) renderHome();
  });
}
