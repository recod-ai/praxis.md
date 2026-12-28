// ui/theme.js — light/dark theme

import { root } from "../core/dom.js";
import { cmThemeFor, markdownEditors } from "../editor/markdown-editor.js";

// --- theme ---

const themeToggle = document.getElementById("theme-toggle");

function applyTheme(theme) {
  root.setAttribute("data-theme", theme);
  themeToggle.innerHTML = theme === "dark"
    ? '<span class="material-symbols-outlined" aria-hidden="true">dark_mode</span> Dark'
    : '<span class="material-symbols-outlined" aria-hidden="true">light_mode</span> Light';
  themeToggle.setAttribute("aria-label", `Switch to ${theme === "dark" ? "light" : "dark"} theme`);
  for (const editor of markdownEditors) editor.setOption("theme", cmThemeFor(theme));
}

const systemDark = window.matchMedia("(prefers-color-scheme: dark)").matches;

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  applyTheme(localStorage.getItem("praxis_theme") || (systemDark ? "dark" : "light"));

  themeToggle.addEventListener("click", () => {
    const next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
    localStorage.setItem("praxis_theme", next);
    applyTheme(next);
  });
}
