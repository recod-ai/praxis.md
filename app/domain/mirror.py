"""Pushing scopes to the archeion (Forgejo) read-only mirror and keeping its collaborators in step with members."""



from .. import archeion_mirror, config, scopes, vault


def _mirror_project_to_archeion(slug: str, acting_user: str, message: str) -> None:
    """Best-effort push of a project's current state to its archeion mirror
    (see archeion_mirror.py) — called after every project-scope item
    mutation. Never touches an encrypted project: its whole point is
    staying off any second copy, mirror included."""
    if vault.has_vault(slug):
        return
    archeion_mirror.sync_project(slug, scopes.name(scopes.project(slug)), config.project_dir(slug), acting_user, message)


def _sync_project_collaborators_to_archeion(slug: str) -> None:
    if vault.has_vault(slug):
        return
    archeion_mirror.sync_collaborators(
        slug, scopes.name(scopes.project(slug)), scopes.members(scopes.project(slug)), lambda u: config.get_user_profile(u).get("email")
    )


def _mirror_kb_to_archeion(slug: str, acting_user: str, message: str) -> None:
    archeion_mirror.sync_project(
        archeion_mirror.kb_repo_name(slug), scopes.name(scopes.kb(slug)), config.kb_dir(slug), acting_user, message
    )


def _sync_kb_collaborators_to_archeion(slug: str) -> None:
    archeion_mirror.sync_collaborators(
        archeion_mirror.kb_repo_name(slug),
        scopes.name(scopes.kb(slug)),
        scopes.members(scopes.kb(slug)),
        lambda u: config.get_user_profile(u).get("email"),
    )


def _backfill_archeion_mirrors() -> None:
    """Brings every project and note base's archeion mirror (repo, content
    and member access) up to date — run once at startup so scopes that
    predate the mirror, or whose members were set before collaborator sync
    existed, show up for everyone in them without needing an edit first.
    Best-effort like everything in archeion_mirror."""
    for slug in config.list_projects():
        if vault.has_vault(slug):
            continue
        _mirror_project_to_archeion(slug, "praxis", "Sync mirror")
        _sync_project_collaborators_to_archeion(slug)
    for slug in config.list_knowledge_bases():
        _mirror_kb_to_archeion(slug, "praxis", "Sync mirror")
        _sync_kb_collaborators_to_archeion(slug)


def _sync_all_archeion_collaborators() -> None:
    """Re-applies every scope's members as mirror collaborators. Run
    periodically: an archeion account only exists after the person's first
    login there, so a member who logs in later gets access on the next run
    instead of waiting for a restart or a members change."""
    for slug in config.list_projects():
        _sync_project_collaborators_to_archeion(slug)  # skips encrypted projects itself
    for slug in config.list_knowledge_bases():
        _sync_kb_collaborators_to_archeion(slug)
