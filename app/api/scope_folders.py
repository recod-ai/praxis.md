"""Note folders of a scope: list, create, delete, settings, rename, and moving a note into a folder.

Written once for both kinds of scope: `router("project")` is mounted under
/api/projects/{slug} and `router("kb")` under /api/knowledge-bases/{slug}.
"""

from fastapi import APIRouter, Depends

from .. import scopes
from ..domain.folders import _create_folder, _list_folders, _move_item, _rename_folder, _update_folder_settings
from ..domain.submodule_folders import _delete_folder_or_unlink
from ..models import FolderRenameRequest, FolderRequest, FolderSettingsRequest, MoveRequest
from .deps import ScopeCtx, scope_ctx


def router(kind: scopes.ScopeKind) -> APIRouter:
    r = APIRouter()

    @r.get("/folders")
    def folders(ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        return _list_folders(ctx.dir)


    @r.post("/folders")
    def create_folder(req: FolderRequest, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _create_folder(ctx.dir, req, acting_user=ctx.user)
        ctx.mirror(f"Create folder {req.path}")
        return result


    @r.delete("/folders/{folder_path:path}")
    def delete_folder(folder_path: str, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _delete_folder_or_unlink(ctx.dir, folder_path, acting_user=ctx.user)
        ctx.mirror(f"Delete folder {folder_path}")
        return result


    @r.put("/folders/{folder_path:path}/settings")
    def folder_settings(
        folder_path: str, req: FolderSettingsRequest, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))
    ):
        result = _update_folder_settings(ctx.dir, folder_path, req, acting_user=ctx.user)
        ctx.mirror(f"Update settings for folder {folder_path}")
        return result


    @r.put("/folders/{folder_path:path}/name")
    def rename_folder(folder_path: str, req: FolderRenameRequest, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _rename_folder(ctx.dir, folder_path, req, acting_user=ctx.user)
        ctx.mirror(f"Rename folder {folder_path}")
        return result


    @r.put("/items/{item_id}/folder")
    def move_item(item_id: str, req: MoveRequest, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _move_item(ctx.dir, item_id, req, acting_user=ctx.user)
        ctx.mirror(f"Move {item_id}")
        return result

    return r
