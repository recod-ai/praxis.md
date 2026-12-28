// editor/split.js — the draggable split between header panel and content

import { cm, headerPanel } from "./editor.js";

// --- header panel / content split: draggable, remembered per browser ---
// Same #editor-body layout for both tasks and notes, so one resizer covers
// both — there's nothing type-specific to wire up separately.
const editorBody = document.getElementById("editor-body");
const editorResizer = document.getElementById("editor-resizer");
const HEADER_PANEL_WIDTH_KEY = "praxis-header-panel-pct";
const DEFAULT_HEADER_PANEL_PCT = 25;

function applyHeaderPanelWidth(pct) {
  headerPanel.style.flexBasis = `${pct}%`;
}

function loadHeaderPanelWidth() {
  const stored = Number(localStorage.getItem(HEADER_PANEL_WIDTH_KEY));
  applyHeaderPanelWidth(stored > 0 && stored < 100 ? stored : DEFAULT_HEADER_PANEL_PCT);
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  loadHeaderPanelWidth();

  editorResizer.addEventListener("mousedown", (e) => {
    e.preventDefault();
    editorResizer.classList.add("dragging");
    const bodyRect = editorBody.getBoundingClientRect();

    function onMove(moveEvent) {
      const pct = ((moveEvent.clientX - bodyRect.left) / bodyRect.width) * 100;
      applyHeaderPanelWidth(Math.min(60, Math.max(15, pct)));
      // dragging the split resizes #panes underneath CodeMirror's feet, same
      // as a fullscreen toggle — it needs telling to remeasure or it goes
      // blank/misaligned until something else forces a refresh
      cm.refresh();
    }
    function onUp() {
      document.removeEventListener("mousemove", onMove);
      document.removeEventListener("mouseup", onUp);
      editorResizer.classList.remove("dragging");
      const finalPct = parseFloat(headerPanel.style.flexBasis) || DEFAULT_HEADER_PANEL_PCT;
      localStorage.setItem(HEADER_PANEL_WIDTH_KEY, String(finalPct));
    }
    document.addEventListener("mousemove", onMove);
    document.addEventListener("mouseup", onUp);
  });
}
