// editor/autosave.js — saving the open document: autosave, conflicts, leaving

import { state } from "../core/state.js";
import { itemsBaseUrl } from "../core/scope.js";
import { hideEditorBanner, showEditorBanner, stopPresence } from "../core/events.js";
import { cm, editorDialog, saveStatus } from "./editor.js";
import { loadItems } from "../views/current.js";
import { leaveRepoFileMode, submoduleFileBase } from "../folders/repo-file.js";

// --- autosave: debounced, with a hard cap so continuous typing still
// flushes periodically, and an immediate flush when the editor closes ---

export const AUTOSAVE_DELAY = 1500; // quiet period after the last keystroke
const AUTOSAVE_MAX_WAIT = 8000; // upper bound even if typing never pauses

export let autosaveTimer = null;
let autosavePendingSince = null;

export function scheduleAutosave() {
  const now = Date.now();
  if (!autosavePendingSince) autosavePendingSince = now;
  if (autosaveTimer) clearTimeout(autosaveTimer);
  const wait = Math.min(AUTOSAVE_DELAY, Math.max(0, AUTOSAVE_MAX_WAIT - (now - autosavePendingSince)));
  autosaveTimer = setTimeout(saveCurrentDoc, wait);
}

export function cancelPendingAutosave() {
  if (autosaveTimer) clearTimeout(autosaveTimer);
  autosaveTimer = null;
  autosavePendingSince = null;
}

let saveInFlight = false;

// Where the open document is saved: a praxis.md item, or a note of a
// submodule's repo (a commit there). Both answer the same way — {version,
// merged, body} on success, 409 {conflict, version, merged_body} on
// overlapping edits — so everything after the request is shared.
function docSaveRequest(text) {
  if (state.repoFile) {
    return { url: submoduleFileBase(), body: { path: `${state.activeSubmodule}/${state.repoFile.path}`, content: text, base: state.currentVersion } };
  }
  return { url: `${itemsBaseUrl()}/${state.currentId}`, body: { body: text, base_version: state.currentVersion } };
}

export function hasConflictMarkers(text) {
  return /^<<<<<<< /m.test(text) && /^>>>>>>> /m.test(text);
}

// A merge replaces the text under the cursor — keep the cursor and scroll where they were, instead of jumping to the top.
function setEditorTextKeepingPlace(text) {
  const cursor = cm.getCursor();
  const scroll = cm.getScrollInfo();
  cm.setValue(text);
  cm.setCursor(cursor);
  cm.scrollTo(scroll.left, scroll.top);
}

export async function saveCurrentDoc() {
  cancelPendingAutosave();
  const doc = state.repoFile || state.currentId;
  if (!doc) return;
  if (saveInFlight) {
    // still typing while the previous autosave is in transit — don't fire a
    // second overlapping PUT (could apply out of order); try again shortly
    scheduleAutosave();
    return;
  }
  const sent = cm.getValue();
  // never save a half-resolved merge — saving resumes once the markers are gone
  if (hasConflictMarkers(sent)) return;
  saveInFlight = true;
  saveStatus.style.color = "var(--on-surface-variant)";
  saveStatus.textContent = "Saving…";
  const { url, body } = docSaveRequest(sent);
  try {
    const res = await fetch(url, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    });
    if ((state.repoFile || state.currentId) !== doc) return; // the dialog moved on to another document meanwhile
    if (res.ok) {
      const result = await res.json();
      state.currentVersion = result.version;
      if (result.merged) {
        // someone else saved this note while we were editing — git merged
        // the two edits automatically (no overlapping lines), so the
        // editor's content is replaced with the merged result rather than
        // silently diverging from what's now on disk
        setEditorTextKeepingPlace(result.body);
        state.docDirty = false;
        saveStatus.style.color = "var(--on-surface-variant)";
        showEditorBanner("Merged automatically with another edit made at the same time.", "info", [
          { label: "Dismiss", onClick: hideEditorBanner },
        ]);
      } else {
        state.docDirty = cm.getValue() !== sent; // typed more while it was saving → the next autosave takes it
        if (state.docDirty) scheduleAutosave();
        else hideEditorBanner();
        saveStatus.style.color = "var(--success)";
      }
      saveStatus.textContent = "Saved.";
      if (!state.repoFile) await loadItems();
    } else {
      const detail = (await res.json().catch(() => ({}))).detail;
      if (res.status === 409 && detail && detail.conflict) {
        // a real conflict: two overlapping edits — drop git's own conflict
        // markers into the editor for the user to resolve by hand, same as
        // resolving a merge conflict on the command line
        state.currentVersion = detail.version;
        setEditorTextKeepingPlace(detail.merged_body || detail.current_body || cm.getValue());
        state.docDirty = false;
        saveStatus.textContent = "";
        showEditorBanner(detail.reason || "Someone else edited this note at the same time.", "error", [
          { label: "Dismiss", onClick: hideEditorBanner },
        ]);
      } else {
        saveStatus.style.color = "var(--danger)";
        saveStatus.textContent = (detail && detail.reason) || (typeof detail === "string" && detail) || "Error while saving.";
        state.docDirty = true;
      }
    }
  } catch {
    saveStatus.style.color = "var(--danger)";
    saveStatus.textContent = "Could not reach the server — will retry.";
    scheduleAutosave();
  } finally {
    saveInFlight = false;
  }
}

// a pending autosave is flushed on close; only an edit that failed to save (or an unresolved merge) is worth asking about
export function docNeedsConfirm() {
  return state.docDirty && (!autosaveTimer || hasConflictMarkers(cm.getValue()));
}

// Before the editor drops the open document (close, or another one opens):
// flush what's pending, and ask before discarding what couldn't be saved.
export async function readyToLeaveDoc() {
  if (!editorDialog.open) return true; // already left — closing flushed it (see the "close" handler below)
  if (autosaveTimer) await saveCurrentDoc();
  return !docNeedsConfirm() || confirm("Your last changes to this note weren't saved. Discard them?");
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  // close via the × button, backdrop click, or Escape all end up here — flush
  // whatever's still pending instead of silently dropping the last few
  // keystrokes before the debounce would've fired
  editorDialog.addEventListener("close", () => {
    if (autosaveTimer) saveCurrentDoc();
    stopPresence();
    leaveRepoFileMode();
  });
  // Escape would drop unsaved edits without asking
  editorDialog.addEventListener("cancel", (e) => {
    if (docNeedsConfirm() && !confirm("Your last changes to this note weren't saved. Discard them?")) e.preventDefault();
  });
}
