"""Folders backed by a git repository: conversion, files, entries, history, uploads.

Written once for both kinds of scope: `router("project")` is mounted under
/api/projects/{slug} and `router("kb")` under /api/knowledge-bases/{slug}.
"""

from fastapi import APIRouter, Depends, File, Form, UploadFile

from .. import scopes
from ..domain.submodule_folders import _convert_folder_to_submodule, _create_submodule_entry, _delete_submodule_entry, _list_submodule_files, _move_submodule_entry, _restore_submodule_note, _save_submodule_file, _submodule_file_response, _submodule_note_history, _upload_submodule_file
from ..models import SubmoduleEntryRequest, SubmoduleFileSave, SubmoduleRestoreRequest
from .deps import ScopeCtx, scope_ctx


def router(kind: scopes.ScopeKind) -> APIRouter:
    r = APIRouter()

    @r.post("/folders/{folder_path:path}/submodule")
    def convert_folder_submodule(folder_path: str, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        result = _convert_folder_to_submodule(ctx.dir, folder_path, acting_user=ctx.user)
        ctx.mirror(f"Convert folder {folder_path} to submodule")
        return result


    @r.get("/submodule-files")
    def submodule_files(folder: str = "", ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        return _list_submodule_files(ctx.dir, folder)


    @r.get("/submodule-file")
    def submodule_file(path: str, ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        return _submodule_file_response(ctx.dir, path)


    @r.put("/submodule-file")
    def save_submodule_file(req: SubmoduleFileSave, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        return _save_submodule_file(ctx.dir, req, acting_user=ctx.user)


    @r.post("/submodule-entries")
    def create_submodule_entry(req: SubmoduleEntryRequest, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        return _create_submodule_entry(ctx.dir, req, acting_user=ctx.user)


    @r.delete("/submodule-entries")
    def delete_submodule_entry(path: str, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        return _delete_submodule_entry(ctx.dir, path, acting_user=ctx.user)


    @r.post("/submodule-entries/move")
    def move_submodule_entry(req: SubmoduleEntryRequest, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        return _move_submodule_entry(ctx.dir, req, acting_user=ctx.user)


    @r.get("/submodule-history")
    def submodule_history(path: str, ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        return _submodule_note_history(ctx.dir, path)


    @r.post("/submodule-history/restore")
    def submodule_restore(req: SubmoduleRestoreRequest, ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        return _restore_submodule_note(ctx.dir, req, acting_user=ctx.user)


    @r.post("/submodule-upload")
    async def upload_submodule_file(folder: str = Form(""), file: UploadFile = File(...), ctx: ScopeCtx = Depends(scope_ctx(kind, "editor"))):
        return await _upload_submodule_file(ctx.dir, folder, file, acting_user=ctx.user)

    return r
