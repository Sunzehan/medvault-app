"""Path configuration for the MedVault application.

All paths can be overridden through environment variables so the same package
runs both on a workstation checkout and on the on-prem GPU server.
"""
import os
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = APP_DIR.parent


def _default_data_dir() -> Path:
    # Layouts, in priority order:
    #   <app>/data_v2           submission bundle (package next to its data)
    #   <project>/data_v2       on-prem server checkout
    #   <project>/medvault/data_v2  local working copy
    for cand in (APP_DIR / "data_v2", PROJECT_ROOT / "data_v2",
                 PROJECT_ROOT / "medvault" / "data_v2"):
        if (cand / "notes.jsonl").exists():
            return cand
    return APP_DIR / "data_v2"


def _default_index_dir() -> Path:
    for cand in (APP_DIR / "index", PROJECT_ROOT / "index"):
        if (cand / "chroma.sqlite3").exists():
            return cand
    return APP_DIR / "index"


def _env(name: str, default: Path) -> Path:
    v = os.environ.get(name)
    return Path(v).expanduser() if v else default


DATA_DIR = _default_data_dir()
INDEX_DIR = _env("MEDVAULT_INDEX", _default_index_dir())
AUDIT_LOG = _env("MEDVAULT_AUDIT_LOG", PROJECT_ROOT / "logs" / "medvault_audit.jsonl")
ROLES_FILE = _env("MEDVAULT_ROLES", APP_DIR / "roles.json")