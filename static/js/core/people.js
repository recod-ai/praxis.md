// core/people.js — the people directory (GET /api/people), cached

import { addMemberInput } from "../views/members.js";

export let peopleCache = null; // GET /api/people — accounts here plus everyone metroon allows, merged by email
let peopleLoading = null;

// Who can be added as a member (see main.py's _people). Refetched each time
// Settings opens (forced) so someone who just signed in or was just allowed
// through metroon shows up without reloading the page; otherwise reused.
export function loadPeople(force = false) {
  if (peopleLoading) return peopleLoading;
  if (peopleCache && !force) return Promise.resolve(peopleCache);
  peopleLoading = fetch("/api/people")
    .then((res) => (res.ok ? res.json() : peopleCache || []))
    .catch(() => peopleCache || [])
    .then((people) => {
      peopleCache = people;
      peopleLoading = null;
      // an open picker re-filters with the fresh list
      if (document.activeElement === addMemberInput) addMemberInput.dispatchEvent(new Event("input"));
      return people;
    });
  return peopleLoading;
}
