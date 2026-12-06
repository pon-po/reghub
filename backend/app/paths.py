# language: Python, file: backend/app/paths.py
"""Absolute project paths.

The registrar still uses relative paths by contract.  Both the API and the
worker call `anchor_cwd()` once at startup so every module resolves the same
files regardless of where the process was launched from.
"""

import os
import pathlib

BACKEND_DIR = pathlib.Path(__file__).resolve().parents[1]
ROOT = BACKEND_DIR.parent
CONFIG_DEFAULT = BACKEND_DIR / "config.toml"
CONFIG_LOCAL = BACKEND_DIR / "config.local.toml"
DB_PATH = BACKEND_DIR / "tasks.db"
LOG_DIR = BACKEND_DIR / "logs"
LOG_FILE = LOG_DIR / "app.jsonl"
PROXY_STATE = BACKEND_DIR / "proxy_state.json"
TG_STATE = BACKEND_DIR / "tg_delivery.json"
SCREENSHOTS = ROOT / "screenshots"
# Production frontend bundle; absent in a dev checkout (Vite serves it then).
FRONTEND_DIST = ROOT / "frontend" / "dist"


def anchor_cwd() -> None:
    os.chdir(ROOT)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    SCREENSHOTS.mkdir(parents=True, exist_ok=True)