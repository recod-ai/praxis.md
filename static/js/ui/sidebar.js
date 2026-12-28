// ui/sidebar.js — sidebar collapse

// --- sidebar collapse ---

const sidebar = document.getElementById("sidebar");

function toggleSidebar() {
  sidebar.classList.toggle("collapsed");
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  document.getElementById("hamburger").addEventListener("click", toggleSidebar);

  // M3's Compact window size class (<600dp): the sidebar becomes an overlay
  // (see the matching @media rule in style.css) rather than a permanent
  // column, so it should start out of the way instead of covering most of a
  // narrow viewport on first load
  if (window.matchMedia("(max-width: 599px)").matches) sidebar.classList.add("collapsed");
}
