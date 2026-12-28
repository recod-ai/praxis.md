"""Now (a person's private focus list) and status-change requests between people and task owners."""


from fastapi import HTTPException

from .. import config, scopes, index, state_db, vault


def _project_visible(slug: str, user: str) -> bool:
    """A project this person may see and that state_db is allowed to name —
    encrypted ones never are (see state_db.drop_project)."""
    if slug not in config.list_projects() or vault.has_vault(slug):
        return False
    members = scopes.members(scopes.project(slug))
    return not members or user in members


def _task_or_none(slug: str, task_id: str) -> dict | None:
    item = index.get_item(config.project_dir(slug), task_id)
    return item if item and item.get("type") == "task" else None


def _status_color_or_none(slug: str, status: str | None) -> str | None:
    return config.status_color(slug, status) if status in config.all_statuses(slug) else None


def _task_statuses(slug: str, task: dict) -> list[str]:
    return config.get_statuses(slug, config.kind_in_project(slug, task))


def _task_archived(slug: str, task: dict) -> bool:
    return task.get("status") in config.get_archived_statuses(slug, config.kind_in_project(slug, task))


def _now_view(row: dict, user: str) -> dict | None:
    slug = row["project"]
    if slug not in config.list_projects():
        state_db.now_remove(user, slug, row["task_id"])
        return None
    if not _project_visible(slug, user):
        return None  # hidden, not deleted: it comes back if access does
    task = _task_or_none(slug, row["task_id"])
    if task is None:
        state_db.now_remove(user, slug, row["task_id"])
        return None
    return {
        "project": slug,
        "project_name": scopes.name(scopes.project(slug)),
        "task": task,
        "status_color": _status_color_or_none(slug, task.get("status")),
        "archived": _task_archived(slug, task),
        "started_at": row["started_at"],
    }


def _request_view(row: dict, user: str) -> tuple[dict | None, bool]:
    """(view, stale). `stale` means the row no longer makes sense and should
    be deleted — the task is gone, the status it asks for is gone or already
    reached, or the requester stopped being assigned. A view of None without
    `stale` is just hidden from this person."""
    slug = row["project"]
    if slug not in config.list_projects():
        return None, True
    if vault.has_vault(slug):
        return None, False
    task = _task_or_none(slug, row["task_id"])
    if task is None or row["to_status"] not in _task_statuses(slug, task):
        return None, True
    if row["state"] == "pending":
        if task.get("status") == row["to_status"]:
            return None, True
        if row["requester"] not in (task.get("assigned_to") or []) or row["requester"] == task.get("owner"):
            return None, True
    if not _project_visible(slug, user):
        return None, False
    return {
        "id": row["id"],
        "project": slug,
        "project_name": scopes.name(scopes.project(slug)),
        "task": task,
        "requester": row["requester"],
        "owner": task.get("owner"),
        "from_status": row["from_status"],
        "to_status": row["to_status"],
        "to_status_color": _status_color_or_none(slug, row["to_status"]),
        "status_color": _status_color_or_none(slug, task.get("status")),
        "note": row["note"],
        "state": row["state"],
        "decision_note": row["decision_note"],
        "created_at": row["created_at"],
    }, False


def _requests_for(user: str) -> dict:
    """Received = pending requests on tasks this person currently owns (the
    owner is read off the task each time, so a transferred task takes its
    requests with it). Sent = this person's own requests, pending or
    rejected. Nobody else ever sees a request — not even a project admin."""
    received, sent = [], []
    seen = set()
    for row in state_db.requests_pending() + state_db.requests_by_requester(user):
        if row["id"] in seen:
            continue
        seen.add(row["id"])
        view, stale = _request_view(row, user)
        if stale:
            state_db.request_delete(row["id"])
            continue
        if view is None:
            continue
        if row["requester"] == user:
            sent.append(view)
        elif row["state"] == "pending" and view["owner"] == user:
            received.append(view)
    attention = len(received) + sum(1 for v in sent if v["state"] == "rejected")
    return {"received": received, "sent": sent, "attention": attention}


def _own_request_or_404(request_id: int, user: str, *, as_owner: bool) -> tuple[dict, dict]:
    row = state_db.request_get(request_id)
    if row is None:
        raise HTTPException(404, "Request not found")
    if as_owner:
        task = _task_or_none(row["project"], row["task_id"])
        if task is None or task.get("owner") != user or not _project_visible(row["project"], user):
            raise HTTPException(404, "Request not found")  # not yours to see — same answer as a missing one
        return row, task
    if row["requester"] != user:
        raise HTTPException(404, "Request not found")
    return row, {}
