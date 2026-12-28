// editor/markdown-editor.js — the one CodeMirror setup every Markdown surface uses

import { root } from "../core/dom.js";

// Every Markdown editing surface in the app (notes, tasks, repo notes,
// templates) is one of these — same CodeMirror setup, same theme switching —
// instead of each dialog bringing its own kind of text box.
export const markdownEditors = [];

export function cmThemeFor(theme) {
  return theme === "dark" ? "material-darker" : "default";
}

export function createMarkdownEditor(textarea, options = {}) {
  const editor = CodeMirror.fromTextArea(textarea, {
    mode: "markdown",
    lineWrapping: true,
    theme: cmThemeFor(root.getAttribute("data-theme")),
    ...options,
  });
  markdownEditors.push(editor);
  return editor;
}
