"""Attachments of a scope's notes: list, upload, serve, rename, delete.

Written once for both kinds of scope: `router("project")` is mounted under
/api/projects/{slug} and `router("kb")` under /api/knowledge-bases/{slug}.
"""

import mimetypes

from fastapi import APIRouter, Depends, File, Form, UploadFile
from fastapi.responses import FileResponse

from .. import scopes
from ..domain.attachments import _attachment_disk_path, _delete_attachment, _list_attachments, _rename_attachment, _save_attachment
from ..domain.common import user_file_headers
from ..models import RenameRequest
from .deps import ScopeCtx, scope_ctx


def router(kind: scopes.ScopeKind) -> APIRouter:
    r = APIRouter()

    @r.get("/attachments")
    def list_attachments(folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        # folder is a query param, not a path segment — a {folder_path:path}
        # segment can't unambiguously address the notes root (empty path), which
        # attachments (unlike folders themselves) need to: an upload with no
        # folder selected lands directly in knowledge/, see _save_attachment.
        return _list_attachments(ctx.dir, folder)


    @r.post("/attachments")
    async def upload_attachment(
        folder: str = Form(""), file: UploadFile = File(...), ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))
    ):
        result = await _save_attachment(ctx.dir, folder, file, acting_user=ctx.user)
        ctx.mirror(f"Upload {result['filename']}")
        return result


    @r.get("/attachments/{filename}")
    def get_attachment(filename: str, folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        path = _attachment_disk_path(ctx.dir, folder, filename)
        media_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
        return FileResponse(path, media_type=media_type, content_disposition_type="inline", headers=user_file_headers(media_type))


    @r.put("/attachments/{filename}/filename")
    def rename_attachment(filename: str, req: RenameRequest, folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _rename_attachment(ctx.dir, folder, filename, req, acting_user=ctx.user)
        ctx.mirror(f"Rename {filename} to {result['filename']}")
        return result


    @r.delete("/attachments/{filename}")
    def delete_attachment(filename: str, folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _delete_attachment(ctx.dir, folder, filename, acting_user=ctx.user)
        ctx.mirror(f"Delete {filename}")
        return result

    return r
