// core/session.js — login, the signed-in user and user profiles

import { escapeAttr } from "./dom.js";
import { avatarHTML } from "../ui/avatars.js";
import { loadNav } from "../views/nav.js";
import { refreshHomeState } from "../views/now.js";

// --- session / login (dropdown of known users, no password — see
// docs/design/schema.md#permissions for what this does and doesn't guarantee) ---

const loginDialog = document.getElementById("login-dialog");
const loginSelect = document.getElementById("login-select");
const loginKnownUsers = document.getElementById("login-known-users");
const loginSelectLabel = document.getElementById("login-select-label");
const loginSubmitBtn = document.getElementById("login-submit");
const loginOidcBtn = document.getElementById("login-oidc-btn");
const loginError = document.getElementById("login-error");
export const currentUserLabel = document.getElementById("current-user-label");
export const currentUserAvatar = document.getElementById("current-user-avatar");

export let sessionUser = null;
export let userProfiles = {}; // username -> {username, full_name, photo} — see loadUserProfiles
export let authMode = "dev"; // "dev" (dropdown, no password) or "oidc" (real OAuth2/OIDC) — see /api/auth/config
export let metroonProfileUrl = null; // set alongside authMode — see loadAuthConfig

// Fetched once up front (checkSession, below) rather than only inside
// showLoginScreen — a resumed session skips that path entirely, but the
// profile dialog still needs to know authMode/metroonProfileUrl even then.
async function loadAuthConfig() {
  const res = await fetch("/api/auth/config");
  if (!res.ok) return;
  const data = await res.json();
  authMode = data.mode;
  metroonProfileUrl = data.metroon_profile_url || null;
}

export function currentUser() {
  return sessionUser || "";
}

// full_name if the user has set one (see the profile dialog below), else
// just the bare username — used anywhere a person's name is displayed
export function displayNameFor(username) {
  const profile = userProfiles[username];
  return (profile && profile.full_name) || username;
}

export async function loadUserProfiles() {
  const res = await fetch("/api/users");
  const users = res.ok ? await res.json() : [];
  userProfiles = {};
  for (const u of users) userProfiles[u.username] = u;
  return users;
}

// A failed /auth/oidc/callback redirects here with ?auth_error=... (see
// main.py) rather than rendering its own error page, so the message shows
// up in the same login dialog the user was already looking at.
const authErrorFromUrl = new URLSearchParams(location.search).get("auth_error");

async function showLoginScreen() {
  if (authMode === "oidc") {
    loginSelectLabel.hidden = true;
    loginSubmitBtn.hidden = true;
    loginOidcBtn.hidden = false;
  } else {
    loginSelectLabel.hidden = false;
    loginSubmitBtn.hidden = false;
    loginOidcBtn.hidden = true;
    const users = await loadUserProfiles();
    loginSelect.value = "";
    // a free-typed username, not a strict picklist — with no members
    // configured anywhere yet (the shipped workspace's starting state,
    // see docs/design/schema.md#permissions), list_known_users() is empty
    // and a <select> would have nothing to offer at all; known usernames
    // still show up as autocomplete suggestions via this <datalist>
    loginKnownUsers.innerHTML = users
      .map((u) => `<option value="${escapeAttr(u.username)}">${u.full_name ? escapeAttr(`${u.full_name} (${u.username})`) : ""}</option>`)
      .join("");
  }

  if (authErrorFromUrl) {
    loginError.textContent = authErrorFromUrl;
    loginError.hidden = false;
  }
  loginDialog.showModal();
}

async function onLoggedIn() {
  await loadUserProfiles(); // showLoginScreen already loaded these once, but a resumed session (checkSession) skips that path
  currentUserLabel.textContent = displayNameFor(sessionUser);
  currentUserAvatar.innerHTML = avatarHTML(sessionUser);
  loadNav();
  refreshHomeState();
}

export async function checkSession() {
  await loadAuthConfig();
  const res = await fetch("/api/session");
  const data = await res.json();
  if (data.user) {
    sessionUser = data.user;
    onLoggedIn();
  } else {
    await showLoginScreen();
  }
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  loginDialog.addEventListener("cancel", (e) => e.preventDefault()); // mandatory gate, no Escape-to-dismiss
  if (authErrorFromUrl) {
    history.replaceState(null, "", location.pathname); // don't keep re-showing it on refresh
  }

  document.getElementById("login-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const username = loginSelect.value;
    if (!username) return;
    const res = await fetch("/api/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username }),
    });
    if (res.ok) {
      sessionUser = username;
      loginDialog.close();
      onLoggedIn();
    }
  });

  document.getElementById("logout-btn").addEventListener("click", async () => {
    await fetch("/api/logout", { method: "POST" });
    location.reload();
  });
}
