// core/sanitize.js — allow-list HTML sanitizer for repository files

import { submoduleFileUrl } from "../folders/submodule.js";

// Allowlist cleaner for markdown that came out of a git repo: only ordinary
// document tags survive, with only the attributes a document needs, and links
// and images only to http(s)/relative/mailto (images also to inline pictures)
// — no script, no event handlers, no javascript: URLs, no iframes or forms.
const SAFE_TAGS = new Set(["A", "P", "BR", "HR", "H1", "H2", "H3", "H4", "H5", "H6", "UL", "OL", "LI", "BLOCKQUOTE", "PRE", "CODE", "EM", "STRONG", "DEL", "S", "B", "I", "U", "SUP", "SUB", "TABLE", "THEAD", "TBODY", "TR", "TH", "TD", "IMG", "SPAN", "DIV", "INPUT", "DETAILS", "SUMMARY", "KBD"]);
const SAFE_ATTRS = new Set(["href", "src", "alt", "title", "colspan", "rowspan", "align", "start", "type", "checked", "disabled", "width"]);

export function sanitizeRepoHtml(html, fileDir) {
  const tpl = document.createElement("template");
  tpl.innerHTML = html;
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
  const walk = (node) => {
    for (const el of [...node.children]) {
      if (!SAFE_TAGS.has(el.tagName)) {
        if (["SCRIPT", "STYLE", "IFRAME", "OBJECT", "EMBED", "FORM", "LINK", "META", "SVG", "MATH"].includes(el.tagName)) el.remove();
        else { walk(el); el.replaceWith(...el.childNodes); }
        continue;
      }
      for (const attr of [...el.attributes]) {
        if (!SAFE_ATTRS.has(attr.name)) el.removeAttribute(attr.name);
      }
      if (el.tagName === "INPUT" && el.getAttribute("type") !== "checkbox") { el.remove(); continue; }
      if (el.hasAttribute("width") && !/^\d{1,4}%?$/.test(el.getAttribute("width"))) el.removeAttribute("width");
      if (el.tagName === "IMG") {
        const src = el.getAttribute("src") || "";
        if (/^https?:\/\//i.test(src)) { /* remote picture, as in any note */ }
        else if (/^data:image\/(png|jpeg|gif|webp);/i.test(src)) { /* inline picture */ }
        else if (!/^[a-z][a-z0-9+.-]*:/i.test(src) && resolveRepoPath(src) !== null) el.setAttribute("src", submoduleFileUrl(resolveRepoPath(src)));
        else el.removeAttribute("src");
      }
      if (el.tagName === "A") {
        const href = el.getAttribute("href") || "";
        if (/^https?:\/\//i.test(href) || /^mailto:/i.test(href)) {
          el.setAttribute("target", "_blank");
          el.setAttribute("rel", "noopener noreferrer");
        } else if (href.startsWith("#")) {
          el.removeAttribute("href");
        } else if (!/^[a-z][a-z0-9+.-]*:/i.test(href) && resolveRepoPath(href.split("#")[0]) !== null) {
          el.dataset.repoPath = resolveRepoPath(href.split("#")[0]);
          el.setAttribute("href", "#");
        } else {
          el.removeAttribute("href");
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
