// ui/toast.js — toasts for errors raised outside a dialog

// --- toast (for errors raised outside any modal dialog, e.g. drag-and-drop
// in the list/kanban views — a plain alert() there is jarring and blocks
// the tab; a dialog's own errors still use their inline status text) ---

const toastEl = document.getElementById("toast");
let toastTimer = null;

export function showToast(message, type) {
  toastEl.textContent = message;
  toastEl.className = type === "error" ? "toast-error" : "";
  toastEl.hidden = false;
  if (toastTimer) clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastEl.hidden = true; }, 4000);
}
