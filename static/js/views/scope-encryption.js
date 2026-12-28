// views/scope-encryption.js — whole-project encryption at rest: encrypt, lock, the secret

import { closeOnBackdropClick } from "../core/dom.js";
import { state } from "../core/state.js";
import { showToast } from "../ui/toast.js";
import { scopeEncryptionFields } from "./scope-settings.js";

const encryptionStatusText = document.getElementById("encryption-status-text");
const encryptProjectBtn = document.getElementById("encrypt-project-btn");
const lockProjectBtn = document.getElementById("lock-project-btn");
const vaultSecretDialog = document.getElementById("vault-secret-dialog");
const vaultSecretProjectName = document.getElementById("vault-secret-project-name");
const vaultSecretValue = document.getElementById("vault-secret-value");

// Whole-project encryption at rest (see vault.py's module docstring for the
// design this implements) — admin-only, shown inside the same panel as
// members/name/icon. None of lock-status/encrypt/lock ever touch a
// project's actual content (only project.yml and the vault registry), so
// none of them can come back 423 — but they go through the same wrapped
// fetch as everything else in the app for consistency.
export async function renderEncryptionSection(isAdmin) {
  scopeEncryptionFields.hidden = !isAdmin;
  if (!isAdmin) return;
  const res = await fetch(`/api/projects/${state.scope.slug}/lock-status`);
  if (!res.ok) {
    encryptionStatusText.textContent = "Could not check encryption status.";
    encryptProjectBtn.hidden = true;
    lockProjectBtn.hidden = true;
    return;
  }
  const { encrypted, open } = await res.json();
  if (!encrypted) {
    // S7: say plainly what encrypting does not undo
    encryptionStatusText.textContent = "This project's content isn't encrypted yet — anyone with server/disk access can read it directly. " +
      "Encrypting protects what is written from then on: earlier versions stay readable in the server's history and in the archeion mirror.";
    encryptProjectBtn.hidden = false;
    lockProjectBtn.hidden = true;
  } else {
    encryptionStatusText.textContent = open
      ? "Encrypted — currently unlocked (it reseals itself after a period of inactivity, or you can lock it now)."
      : "Encrypted — currently locked. Opening its tasks/notes will ask for its password.";
    encryptProjectBtn.hidden = true;
    lockProjectBtn.hidden = !open;
  }
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  encryptProjectBtn.addEventListener("click", async () => {
    if (!confirm(`Encrypt "${state.scopeConfig.name || state.scope.slug}"? A password will be generated and shown once — save it, because there's no way to recover the content without it.\n\nEarlier versions are not erased: they stay in the server's history and in the archeion mirror.`)) return;
    encryptProjectBtn.disabled = true;
    const res = await fetch(`/api/projects/${state.scope.slug}/encrypt`, { method: "POST" });
    encryptProjectBtn.disabled = false;
    if (!res.ok) {
      alert((await res.json()).detail || "Could not encrypt this project.");
      return;
    }
    const { secret } = await res.json();
    vaultSecretProjectName.textContent = state.scopeConfig.name || state.scope.slug;
    vaultSecretValue.textContent = secret;
    vaultSecretDialog.showModal();
    await renderEncryptionSection(true);
  });

  lockProjectBtn.addEventListener("click", async () => {
    lockProjectBtn.disabled = true;
    const res = await fetch(`/api/projects/${state.scope.slug}/lock`, { method: "POST" });
    lockProjectBtn.disabled = false;
    if (res.ok) {
      await renderEncryptionSection(true);
      showToast(`"${state.scopeConfig.name || state.scope.slug}" is locked.`);
    } else {
      alert((await res.json()).detail || "Could not lock this project.");
    }
  });

  document.getElementById("vault-secret-copy").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(vaultSecretValue.textContent);
      showToast("Copied.");
    } catch {
      // clipboard API can be unavailable (e.g. non-HTTPS) — the value is
      // select-all styled (see #vault-secret-value in style.css) for a
      // manual copy either way
    }
  });

  document.getElementById("vault-secret-done").addEventListener("click", () => vaultSecretDialog.close());
  closeOnBackdropClick(vaultSecretDialog);
}
