// reader/state.js — state shared by the PDF reader's modules

// Shared mutable state: a module cannot assign to a binding it imports, so the
// values several modules write live on this object (read and written as readerState.name).
export const readerState = {
  readerData: null, // GET .../attachments/{file}/reading
  readerNote: null, // { id, version } of the reading note, once loaded
  readerSaveTimer: null,
  readerSaving: null, // the in-flight save, so closing can wait for it
  readerLoading: false, // setValue while loading isn't an edit
  readerTab: "live", // "live" (rendered, edited block by block) or "source"
  readerBlock: null, // { index, start, end } — the block whose markdown is open, as offsets into the note
  refMode: "fields", // how the reference form edits: "fields" or "bibtex"
  refSaveTimer: null,
  refSaving: null,
  refDirty: false, // edited since the last save
  refBefore: null, // the BibTeX when editing began, for "Undo my changes"
  readerMarks: [], // the open PDF's highlights
  markEditing: null, // the popover's subject: { mark } for a highlight, { parts } for a selection
  markColor: "yellow", // the last color picked
  markPending: null, // { att, mark, comment } — typed but not saved yet
  markSaveTimer: null,
};
