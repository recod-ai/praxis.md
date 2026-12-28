"""Every PRAXIS_* environment variable, read in one place.

`.env` is loaded here, before any variable is read, so the import order of
other modules no longer decides whether a value in `.env` is seen (spec/07 C7:
archeion_mirror and submodules used to read their variables before config.py
had loaded `.env`). Modules import their values from here and never read
os.environ for PRAXIS_* themselves.

.env holds real secrets for a deployment and is gitignored; .env.example lists
the variables. A missing .env (the common case in local dev) is not an error.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

APP_DIR = Path(__file__).resolve().parent.parent

load_dotenv(APP_DIR / ".env")


def _get(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


def required(name: str) -> str:
    """For variables a mode can't run without (OIDC): a missing one stops startup with a KeyError naming it."""
    return os.environ[name]


# --- storage ---
WORKSPACE_DIR = Path(_get("PRAXIS_WORKSPACE_DIR", str(APP_DIR / "workspace"))).resolve()
STATE_DB = Path(_get("PRAXIS_STATE_DB") or WORKSPACE_DIR.parent / "state.db")
MAX_UPLOAD_MB = int(_get("PRAXIS_MAX_UPLOAD_MB", "25"))

# --- sessions and login ---
DEV_SESSION_SECRET = "dev-only-insecure-secret"
SESSION_SECRET = _get("PRAXIS_SESSION_SECRET", DEV_SESSION_SECRET)
AUTH_MODE = _get("PRAXIS_AUTH_MODE", "dev")  # "dev" (type a username) or "oidc" (metroon)
# Usernames, comma-separated, allowed to edit the global item templates (S12).
# The session cookie is sent over HTTPS only (S11): on by default in OIDC mode,
# which is how praxis.md runs in production; PRAXIS_SECURE_COOKIE=0/1 overrides.
SECURE_COOKIE = _get("PRAXIS_SECURE_COOKIE", "1" if AUTH_MODE == "oidc" else "0") == "1"
SITE_ADMINS = frozenset(u.strip() for u in _get("PRAXIS_SITE_ADMINS").split(",") if u.strip())

# --- metroon (identity provider) ---
METROON_URL = _get("PRAXIS_METROON_URL")  # server-to-server
METROON_PUBLIC_URL = _get("PRAXIS_METROON_PUBLIC_URL")  # what the browser is sent to
INTERNAL_SYNC_SECRET = _get("PRAXIS_INTERNAL_SYNC_SECRET")

# --- encryption at rest (vault.py) ---
PROJECT_IDLE_TIMEOUT = int(_get("PRAXIS_PROJECT_IDLE_TIMEOUT", str(30 * 60)))
SCRATCH_DIR = Path(_get("PRAXIS_SCRATCH_DIR", "/dev/shm/praxis" if Path("/dev/shm").is_dir() else ""))

# --- archeion (Forgejo) read-only mirror ---
ARCHEION_URL = _get("PRAXIS_ARCHEION_URL").rstrip("/")
ARCHEION_ORG = _get("PRAXIS_ARCHEION_ORG")
ARCHEION_BOT_USERNAME = _get("PRAXIS_ARCHEION_BOT_USERNAME")
ARCHEION_BOT_PASSWORD = _get("PRAXIS_ARCHEION_BOT_PASSWORD")
ARCHEION_ADMIN_USERNAME = _get("PRAXIS_ARCHEION_ADMIN_USERNAME")
ARCHEION_ADMIN_PASSWORD = _get("PRAXIS_ARCHEION_ADMIN_PASSWORD")
ARCHEION_MIRRORS_DIR = Path(_get("PRAXIS_ARCHEION_MIRRORS_DIR", "/data/archeion-mirrors"))

# --- git submodule folders (submodules.py) ---
SUBMODULES_ORG = _get("PRAXIS_SUBMODULES_ORG")
SUBMODULES_PUBLIC_URL = _get("PRAXIS_SUBMODULES_PUBLIC_URL").rstrip("/")
SUBMODULES_SSH_PORT = _get("PRAXIS_SUBMODULES_SSH_PORT", "22").strip() or "22"
SUBMODULES_SYNC_SECONDS = float(_get("PRAXIS_SUBMODULES_SYNC_SECONDS", "15"))
