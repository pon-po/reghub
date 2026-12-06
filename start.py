# language: Python, file: start.py
"""One command for the whole bench: `python start.py`.

Bootstraps what is missing (env file, python deps, node_modules) and then hands
off to tools/dev.py, which runs uvicorn :8000 and vite :5173 side by side.
Nothing else is required -- the panel is at http://localhost:5173 afterwards.
"""

from __future__ import annotations

import argparse
import os
import shutil
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"
REQUIRED_PY = ("fastapi", "uvicorn", "pydantic", "pydantic_settings", "requests", "socks")


def npm_bin() -> str | None:
    for name in ("npm.cmd", "npm"):
        found = shutil.which(name)
        if found:
            return found
    return None


def port_busy(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.4)
        return sock.connect_ex((host, port)) == 0


def step(text: str) -> None:
    print(f"[start] {text}", flush=True)


def ensure_env() -> None:
    env_path = ROOT / ".env"
    if env_path.exists():
        return
    example = ROOT / ".env.example"
    if not example.exists():
        return
    shutil.copyfile(example, env_path)
    step(".env created from .env.example -- fill TG_BOT_TOKEN before running the worker")


def missing_py_deps() -> list[str]:
    missing = []
    for name in REQUIRED_PY:
        try:
            __import__(name)
        except ImportError:
            missing.append(name)
    return missing


def ensure_py_deps() -> bool:
    missing = missing_py_deps()
    if not missing:
        return True
    step(f"installing python deps (missing: {', '.join(missing)})")
    requirements = ROOT / "backend" / "requirements.txt"
    if not requirements.is_file():
        print("[start] backend/requirements.txt not found -- cannot install", flush=True)
        return False
    cmd = [sys.executable, "-m", "pip", "install", "-q", "-r", str(requirements)]
    return subprocess.run(cmd, cwd=str(ROOT)).returncode == 0


def ensure_node_deps(npm: str) -> bool:
    if (FRONTEND / "node_modules").exists():
        return True
    step("installing frontend deps (npm install, first run takes a minute)")
    return subprocess.run([npm, "install"], cwd=str(FRONTEND)).returncode == 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Start reghub (API :8000 + UI :5173).")
    parser.add_argument("--skip-install", action="store_true", help="never touch pip/npm")
    parser.add_argument("--api-port", default="8000", help="uvicorn port (default 8000)")
    parser.add_argument("--ui-port", default="5173", help="vite port (default 5173)")
    args = parser.parse_args()

    ensure_env()

    if not args.skip_install:
        if not ensure_py_deps():
            print("[start] python deps failed -- run: pip install -r requirements-dev.txt", flush=True)
            return 1

    npm = npm_bin()
    if not npm:
        print("[start] npm not found in PATH -- install Node 18+ (https://nodejs.org)", flush=True)
        return 1

    if not args.skip_install and not ensure_node_deps(npm):
        print("[start] npm install failed -- run it manually in frontend/", flush=True)
        return 1

    if port_busy("127.0.0.1", int(args.api_port)):
        print(f"[start] port {args.api_port} is already in use -- stop the other process or pass --api-port", flush=True)
        return 1
    if port_busy("localhost", int(args.ui_port)):
        print(f"[start] port {args.ui_port} is already in use -- stop the other process or pass --ui-port", flush=True)
        return 1

    step(f"api  http://127.0.0.1:{args.api_port}/docs")
    step(f"ui   http://localhost:{args.ui_port}")
    step("ctrl+c stops both")

    dev = ROOT / "tools" / "dev.py"
    if not dev.exists():
        print(f"[start] missing {dev}", flush=True)
        return 1

    try:
        return subprocess.run(
            [sys.executable, str(dev)],
            cwd=str(ROOT),
            env={**os.environ, "API_PORT": args.api_port, "UI_PORT": args.ui_port},
        ).returncode
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
