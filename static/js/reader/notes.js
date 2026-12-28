// reader/notes.js — reading notes, edited live block by block

import { itemsBaseUrl } from "../core/scope.js";
import { linkifyReferences, renderMarkdownWithMath } from "../core/render.js";
import { AUTOSAVE_DELAY } from "../editor/autosave.js";
import { openItem } from "../editor/open-item.js";
import { loadItems } from "../views/current.js";
import { readerState } from "./state.js";
import {
  pdfNotesEditor, pdfNotesEditorWrap, pdfNotesHint, pdfNotesLive, pdfNotesOpen, pdfNotesStatus, pdfNotesTabs,
  pdfReaderDialog, setReaderStatus,
} from "./reader.js";

// --- reading notes, live: the note rendered block by block (marked's
// top-level tokens); a click opens just that block's markdown. The note's
// text stays in the CodeMirror editor that Source shows, so both modes, the
// autosave and the merge work on the same text. ---

const LIVE_HINT = "Click a part to edit its markdown; <kbd>Esc</kbd> renders it, <kbd>↑</kbd> <kbd>↓</kbd> move between parts.";

// the blocks with their offsets in the note; null when the lexer's raw text
// doesn't add back up to the note (it normalized something), so offsets
// can't be trusted — Source is the way to edit that note
function noteBlocks(md) {
  const blocks = [];
  let pos = 0;
  for (const token of marked.lexer(md)) {
    const raw = token.raw.replace(/\n+$/, "");
    if (token.type !== "space" && raw.trim()) blocks.push({ start: pos, end: pos + raw.length, raw, token });
    pos += token.raw.length;
  }
  return pos === md.length ? blocks : null;
}

function blockKind(token) {
  if (token.type === "heading") return `Heading ${token.depth}`;
  if (token.type === "paragraph" && /^\$\$[\s\S]*\$\$$/.test(token.raw.trim())) return "Math";
  return { list: "List", table: "Table", blockquote: "Quote", code: "Code", hr: "Divider", html: "HTML" }[token.type] || "Paragraph";
}

function autosizeTextarea(ta) {
  ta.style.height = "auto";
  ta.style.height = `${ta.scrollHeight}px`;
}

function renderReaderLive(focus = null) {
  const md = pdfNotesEditor.getValue();
  const blocks = noteBlocks(md);
  if (!blocks) {
    showReaderTab("source");
    setReaderStatus(pdfNotesStatus, "This note can only be edited as source.");
    return;
  }
  const canEdit = !pdfNotesEditor.getOption("readOnly");
  readerState.readerBlock = null;
  pdfNotesLive.innerHTML = "";
  if (focus && focus.index >= blocks.length) {
    blocks.push({ start: md.length, end: md.length, raw: "", token: { type: "paragraph", raw: "" } });
    focus = { ...focus, index: blocks.length - 1 };
  }
  // the note's # title repeats the reference's title just above it — Source still shows it
  const first = readerState.readerData?.record && blocks[0]?.token.type === "heading" && blocks[0].token.depth === 1 ? 1 : 0;
  blocks.forEach((block, i) => {
    if (i < first) return;
    const el = document.createElement("div");
    el.className = "live-block";
    el.dataset.index = i;
    if (canEdit && focus && focus.index === i) {
      el.classList.add("editing");
      const kind = blockKind(block.token);
      el.innerHTML = `<span class="live-block-kind">${kind}</span>`;
      const ta = document.createElement("textarea");
      ta.value = block.raw;
      ta.spellcheck = false;
      ta.setAttribute("aria-label", `Markdown of this ${kind.toLowerCase()}`);
      el.appendChild(ta);
      readerState.readerBlock = { index: i, start: block.start, end: block.end, count: blocks.length, first };
      wireLiveBlock(ta);
      requestAnimationFrame(() => {
        autosizeTextarea(ta);
        ta.focus();
        const pos = focus.atEnd ? ta.value.length : 0;
        ta.setSelectionRange(pos, pos);
      });
    } else {
      el.innerHTML = linkifyReferences(renderMarkdownWithMath(block.raw));
      if (canEdit) {
        el.tabIndex = 0;
        el.classList.add("editable");
        el.addEventListener("mousedown", (e) => {
          if (e.button !== 0 || e.target.closest("a")) return;
          e.preventDefault();
          editLiveBlock(i, true);
        });
        el.addEventListener("keydown", (e) => {
          if (e.key !== "Enter") return;
          e.preventDefault();
          editLiveBlock(i, true);
        });
      }
    }
    pdfNotesLive.appendChild(el);
  });
  if (canEdit) {
    const add = document.createElement("button");
    add.type = "button";
    add.className = "live-add";
    add.textContent = "+ Add a paragraph";
    add.addEventListener("mousedown", (e) => {
      e.preventDefault();
      finishLiveBlock();
      const text = pdfNotesEditor.getValue();
      const gap = !text.trim() ? "" : text.endsWith("\n\n") ? "" : text.endsWith("\n") ? "\n" : "\n\n";
      if (gap) pdfNotesEditor.replaceRange(gap, pdfNotesEditor.posFromIndex(text.length));
      renderReaderLive({ index: Infinity, atEnd: true });
    });
    pdfNotesLive.appendChild(add);
  }
}

