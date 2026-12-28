// core/api.js — the fetch wrapper (vault unlock on 423) every request goes through

// --- project vault (encryption at rest, see vault.py) ---
//
// A locked project answers every request about its content with 423
// (see main.py's ProjectLocked handler), body {locked, slug, detail}. This
// wraps window.fetch itself, once, so no other call site in this file
// needs to know encryption exists: any fetch that comes back 423 prompts
// for that project's password inline (with a spinner while it unlocks),
// then transparently retries the exact same request. Concurrent 423s for
// the same project (e.g. tasks/notes/tags all loading at once when you
// open it) share one prompt instead of stacking dialogs.

const rawFetch = window.fetch.bind(window);

const unlockDialog = document.getElementById("unlock-dialog");
const unlockForm = document.getElementById("unlock-form");
const unlockDialogText = document.getElementById("unlock-dialog-text");
const unlockSecretInput = document.getElementById("unlock-secret-input");
const unlockStatus = document.getElementById("unlock-status");
const unlockSpinner = document.getElementById("unlock-spinner");
const unlockSubmitBtn = document.getElementById("unlock-submit");
const unlockCancelBtn = document.getElementById("unlock-cancel");

const pendingUnlocks = {}; // project slug -> in-flight Promise<boolean>

function unlockProject(slug) {
  if (!(slug in pendingUnlocks)) {
    pendingUnlocks[slug] = promptForUnlock(slug).finally(() => { delete pendingUnlocks[slug]; });
  }
  return pendingUnlocks[slug];
}

function promptForUnlock(slug) {
  return new Promise((resolve) => {
    unlockDialogText.textContent = `"${slug}" is locked — enter its password to open it.`;
    unlockSecretInput.value = "";
    unlockStatus.hidden = true;
    unlockSpinner.hidden = true;
    unlockSubmitBtn.disabled = false;
    unlockDialog.showModal();
    requestAnimationFrame(() => unlockSecretInput.focus());

    function cleanup(result) {
      unlockDialog.close();
      unlockForm.removeEventListener("submit", onSubmit);
      unlockCancelBtn.removeEventListener("click", onCancel);
      unlockDialog.removeEventListener("cancel", onCancel);
      resolve(result);
    }
    function onCancel(e) {
      if (e) e.preventDefault(); // we call .close() ourselves in cleanup, once the promise is settled
      cleanup(false);
    }
    async function onSubmit(e) {
      e.preventDefault();
      const secret = unlockSecretInput.value;
      if (!secret) return;
      unlockStatus.hidden = true;
      unlockSpinner.hidden = false;
      unlockSubmitBtn.disabled = true;
      try {
        const res = await rawFetch(`/api/projects/${encodeURIComponent(slug)}/unlock`, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ secret }),
        });
        if (res.ok) {
          cleanup(true);
          return;
        }
        const body = await res.json().catch(() => ({}));
        unlockStatus.textContent = body.detail || "Could not unlock.";
      } catch {
        unlockStatus.textContent = "Network error — try again.";
      }
      unlockStatus.hidden = false;
      unlockSpinner.hidden = true;
      unlockSubmitBtn.disabled = false;
    }

    unlockForm.addEventListener("submit", onSubmit);
    unlockCancelBtn.addEventListener("click", onCancel);
    unlockDialog.addEventListener("cancel", onCancel);
  });
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  window.fetch = async function (input, init) {
    const res = await rawFetch(input, init);
    if (res.status !== 423) return res;
    let body;
    try {
      body = await res.clone().json();
    } catch {
      return res;
    }
    if (!body || !body.locked || !body.slug) return res;
    const unlocked = await unlockProject(body.slug);
    if (!unlocked) return res; // user cancelled — caller still sees the original 423
    return rawFetch(input, init); // retry once, now that it's open
  };
}
