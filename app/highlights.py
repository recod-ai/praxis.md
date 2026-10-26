"""A PDF's highlights — passages marked while reading, each with an
optional comment. They're kept beside the PDF, never written into it: one
`.highlights.yml` per folder (next to `.attachments.yml`), keyed by the
PDF's file name, so the PDF stays the file that was uploaded and every
highlight is a readable line in the git history. annotated_pdf() writes
them into a copy, as standard PDF highlight annotations, only when someone
exports it to send.

Positions are in the PDF's own coordinate space (points, origin at the
bottom left of the page), as pdf.js's convertToPdfPoint gives them — the
same space a /Highlight annotation's /Rect and /QuadPoints use, so the
export needs no conversion."""

import io
from pathlib import Path

import yaml
from pypdf import PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    TextStringObject,
)

FILENAME = ".highlights.yml"

# the reader's marker colors, as PDF RGB (0–1)
COLORS = {
    "yellow": (1.0, 0.86, 0.25),
    "green": (0.55, 0.88, 0.45),
    "blue": (0.5, 0.78, 1.0),
    "pink": (1.0, 0.6, 0.75),
}


def read(folder_dir: Path) -> dict:
    """PDF file name -> its highlights, in the order they were made."""
    path = folder_dir / FILENAME
    if path.exists():
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return {}


def write(folder_dir: Path, entries: dict) -> None:
    path = folder_dir / FILENAME
    entries = {name: marks for name, marks in entries.items() if marks}
    if not entries:
        path.unlink(missing_ok=True)
        return
    # flow style for the innermost lists keeps each rectangle on one line
    path.write_text(yaml.safe_dump(entries, sort_keys=False, allow_unicode=True, default_flow_style=None), encoding="utf-8")


def _num(x: float) -> FloatObject:
    return FloatObject(round(x, 2))


def annotated_pdf(pdf_path: Path, marks: list[dict]) -> bytes:
    """A copy of the PDF with each highlight as a /Highlight annotation,
    its comment as the annotation's text and its author as the annotation's
    author — what Acrobat, Preview, Chrome or Zotero show and let the
    reader reply to. Each one carries its own appearance, so it looks the
    same in a viewer that wouldn't draw one itself."""
    writer = PdfWriter(clone_from=str(pdf_path))
    for mark in marks:
        page_index = int(mark["page"]) - 1
        rects = mark.get("rects") or []
        if not 0 <= page_index < len(writer.pages) or not rects:
            continue
        x1 = min(r[0] for r in rects)
        y1 = min(r[1] for r in rects)
        x2 = max(r[2] for r in rects)
        y2 = max(r[3] for r in rects)
        r, g, b = COLORS.get(mark.get("color"), COLORS["yellow"])

        # the appearance: the rectangles filled in the marker color,
        # multiplied over the page so the text under them stays dark
        fills = " ".join(f"{a[0]:.2f} {a[1]:.2f} {a[2] - a[0]:.2f} {a[3] - a[1]:.2f} re" for a in rects)
        appearance = DecodedStreamObject()
        appearance.set_data(f"/GS0 gs {r:.3f} {g:.3f} {b:.3f} rg {fills} f".encode())
        appearance.update({
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Form"),
            NameObject("/BBox"): ArrayObject([_num(x1), _num(y1), _num(x2), _num(y2)]),
            NameObject("/Resources"): DictionaryObject({
                NameObject("/ExtGState"): DictionaryObject({
                    NameObject("/GS0"): DictionaryObject({
                        NameObject("/Type"): NameObject("/ExtGState"),
                        NameObject("/BM"): NameObject("/Multiply"),
                    }),
                }),
            }),
        })

        # QuadPoints: per rectangle, top left, top right, bottom left, bottom right
        quads = [_num(v) for a in rects for v in (a[0], a[3], a[2], a[3], a[0], a[1], a[2], a[1])]
        annotation = DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"),
            NameObject("/Subtype"): NameObject("/Highlight"),
            NameObject("/Rect"): ArrayObject([_num(x1), _num(y1), _num(x2), _num(y2)]),
            NameObject("/QuadPoints"): ArrayObject(quads),
            NameObject("/C"): ArrayObject([FloatObject(r), FloatObject(g), FloatObject(b)]),
            NameObject("/F"): NumberObject(4),  # print it too
            NameObject("/NM"): TextStringObject(str(mark.get("id", ""))),
            NameObject("/AP"): DictionaryObject({NameObject("/N"): writer._add_object(appearance)}),
        })
        if mark.get("comment"):
            annotation[NameObject("/Contents")] = TextStringObject(mark["comment"])
        if mark.get("author"):
            annotation[NameObject("/T")] = TextStringObject(mark["author"])
        writer.add_annotation(page_index, annotation)

    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
