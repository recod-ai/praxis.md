// views/templates.js — templates: picker and editor

import { closeOnBackdropClick, escapeAttr } from "../core/dom.js";
import { createMarkdownEditor } from "../editor/markdown-editor.js";
import { newArtifactType, newTemplate, pendingCreateKind, pendingCreateType } from "./create.js";

// where this dialog's templates live — an investigation/artifact has its own folder (config.template_dir_for)
function templateTypeKey() {
  return pendingCreateType === "task" && ["investigation", "artifact"].includes(pendingCreateKind) ? pendingCreateKind : pendingCreateType;
}

// --- template picker + its create/edit dialog (a template is global, not
// scoped to a project/kb — see docs/design/schema.md#templates) ---

// Only site admins change templates (PRAXIS_SITE_ADMINS, S12): asked once per page load.
let siteAdmin = null;

export async function refreshTemplateOptions(selectName) {
  if (siteAdmin === null) {
    const me = await fetch("/api/me");
    siteAdmin = me.ok && (await me.json()).site_admin === true;
    document.getElementById("template-new-btn").hidden = !siteAdmin;
    templateEditBtn.hidden = !siteAdmin;
  }
  const res = await fetch("/api/templates");
  const data = await res.json();
  const options = data[templateTypeKey()] || [];
  newTemplate.innerHTML = '<option value="">— none —</option>' +
    options.map((name) => `<option value="${escapeAttr(name)}">${escapeAttr(name)}</option>`).join("");
  if (selectName && options.includes(selectName)) newTemplate.value = selectName;
  templateEditBtn.disabled = !newTemplate.value;
}

const templateEditorDialog = document.getElementById("template-editor-dialog");
const templateEditorTitle = document.getElementById("template-editor-title");
const templateEditorName = document.getElementById("template-editor-name");
// same Markdown editor as notes (see createMarkdownEditor), not a bare textarea
const templateEditor = createMarkdownEditor(document.getElementById("template-editor-body"), {
  placeholder: "Markdown the new item starts with — frontmatter, headings, $math$…",
});
const templateEditorStatus = document.getElementById("template-editor-status");
const templateEditBtn = document.getElementById("template-edit-btn");

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  newTemplate.addEventListener("change", () => { templateEditBtn.disabled = !newTemplate.value; });
  // each artifact type has a template of the same name — follow the type unless one was picked by hand
  newArtifactType.addEventListener("change", () => {
    const options = [...newTemplate.options].map((o) => o.value);
    if (!newTemplate.value || ["paper.md", "patent.md", "release.md"].includes(newTemplate.value)) {
      const match = `${newArtifactType.value}.md`;
      if (options.includes(match)) newTemplate.value = match;
      templateEditBtn.disabled = !newTemplate.value;
    }
  });

  document.getElementById("template-new-btn").addEventListener("click", () => {
    templateEditorTitle.textContent = `New ${templateTypeKey()} template`;
    templateEditorName.value = "";
    templateEditorName.disabled = false;
    templateEditor.setValue("");
    templateEditorStatus.textContent = "";
    templateEditorDialog.showModal();
    templateEditor.refresh(); // laid out while the dialog was closed — remeasure now that it's visible
    templateEditorName.focus();
  });

  templateEditBtn.addEventListener("click", async () => {
    if (!newTemplate.value) return;
    const name = newTemplate.value;
    templateEditorTitle.textContent = `Edit ${name}`;
    templateEditorName.value = name;
    // renaming here would just create a second file under the new name (the
    // server has no separate rename op — see config.set_template) rather
    // than rename the existing one, so this stays disabled to avoid that
    // surprise; delete + re-create under a new name if that's really wanted.
    templateEditorName.disabled = true;
    templateEditor.setValue("");
    templateEditorStatus.textContent = "Loading…";
    templateEditorDialog.showModal();
    templateEditor.refresh();
    const res = await fetch(`/api/templates/${templateTypeKey()}/${encodeURIComponent(name)}`);
    if (res.ok) {
      templateEditor.setValue((await res.json()).body);
      templateEditorStatus.textContent = "";
    } else {
      templateEditorStatus.textContent = "Could not load this template.";
    }
  });

  document.getElementById("template-editor-cancel").addEventListener("click", () => templateEditorDialog.close());
  closeOnBackdropClick(templateEditorDialog);

  document.getElementById("template-editor-form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const name = templateEditorName.value.trim();
    if (!name) {
      templateEditorStatus.textContent = "Name can't be empty.";
      return;
    }
    const res = await fetch(`/api/templates/${templateTypeKey()}/${encodeURIComponent(name)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ body: templateEditor.getValue() }),
    });
    if (res.ok) {
      const saved = await res.json();
      templateEditorDialog.close();
      await refreshTemplateOptions(saved.name);
    } else {
      templateEditorStatus.textContent = (await res.json()).detail || "Could not save template.";
    }
  });
}
