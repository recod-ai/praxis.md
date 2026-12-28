// core/sanitize.js — allow-list HTML sanitizer for repository files

import { submoduleFileUrl } from "../folders/submodule.js";

// Allowlist cleaner for rendered Markdown: only ordinary document tags survive,
// with only the attributes a document needs, and links and images only to
// http(s)/relative/mailto (images also to inline pictures) — no script, no
// event handlers, no javascript: URLs, no iframes or forms. Every Markdown
// surface goes through it (S8): notes, tasks, reading notes, repository files.
const SAFE_TAGS = new Set(["A", "P", "BR", "HR", "H1", "H2", "H3", "H4", "H5", "H6", "UL", "OL", "LI", "BLOCKQUOTE", "PRE", "CODE", "EM", "STRONG", "DEL", "S", "B", "I", "U", "SUP", "SUB", "TABLE", "THEAD", "TBODY", "TR", "TH", "TD", "IMG", "SPAN", "DIV", "INPUT", "DETAILS", "SUMMARY", "KBD", "MARK"]);
const SAFE_ATTRS = new Set(["href", "src", "alt", "title", "colspan", "rowspan", "align", "start", "type", "checked", "disabled", "width"]);
const DROPPED_WITH_CONTENT = ["SCRIPT", "STYLE", "IFRAME", "OBJECT", "EMBED", "FORM", "LINK", "META", "SVG", "MATH", "TEMPLATE", "NOSCRIPT"];
const HAS_SCHEME = /^[a-z][a-z0-9+.-]*:/i;

// relative(ref, el): what to do with a link or image that has no scheme —
// return the URL to keep (possibly rewritten), or null to drop it.
// externalInNewTab: open http(s)/mailto links in a new tab.
export function sanitizeHtml(html, { relative = (ref) => ref, externalInNewTab = false } = {}) {
  const tpl = document.createElement("template");
  tpl.innerHTML = html;
  const walk = (node) => {
    for (const el of [...node.children]) {
      if (!SAFE_TAGS.has(el.tagName)) {
        if (DROPPED_WITH_CONTENT.includes(el.tagName)) el.remove();
        else { walk(el); el.replaceWith(...el.childNodes); }
        continue;
      }
      for (const attr of [...el.attributes]) {
        if (!SAFE_ATTRS.has(attr.name)) el.removeAttribute(attr.name);
      }
      if (el.tagName === "INPUT" && el.getAttribute("type") !== "checkbox") { el.remove(); continue; }
      if (el.hasAttribute("width") && !/^\d{1,4}%?$/.test(el.getAttribute("width"))) el.removeAttribute("width");
      if (el.tagName === "IMG") {
        const src = (el.getAttribute("src") || "").trim();
        const kept = /^https?:\/\//i.test(src) || /^data:image\/(png|jpeg|gif|webp);/i.test(src) ? src
          : src && !HAS_SCHEME.test(src) && !src.startsWith("//") ? relative(src, el) : null;
        if (kept === null) el.removeAttribute("src");
        else el.setAttribute("src", kept);
      }
      if (el.tagName === "A" && el.hasAttribute("href")) {
        const href = el.getAttribute("href").trim();
        if (/^https?:\/\//i.test(href) || /^mailto:/i.test(href)) {
          if (externalInNewTab) {
            el.setAttribute("target", "_blank");
            el.setAttribute("rel", "noopener noreferrer");
          }
        } else {
          const kept = !HAS_SCHEME.test(href) && !href.startsWith("//") ? relative(href, el) : null;
          if (kept === null) el.removeAttribute("href");
          else el.setAttribute("href", kept);
        }
      }
      walk(el);
    }
  };
  walk(tpl.content);
  const box = document.createElement("div");
  box.appendChild(tpl.content);
  return box.innerHTML;
}

// A note's own Markdown: relative links and images (attachments, other
// pages of the app) stay as they are.
export function sanitizeNoteHtml(html) {
  return sanitizeHtml(html);
}

// Markdown from a submodule's git repo (anyone with push access wrote it):
// relative images resolve to files of the repo, relative links open them in
// the app, external links open in a new tab.
export function sanitizeRepoHtml(html, fileDir) {
  const resolveRepoPath = (ref) => {
    // a reference relative to the file's own directory → a path inside the repo
    try {
      const u = new URL(ref, `http://x/${fileDir ? fileDir + "/" : ""}`);
      if (u.origin !== "http://x") return null;
      return decodeURIComponent(u.pathname.replace(/^\//, ""));
    } catch {
      return null;
    }
  };
  return sanitizeHtml(html, {
    externalInNewTab: true,
    relative(ref, el) {
      if (el.tagName === "IMG") {
        const path = resolveRepoPath(ref);
        return path === null ? null : submoduleFileUrl(path);
      }
      if (ref.startsWith("#")) return null;
      const path = resolveRepoPath(ref.split("#")[0]);
      if (path === null) return null;
      el.dataset.repoPath = path;
      return "#";
    },
  });
}
