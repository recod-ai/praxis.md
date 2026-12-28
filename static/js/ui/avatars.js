// ui/avatars.js — avatars and people chips

import { escapeAttr } from "../core/dom.js";
import { displayNameFor, userProfiles } from "../core/session.js";

// --- avatars: a real photo when the user has set one (see the profile
// dialog); otherwise the initials-in-a-circle placeholder ---

function avatarColor(name) {
  let hash = 0;
  for (let i = 0; i < name.length; i++) hash = name.charCodeAt(i) + ((hash << 5) - hash);
  return `hsl(${Math.abs(hash) % 360}, 55%, 42%)`;
}

function initialsFor(username) {
  const displayName = displayNameFor(username);
  const parts = displayName.trim().split(/\s+/);
  return parts.length > 1
    ? (parts[0][0] + parts[parts.length - 1][0]).toUpperCase()
    : displayName.slice(0, 2).toUpperCase();
}

export function avatarHTML(name, extraClass) {
  const profile = userProfiles[name];
  const title = profile && profile.full_name ? `${profile.full_name} (${name})` : name;
  if (profile && profile.photo) {
    return `<span class="avatar avatar-photo ${extraClass || ""}" title="${escapeAttr(title)}"><img src="${escapeAttr(profile.photo)}" alt="${escapeAttr(name)}" /></span>`;
  }
  return `<span class="avatar ${extraClass || ""}" style="background:${avatarColor(name)}" title="${escapeAttr(title)}">${escapeAttr(initialsFor(name))}</span>`;
}

function peopleHTML(item) {
  let html = "";
  if (item.owner) html += avatarHTML(item.owner, "avatar-owner");
  if (item.assigned_to && item.assigned_to.length) {
    html += `<span class="avatar-stack">${item.assigned_to.map((n) => avatarHTML(n)).join("")}</span>`;
  }
  return html;
}

export function peopleRowHTML(item) {
  const html = peopleHTML(item);
  return html ? `<div class="card-people-row">${html}</div>` : "";
}
