"""Items (tasks and notes) of a scope: list, read, create, save, header, owner, rename, delete, history, presence, tags.

Written once for both kinds of scope: `router("project")` is mounted under
/api/projects/{slug} and `router("kb")` under /api/knowledge-bases/{slug}.
"""

from fastapi import APIRouter, Depends, HTTPException

from .. import events, scopes
from ..domain.items import _create_item, _delete_item, _get_item, _item_history, _list_items, _list_tags, _rename_item_file, _restore_item, _save_header, _save_item, _transfer_owner
from ..models import CreateRequest, HeaderUpdateRequest, RenameRequest, SaveRequest, TransferOwnerRequest
from .deps import ScopeCtx, scope_ctx


def router(kind: scopes.ScopeKind) -> APIRouter:
    r = APIRouter()

    @r.get("/tags")
    def tags(ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        return _list_tags(ctx.dir)


    @r.get("/items")
    def items(ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        return _list_items(ctx.dir)


    @r.get("/items/{item_id}")
    def get_item(item_id: str, ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        return _get_item(ctx.dir, item_id, acting_user=ctx.user, can_edit_scope=scopes.can_edit(ctx.scope, ctx.user))


    @r.post("/items")
    def create_item(req: CreateRequest, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        if not ctx.scope.is_project and req.type != "knowledge":
            raise HTTPException(400, "Standalone knowledge bases only hold knowledge items, not tasks")
        project_slug = ctx.scope.slug if ctx.scope.is_project else None
        result = _create_item(ctx.dir, req, project_slug=project_slug, owner=ctx.user)
        ctx.mirror(f"Create {result['id']}")
        return result


    @r.put("/items/{item_id}")
    def save_item(item_id: str, req: SaveRequest, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _save_item(ctx.dir, item_id, req, acting_user=ctx.user)
        ctx.mirror(f"Save {item_id}")
        return result


    @r.put("/items/{item_id}/header")
    def save_header(item_id: str, req: HeaderUpdateRequest, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _save_header(ctx.dir, item_id, req, acting_user=ctx.user)
        ctx.mirror(f"Update {item_id} header")
        return result


    @r.put("/items/{item_id}/owner")
    def transfer_owner(item_id: str, req: TransferOwnerRequest, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _transfer_owner(ctx.dir, item_id, req, acting_user=ctx.user)
        ctx.mirror(f"Transfer {item_id} to {req.new_owner}")
        return result


    @r.put("/items/{item_id}/filename")
    def rename_item(item_id: str, req: RenameRequest, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _rename_item_file(ctx.dir, item_id, req, acting_user=ctx.user)
        ctx.mirror(f"Rename {item_id} to {req.filename}")
        return result


    @r.delete("/items/{item_id}")
    def delete_item(item_id: str, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _delete_item(ctx.dir, item_id, acting_user=ctx.user)
        ctx.mirror(f"Delete {item_id}")
        return result


    @r.get("/items/{item_id}/history")
    def item_history(item_id: str, ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        return _item_history(ctx.dir, item_id)


    @r.post("/items/{item_id}/history/{sha}/restore")
    def item_restore(item_id: str, sha: str, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _restore_item(ctx.dir, item_id, sha, acting_user=ctx.user)
        ctx.mirror(f"Restore {item_id} to {sha[:8]}")
        return result


    @r.post("/items/{item_id}/presence")
    def item_presence(item_id: str, ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        return {"users": events.touch_presence(ctx.scope.channel, item_id, ctx.user)}

    return r
