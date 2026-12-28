"""Reading a PDF attachment: its reference and its reading note.

Written once for both kinds of scope: `router("project")` is mounted under
/api/projects/{slug} and `router("kb")` under /api/knowledge-bases/{slug}.
"""

from fastapi import APIRouter, Depends

from .. import scopes
from ..domain.reading import _lookup_reference, _reading_view, _set_reference, _set_reference_fields, _start_reading
from ..models import BibLookupRequest, BibtexRequest, ReferenceRequest
from .deps import ScopeCtx, scope_ctx


def router(kind: scopes.ScopeKind) -> APIRouter:
    r = APIRouter()

    @r.get("/attachments/{filename}/reading")
    def reading(filename: str, folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        return _reading_view(ctx.dir, folder, filename)


    @r.post("/attachments/{filename}/reading")
    def start_reading(filename: str, folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _start_reading(ctx.dir, folder, filename, ctx.user)
        ctx.mirror(f"Start reading notes for {filename}")
        return result


    @r.post("/attachments/{filename}/reading/lookup")
    def lookup_reference(filename: str, req: BibLookupRequest, folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _lookup_reference(ctx.dir, folder, filename, req, ctx.user)
        ctx.mirror(f"Update the reference of {filename}")
        return result


    @r.put("/attachments/{filename}/reading/bibtex")
    def set_reference(filename: str, req: BibtexRequest, folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _set_reference(ctx.dir, folder, filename, req, ctx.user)
        ctx.mirror(f"Update the reference of {filename}")
        return result


    @r.put("/attachments/{filename}/reading/reference")
    def set_reference_fields(filename: str, req: ReferenceRequest, folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _set_reference_fields(ctx.dir, folder, filename, req, ctx.user)
        ctx.mirror(f"Update the reference of {filename}")
        return result

    return r
