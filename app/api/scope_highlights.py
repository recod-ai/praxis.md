"""Highlights on a PDF attachment, and the PDF with them drawn in.

Written once for both kinds of scope: `router("project")` is mounted under
/api/projects/{slug} and `router("kb")` under /api/knowledge-bases/{slug}.
"""

from fastapi import APIRouter, Depends

from .. import scopes
from ..domain.pdf_highlights import _add_highlight, _annotated_pdf, _delete_highlight, _highlights_view, _update_highlight
from ..models import HighlightRequest, HighlightUpdate
from .deps import ScopeCtx, scope_ctx


def router(kind: scopes.ScopeKind) -> APIRouter:
    r = APIRouter()

    @r.get("/attachments/{filename}/highlights")
    def highlights(filename: str, folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        return _highlights_view(ctx.dir, folder, filename, ctx.user)


    @r.post("/attachments/{filename}/highlights")
    def add_highlight(filename: str, req: HighlightRequest, folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _add_highlight(ctx.dir, folder, filename, req, ctx.user)
        ctx.mirror(f"Highlight {filename}")
        return result


    @r.put("/attachments/{filename}/highlights/{highlight_id}")
    def update_highlight(filename: str, highlight_id: str, req: HighlightUpdate, folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _update_highlight(ctx.dir, folder, filename, highlight_id, req, ctx.user)
        ctx.mirror(f"Comment on a highlight in {filename}")
        return result


    @r.delete("/attachments/{filename}/highlights/{highlight_id}")
    def delete_highlight(filename: str, highlight_id: str, folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _delete_highlight(ctx.dir, folder, filename, highlight_id, ctx.user)
        ctx.mirror(f"Remove a highlight from {filename}")
        return result


    @r.get("/attachments/{filename}/annotated")
    def annotated_pdf(filename: str, folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        return _annotated_pdf(ctx.dir, folder, filename)

    return r
