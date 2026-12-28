"""The public surface of the API: every (method, path) pair the app serves.

Refactors (docs/design/restructure.md) must not add, drop or rename a route by
accident. When a change is intended, regenerate the snapshot and commit it with
the change:
    PRAXIS_UPDATE_ROUTES=1 uv run pytest tests/test_routes_snapshot.py
"""

import os
from pathlib import Path

from starlette.routing import Mount

from app import main

SNAPSHOT = Path(__file__).with_name("routes.snapshot")


def _routes() -> list[str]:
    # The OpenAPI schema lists every API route, including those of included
    # routers, through a public interface; mounts (the static site) are added.
    lines = {
        f"{method.upper()} {path}" for path, ops in main.app.openapi()["paths"].items() for method in ops
    }
    lines.update(f"MOUNT {r.path}" for r in main.app.routes if isinstance(r, Mount))
    return sorted(lines)


def test_routes_match_the_snapshot():
    current = _routes()
    if os.environ.get("PRAXIS_UPDATE_ROUTES"):
        SNAPSHOT.write_text("\n".join(current) + "\n", encoding="utf-8")
    expected = SNAPSHOT.read_text(encoding="utf-8").splitlines()
    added = sorted(set(current) - set(expected))
    removed = sorted(set(expected) - set(current))
    assert not added and not removed, f"added: {added}\nremoved: {removed}"
