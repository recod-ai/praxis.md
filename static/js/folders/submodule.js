// folders/submodule.js — submodule folders: reading files from the checkout

import { copyText, escapeAttr } from "../core/dom.js";
import { state } from "../core/state.js";
import { attachmentViewerBody, attachmentViewerDialog } from "../ui/attachment-viewer.js";
import { openRepoFile } from "./repo-file.js";

// --- submodule folders: the repo's files, read straight from its checkout
// (kept in sync with Forgejo by the server) — read-only, a file opens on
// archeion itself. Clone URLs (https and ssh) sit above the listing. ---

export function submoduleFolderFor(path) {
  return state.notesFoldersCache.find((f) => f.type === "submodule" && (path === f.path || path.startsWith(`${f.path}/`))) || null;
}

export function submoduleFilesUrl() {
  return state.scope.type === "project" ? `/api/projects/${state.scope.slug}/submodule-files` : `/api/knowledge-bases/${state.scope.slug}/submodule-files`;
}

function formatBytes(n) {
  if (n == null) return "";
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function submoduleFileUrl(repoPath) {
  const base = state.scope.type === "project" ? `/api/projects/${state.scope.slug}/submodule-file` : `/api/knowledge-bases/${state.scope.slug}/submodule-file`;
  return `${base}?path=${encodeURIComponent(`${state.activeSubmodule}/${repoPath}`)}`;
}

export function submoduleKindFor(name) {
  const ext = (name.split(".").pop() || "").toLowerCase();
  if (ext === "md" || ext === "markdown") return "md";
  if (ext === "pdf") return "pdf";
  if (["png", "jpg", "jpeg", "gif", "webp", "svg"].includes(ext)) return "image";
  return null;
}

// Opens one file of the submodule in the same viewer dialog attachments use.
export async function openSubmoduleFile(repoPath) {
  const kind = submoduleKindFor(repoPath);
  const url = submoduleFileUrl(repoPath);
  const name = repoPath.split("/").pop();
  if (kind === "pdf") {
    attachmentViewerBody.innerHTML = `<iframe src="${url}" title="${escapeAttr(name)}" allowfullscreen></iframe>`;
  } else if (kind === "image") {
    attachmentViewerBody.innerHTML = `<img src="${url}" alt="${escapeAttr(name)}" />`;
  } else if (kind === "md") {
    return openRepoFile(repoPath);
  } else {
    return;
  }
  attachmentViewerBody.classList.remove("is-document");
  if (!attachmentViewerDialog.open) attachmentViewerDialog.showModal();
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  for (const btn of document.querySelectorAll(".copy-btn[data-copy-from]")) {
    btn.addEventListener("click", () => {
      const value = document.getElementById(btn.dataset.copyFrom).value;
      if (value) copyText(value, "Clone URL");
    });
  }
}
