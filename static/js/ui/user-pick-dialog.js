// ui/user-pick-dialog.js — a dialog around the person picker

import { attachUserPicker } from "./user-picker.js";

// --- a small reusable dialog wrapper around attachUserPicker, for the
// cases (transfer ownership) that need an explicit confirm step rather
// than picking straight into an inline field ---
const userPickDialog = document.getElementById("user-pick-dialog");
const userPickForm = document.getElementById("user-pick-form");
const userPickInput = document.getElementById("user-pick-input");
const userPickTitle = document.getElementById("user-pick-title");
const userPickConfirm = document.getElementById("user-pick-confirm");
const userPickStatus = document.getElementById("user-pick-status");

export function pickUser({ title, getCandidates }) {
  return new Promise((resolve) => {
    userPickTitle.textContent = title;
    userPickInput.value = "";
    userPickStatus.textContent = "";
    userPickConfirm.disabled = true;
    let picked = null;

    attachUserPicker(userPickInput, {
      getCandidates,
      onSelect: (candidate) => {
        picked = candidate;
        userPickInput.value = candidate.primary;
        userPickConfirm.disabled = false;
      },
    });
    // typing again after picking someone invalidates that pick — they have
    // to choose again (from the list) before Confirm re-enables
    function onInput() {
      picked = null;
      userPickConfirm.disabled = true;
    }

    function onSubmit(e) {
      e.preventDefault();
      if (!picked) return;
      cleanup();
      userPickDialog.close();
      resolve(picked);
    }
    function onClose() {
      cleanup();
      resolve(null);
    }
    function cleanup() {
      userPickInput.removeEventListener("input", onInput);
      userPickForm.removeEventListener("submit", onSubmit);
      userPickDialog.removeEventListener("close", onClose);
    }
    userPickInput.addEventListener("input", onInput);
    userPickForm.addEventListener("submit", onSubmit);
    userPickDialog.addEventListener("close", onClose);
    userPickDialog.showModal();
    userPickInput.focus();
  });
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  document.getElementById("user-pick-cancel").addEventListener("click", () => userPickDialog.close());
}
