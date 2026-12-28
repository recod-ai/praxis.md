"""The public surface of the API: every (method, path) pair the app serves.

Refactors (docs/design/restructure.md) must not add, drop or rename a route by
accident. When a change is intended, regenerate the snapshot and commit it with
the change:
    PRAXIS_UPDATE_ROUTES=1 uv run pytest tests/test_routes_snapshot.py
"""

import os
from pathlib import Path

from fastapi.routing import APIRoute

from app import main

SNAPSHOT = Path(__file__).with_name("routes.snapshot")


def _routes() -> list[str]:
    lines = set()
    for route in main.app.routes:
        if isinstance(route, APIRoute):
            for method in route.methods:
                lines.add(f"{method} {route.path}")
        else:
            lines.add(f"MOUNT {route.path}")
    return sorted(lines)


def test_routes_match_the_snapshot():
    current = _routes()
    if os.environ.get("PRAXIS_UPDATE_ROUTES"):
        SNAPSHOT.write_text("\n".join(current) + "\n", encoding="utf-8")
    expected = SNAPSHOT.read_text(encoding="utf-8").splitlines()
    added = sorted(set(current) - set(expected))
    removed = sorted(set(expected) - set(current))
    assert not added and not removed, f"added: {added}\nremoved: {removed}"
