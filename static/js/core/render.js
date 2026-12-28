// core/render.js — Markdown + math rendering and [[ref]] links

import { state } from "./state.js";
import { escapeAttr } from "./dom.js";
import { sanitizeNoteHtml } from "./sanitize.js";

// An image's width, Obsidian-style, at the end of its alt text: ![plot|400](…)
// is 400px wide, ![plot|50%](…) half the column. Without it an image is as
// wide as it is, never wider than the column (see #preview img in style.css).
const IMAGE_WIDTH_RE = /^(.*?)\s*\|\s*(\d{1,4}%?)\s*$/;

// Every result is sanitized (S8): a note's own Markdown by default, a repository
// file's with the sanitizer its caller passes.
export function renderMarkdownWithMath(source, sanitize = sanitizeNoteHtml) {
  const mathBlocks = [];
  const stash = (expr, displayMode) => {
    mathBlocks.push({ expr, displayMode });
    return `@@MATH${mathBlocks.length - 1}@@`;
  };
  let text = source.replace(/\$\$([\s\S]+?)\$\$/g, (_, expr) => stash(expr, true));
  text = text.replace(/\$([^$\n]+?)\$/g, (_, expr) => stash(expr, false));

  let html = marked.parse(text);
  // cleaned before the math goes in: KaTeX's output is ours, and a sanitizer
  // that knows nothing of MathML would strip it
  html = sanitize(html);

  html = html.replace(/@@MATH(\d+)@@/g, (_, idx) => {
    const { expr, displayMode } = mathBlocks[Number(idx)];
    try {
      return katex.renderToString(expr, { displayMode, throwOnError: false });
    } catch (e) {
      return `<code>${escapeAttr(expr)}</code>`;
    }
  });
  return html;
}

// [[item-id]] in the body renders as a clickable link to that item — a
// citation you can navigate, not just a plain-text id (see the "insert
// reference" picker below for adding one without typing/remembering the id)
export function linkifyReferences(html) {
  return html.replace(/\[\[([\w-]+)\]\]/g, (whole, id) => {
    const item = state.itemsCache.find((i) => i.id === id);
    if (!item) return `<span class="ref-broken" title="No item with this id in the current view">${whole}</span>`;
    return `<a href="javascript:void(0)" class="ref-link" data-ref-id="${id}">${escapeAttr(item.title || id)}</a>`;
  });
}

// An attachment's serving URL embedded/linked in a note's body (see the
// insert-attachment picker below, which is what actually writes these) —
// pulled back out of the URL so a click can open the same in-app viewer
// the folder browser uses, instead of navigating/downloading.
export function parseAttachmentUrl(url) {
  try {
    const u = new URL(url, window.location.origin);
    const m = u.pathname.match(/\/attachments\/([^/]+)$/);
    if (!m) return null;
    return { filename: decodeURIComponent(m[1]), folder: u.searchParams.get("folder") || "" };
  } catch {
    return null;
  }
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  marked.use({
    renderer: {
      image(href, title, text) {
        const m = IMAGE_WIDTH_RE.exec(text || "");
        if (!m || href == null) return false; // marked's own <img>
        const titleAttr = title ? ` title="${title}"` : "";
        return `<img src="${href}" alt="${m[1]}" width="${m[2]}"${titleAttr}>`;
      },
    },
  });
}
