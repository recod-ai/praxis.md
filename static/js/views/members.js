// views/members.js — adding and listing members

import { state } from "../core/state.js";
import { authMode, displayNameFor } from "../core/session.js";
import { loadPeople, peopleCache } from "../core/people.js";
import { showToast } from "../ui/toast.js";
import { attachUserPicker } from "../ui/user-picker.js";
import { renderMembers, scopeMembersUrl } from "./scope-settings.js";

export const addMemberForm = document.getElementById("add-member-form");

// Who the "add member" field suggests: everyone in GET /api/people who
// isn't a member yet — people with an account here and people metroon
// allows who never signed in (added by email; the server makes their
// account). Named people first, then alphabetically.
function addMemberCandidates() {
  if (!peopleCache) return null;
  const members = new Set(state.scopeConfig ? Object.keys(state.scopeConfig.members) : []);
  return peopleCache
    .filter((p) => !(p.username && members.has(p.username)))
    .map((p) => ({
      id: p.username || p.email,
      primary: p.name || p.username || p.email,
      secondary: [p.name && p.username, p.email, !p.username && "hasn't used praxis yet"].filter(Boolean).join(" · "),
      avatarSeed: p.username || p.name || p.email,
      photo: p.photo || null,
      person: p,
    }))
    .sort((a, b) => (!!b.person.name - !!a.person.name) || a.primary.localeCompare(b.primary));
}

// Adding a member: pick someone from the list (the field then shows their
// name), choose a role, Add. Without a pick, the typed text still works if
// it names exactly one person, or is an email; in dev mode, any username.
let pickedMember = null;
export const addMemberInput = document.getElementById("add-member-input");
const addMemberStatus = document.getElementById("add-member-status");
const addMemberBtn = addMemberForm.querySelector('button[type="submit"]');

function typedMember(text) {
  const t = text.trim().toLowerCase();
  if (!t) return null;
  const pool = (addMemberCandidates() || []).map((c) => c.person);
  const exact = pool.filter((p) => [p.username, p.email, p.name].some((v) => (v || "").toLowerCase() === t));
  if (exact.length === 1) return exact[0];
  if (t.includes("@")) return { email: t };
  if (authMode === "dev") return { username: t };
  return null;
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  addMemberInput.addEventListener("focus", () => loadPeople());
  addMemberInput.addEventListener("input", (e) => {
    if (e.isTrusted) pickedMember = null; // typing after a pick starts over
    addMemberStatus.textContent = "";
  });
  attachUserPicker(addMemberInput, {
    getCandidates: addMemberCandidates,
    maxResults: 50, // the whole list scrolls; typing narrows it
    onSelect: (candidate) => {
      pickedMember = candidate.person;
      addMemberInput.value = candidate.primary;
      addMemberStatus.textContent = "";
    },
  });

  addMemberForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!state.scope) return;
    const person = pickedMember || typedMember(addMemberInput.value);
    if (!person) {
      addMemberStatus.textContent = "Pick someone from the list.";
      addMemberInput.focus();
      return;
    }
    const role = document.getElementById("add-member-role").value;
    addMemberBtn.disabled = true;
    addMemberStatus.textContent = "Adding…";
    const res = await fetch(scopeMembersUrl(), {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(person.username ? { username: person.username, role } : { email: person.email, role }),
    });
    addMemberBtn.disabled = false;
    if (res.ok) {
      const { username } = await res.json();
      addMemberInput.value = "";
      addMemberStatus.textContent = "";
      pickedMember = null;
      await renderMembers();
      showToast(`Added ${displayNameFor(username)} as ${role}.`);
    } else {
      addMemberStatus.textContent = (await res.json().catch(() => ({}))).detail || "Could not add member.";
    }
  });
}
