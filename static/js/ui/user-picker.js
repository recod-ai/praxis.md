// ui/user-picker.js — the reusable type-to-find-a-person combobox

import { escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { displayNameFor } from "../core/session.js";
import { avatarHTML } from "./avatars.js";
import {
  currentItemMeta, headerAssignedAdd, renderAssignedChips, saveHeader,
} from "../editor/header-panel.js";

// --- reusable "type to find a person" combobox ---------------------------
// One artifact behind every person-picker in the app: add-member,
// assigned-to, and transfer-ownership. It only ever renders/filters
// whatever candidate pool it's handed — project/kb membership
// (scopeConfig.members) and the metroon directory (GET /api/directory) are
// both already fetched from the server elsewhere, this doesn't re-fetch
// anything itself. A candidate is {id, primary, secondary?, avatarSeed, photo?}:
// `id` is what's handed to onSelect, `primary`/`secondary` are what's
// shown, `avatarSeed` is what avatarHTML() keys its photo/initials off of
// (or `photo`, for someone with no account here yet). getCandidates may
// return null while its list is still loading.
const userPickerRegistry = new WeakMap();

export function attachUserPicker(input, { getCandidates, onSelect, maxResults = 8 }) {
  // pickUser() (see below) reattaches on the same <input> every time its
  // dialog opens — swap the live config instead of piling up a fresh menu
  // element and duplicate document-level listeners each time.
  const existing = userPickerRegistry.get(input);
  if (existing) {
    existing.getCandidates = getCandidates;
    existing.onSelect = onSelect;
    existing.maxResults = maxResults;
    return;
  }
  const config = { getCandidates, onSelect, maxResults };
  userPickerRegistry.set(input, config);

  const menu = document.createElement("div");
  menu.className = "user-picker-menu";
  menu.hidden = true;
  // A modal <dialog> lives in the browser's top layer, above everything else on
  // the page whatever its z-index — a menu appended to <body> would open behind
  // the editor/transfer dialogs and never be seen. Inside one, the menu has to
  // be a child of that dialog to be drawn over it (still position:fixed).
  (input.closest("dialog") || document.body).appendChild(menu);

  let activeIndex = -1;
  let currentMatches = [];

  function positionMenu() {
    const rect = input.getBoundingClientRect();
    menu.style.left = `${rect.left}px`;
    menu.style.width = `${Math.max(rect.width, 220)}px`;
    // the menu is position:fixed, so an input near the bottom of the
    // viewport (e.g. add-member, far down a long Settings page) would push
    // the list off-screen where it can't be scrolled to — open upward
    // instead when there's more room above, and cap the height either way
    const below = window.innerHeight - rect.bottom - 12;
    const above = rect.top - 12;
    const openUp = below < 160 && above > below;
    const room = Math.max(96, Math.min(240, openUp ? above : below));
    menu.style.maxHeight = `${room}px`;
    if (openUp) {
      menu.style.top = "auto";
      menu.style.bottom = `${window.innerHeight - rect.top + 4}px`;
    } else {
      menu.style.bottom = "auto";
      menu.style.top = `${rect.bottom + 4}px`;
    }
  }

  function closeMenu() {
    menu.hidden = true;
    activeIndex = -1;
  }

  function renderMenu() {
    const query = input.value.trim().toLowerCase();
    const pool = config.getCandidates();
    if (pool === null) {
      currentMatches = [];
      menu.innerHTML = '<div class="user-picker-empty">Loading people…</div>';
      positionMenu();
      menu.hidden = false;
      return;
    }
    currentMatches = (query
      ? pool.filter(
          (c) =>
            c.primary.toLowerCase().includes(query) ||
            (c.secondary || "").toLowerCase().includes(query) ||
            c.id.toLowerCase().includes(query)
        )
      : pool
    ).slice(0, config.maxResults);

    menu.innerHTML = currentMatches.length
      ? currentMatches
          .map(
            (c, i) =>
              `<div class="user-picker-option${i === activeIndex ? " active" : ""}" data-index="${i}">${c.photo ? `<span class="avatar avatar-photo"><img src="${escapeAttr(c.photo)}" alt="" /></span>` : avatarHTML(c.avatarSeed)}<span class="user-picker-text"><span>${escapeAttr(c.primary)}</span>${c.secondary ? `<span class="muted">${escapeAttr(c.secondary)}</span>` : ""}</span></div>`
          )
          .join("")
      : '<div class="user-picker-empty">No matches</div>';
    for (const el of menu.querySelectorAll(".user-picker-option")) {
      el.addEventListener("mousedown", (e) => {
        e.preventDefault(); // keep the input from blurring (and the menu closing) before the click registers
        selectMatch(Number(el.dataset.index));
      });
    }
    positionMenu();
    menu.hidden = false;
  }

  function selectMatch(i) {
    const candidate = currentMatches[i];
    if (!candidate) return;
    closeMenu();
    config.onSelect(candidate);
  }

  input.addEventListener("input", () => {
    activeIndex = -1;
    renderMenu();
  });
  input.addEventListener("focus", renderMenu);
  input.addEventListener("keydown", (e) => {
    if (menu.hidden) return;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      activeIndex = Math.min(activeIndex + 1, currentMatches.length - 1);
      renderMenu();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      activeIndex = Math.max(activeIndex - 1, 0);
      renderMenu();
    } else if (e.key === "Enter") {
      if (activeIndex >= 0) {
        e.preventDefault();
        selectMatch(activeIndex);
      }
    } else if (e.key === "Escape") {
      closeMenu();
    }
  });
  document.addEventListener("click", (e) => {
    if (e.target !== input && !menu.contains(e.target)) closeMenu();
  });
  window.addEventListener("resize", () => {
    if (!menu.hidden) positionMenu();
  });
  // #main (not the window) is what scrolls; capture catches any scroller.
  // Scrolling the menu's own list must not reposition or close it.
  window.addEventListener("scroll", (e) => {
    if (menu.hidden || menu.contains(e.target)) return;
    positionMenu();
  }, true);
}

// Current project/kb's members as picker candidates — the "is this person
// actually in that project" backend check the picker relies on is just
// scopeConfig itself, already fetched from GET .../config server-side.
export function memberCandidates(excludeIds = []) {
  const members = state.scopeConfig ? Object.keys(state.scopeConfig.members) : [];
  return members
    .filter((u) => !excludeIds.includes(u))
    .map((u) => {
      const name = displayNameFor(u);
      return { id: u, primary: name, secondary: name !== u ? u : "", avatarSeed: u };
    });
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  attachUserPicker(headerAssignedAdd, {
    getCandidates: () => memberCandidates(currentItemMeta.assigned_to || []),
    onSelect: (candidate) => {
      currentItemMeta.assigned_to = [...(currentItemMeta.assigned_to || []), candidate.id];
      renderAssignedChips();
      saveHeader();
    },
  });
}
