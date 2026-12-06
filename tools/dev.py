# language: Python, file: tools/dev.py
"""One command for the whole bench: `make dev` or `python tools/dev.py`.

Starts the API with reload and the Vite dev server side by side, then tears both
down on Ctrl+C.  Deliberately not a supervisor: one process each, inherited
stdio, so a traceback lands in the terminal that started it.
"""

import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API_HOST = "127.0.0.1"
API_PORT = os.environ.get("API_PORT", "8000")
UI_PORT = os.environ.get("UI_PORT", "5173")


def _spawn(args: list[str], cwd: Path) -> subprocess.Popen:
    return subprocess.Popen(args, cwd=str(cwd), env=os.environ.copy())


def _npm_args(argv: list[str]) -> list[str]:
    """Resolve npm to a real executable.

    CreateProcess cannot start a `.cmd` shim, so `subprocess.Popen(["npm.cmd", ...])`
    dies with WinError 2.  The shim itself runs `node <npm-cli.js> %*`; doing that
    directly also means terminate() hits node, not a wrapping cmd.exe.
    """
    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm:
        raise SystemExit("npm not found in PATH -- install Node 18+ (https://nodejs.org)")
    if os.name == "nt" and npm.lower().endswith(".cmd"):
        base = Path(npm).parent
        node = base / "node.exe"
        cli = base / "node_modules" / "npm" / "bin" / "npm-cli.js"
        if node.exists() and cli.exists():
            return [str(node), str(cli), *argv]
        return [os.environ.get("COMSPEC", "cmd.exe"), "/c", npm, *argv]
    return [npm, *argv]


def main() -> int:
    api = _spawn([
        sys.executable, "-m", "uvicorn", "backend.app.main:app",
        "--reload", "--reload-dir", "backend",
        "--host", API_HOST, "--port", API_PORT,
    ], ROOT)

    try:
        ui = _spawn(_npm_args(["run", "dev", "--", "--port", UI_PORT]), ROOT / "frontend")
    except BaseException:
        if api.poll() is None:
            api.terminate()
        raise

    print(f"api  http://{API_HOST}:{API_PORT}/docs", flush=True)
    print(f"ui   http://localhost:{UI_PORT}", flush=True)
    print("ctrl+c to stop both", flush=True)

    def _stop(*_):
        for proc in (ui, api):
            if proc.poll() is None:
                proc.terminate()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    try:
        while True:
            for label, proc in (("api", api), ("ui", ui)):
                code = proc.poll()
                if code is not None:
                    print(f"{label} exited with {code}", flush=True)
                    _stop()
                    return code if code else 0
            time.sleep(1.0)
    finally:
        _stop()
        for proc in (ui, api):
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()


if __name__ == "__main__":
    sys.exit(main())