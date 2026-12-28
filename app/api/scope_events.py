"""Live updates of a scope (server-sent events).

Written once for both kinds of scope: `router("project")` is mounted under
/api/projects/{slug} and `router("kb")` under /api/knowledge-bases/{slug}.
"""

import asyncio
import json

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from .. import events, scopes
from .deps import ScopeCtx, scope_ctx


async def _sse_stream(request: Request, channel: str):
    q = events.bus.subscribe(channel)
    try:
        while True:
            if await request.is_disconnected():
                break
            try:
                event = await asyncio.wait_for(q.get(), timeout=15)
                yield f"data: {json.dumps(event)}\n\n"
            except asyncio.TimeoutError:
                yield ": keep-alive\n\n"  # SSE comment line — keeps proxies/browsers from timing out the connection
    finally:
        events.bus.unsubscribe(channel, q)


def router(kind: scopes.ScopeKind) -> APIRouter:
    r = APIRouter()

    @r.get("/events")
    async def events(request: Request, ctx: ScopeCtx = Depends(scope_ctx(kind, "access"))):
        return StreamingResponse(_sse_stream(request, ctx.scope.channel), media_type="text/event-stream")

    return r