// typing goes straight into the note (and so to the autosave); the block is
// rendered again when it's left
function wireLiveBlock(ta) {
  ta.addEventListener("input", () => {
    autosizeTextarea(ta);
    const b = readerState.readerBlock;
    if (!b) return;
    pdfNotesEditor.replaceRange(ta.value, pdfNotesEditor.posFromIndex(b.start), pdfNotesEditor.posFromIndex(b.end));
    b.end = b.start + ta.value.length;
  });
  ta.addEventListener("blur", () => {
    setTimeout(() => {
      if (readerState.readerBlock && document.activeElement !== ta && ta.isConnected) {
        finishLiveBlock();
        renderReaderLive();
      }
    }, 0);
  });
  ta.addEventListener("keydown", (e) => {
    const b = readerState.readerBlock;
    if (!b) return;
    if (e.key === "Escape") {
      e.preventDefault(); // Esc renders the block, it doesn't close the reader
      e.stopPropagation();
      const index = b.index;
      finishLiveBlock();
      renderReaderLive();
      pdfNotesLive.querySelector(`.live-block[data-index="${index}"]`)?.focus();
    } else if (e.key === "ArrowUp" && ta.selectionStart === 0 && ta.selectionEnd === 0 && b.index > b.first) {
      e.preventDefault();
      editLiveBlock(b.index - 1, true);
    } else if (e.key === "ArrowDown" && ta.selectionStart === ta.value.length && b.index < b.count - 1) {
      e.preventDefault();
      editLiveBlock(b.index + 1, false);
    }
  });
}

// an emptied block leaves no blank lines behind
function finishLiveBlock() {
  const b = readerState.readerBlock;
  readerState.readerBlock = null;
  if (!b || b.end !== b.start) return;
  const text = pdfNotesEditor.getValue();
  let end = b.end;
  while (text[end] === "\n") end++;
  if (end > b.start) pdfNotesEditor.replaceRange("", pdfNotesEditor.posFromIndex(b.start), pdfNotesEditor.posFromIndex(end));
}

function editLiveBlock(index, atEnd) {
  const removed = readerState.readerBlock && readerState.readerBlock.end === readerState.readerBlock.start && readerState.readerBlock.index < index;
  finishLiveBlock();
  renderReaderLive({ index: removed ? index - 1 : index, atEnd });
}

export function showReaderTab(tab) {
  readerState.readerTab = tab;
  finishLiveBlock();
  for (const b of pdfNotesTabs.querySelectorAll("button")) b.classList.toggle("active", b.dataset.tab === tab);
  const live = tab === "live";
  pdfNotesLive.hidden = !live || !readerState.readerNote;
  pdfNotesEditorWrap.hidden = live || !readerState.readerNote;
  const canEdit = !pdfNotesEditor.getOption("readOnly");
  pdfNotesHint.hidden = !live || !readerState.readerNote || !canEdit;
  pdfNotesHint.innerHTML = LIVE_HINT;
  if (!readerState.readerNote) return;
  if (live) renderReaderLive();
  else requestAnimationFrame(() => pdfNotesEditor.refresh());
}

// autosave like the main editor (same endpoint, same merge of concurrent
// edits), just without the conflict-resolution UI: a real conflict asks to
// reopen the notes in the full editor
async function saveReaderNote() {
  clearTimeout(readerState.readerSaveTimer);
  readerState.readerSaveTimer = null;
  if (!readerState.readerNote) return;
  const note = readerState.readerNote;
  setReaderStatus(pdfNotesStatus, "Saving…");
  readerState.readerSaving = fetch(`${itemsBaseUrl()}/${note.id}`, {
    method: "PUT",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ body: pdfNotesEditor.getValue(), base_version: note.version }),
  });
  try {
    const res = await readerState.readerSaving;
    const body = await res.json().catch(() => ({}));
    if (res.ok) {
      note.version = body.version;
      if (body.merged && readerState.readerNote === note) {
        readerState.readerLoading = true;
        pdfNotesEditor.setValue(body.body);
        readerState.readerLoading = false;
        if (readerState.readerTab === "live") renderReaderLive(); // the open block's offsets no longer hold
      }
      setReaderStatus(pdfNotesStatus, body.merged ? "Saved — merged with someone else's edit." : "Saved.");
    } else {
      const detail = body.detail;
      setReaderStatus(pdfNotesStatus, (detail && (detail.reason || detail)) || "Could not save.", true);
    }
  } finally {
    readerState.readerSaving = null;
  }
}

export async function flushReaderNote() {
  finishLiveBlock();
  if (readerState.readerSaveTimer) await saveReaderNote();
  else if (readerState.readerSaving) await readerState.readerSaving;
}

// Wires this module's listeners and first-paint work; main.js calls every init() once,
// in the order these statements had in the old single app.js.
export function init() {
  pdfNotesLive.addEventListener("click", async (e) => {
    const link = e.target.closest(".ref-link");
    if (!link) return;
    await flushReaderNote();
    pdfReaderDialog.close();
    openItem(link.dataset.refId);
  });
  for (const b of pdfNotesTabs.querySelectorAll("button")) b.addEventListener("click", () => showReaderTab(b.dataset.tab));

  pdfNotesEditor.on("change", () => {
    if (readerState.readerLoading || !readerState.readerNote) return;
    setReaderStatus(pdfNotesStatus, "Unsaved changes…");
    clearTimeout(readerState.readerSaveTimer);
    readerState.readerSaveTimer = setTimeout(saveReaderNote, AUTOSAVE_DELAY);
  });

  pdfNotesOpen.addEventListener("click", async () => {
    await flushReaderNote();
    const id = readerState.readerData.note_id;
    pdfReaderDialog.close();
    await loadItems();
    openItem(id);
  });
}
