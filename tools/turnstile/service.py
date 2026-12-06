# language: Python, file: tools/turnstile/service.py
"""Turnstile solver service -- vendored from EzSolver, one Chrome per exit.

Upstream: https://github.com/ismoiloffS/EzSolver (MIT, `LICENSE` beside this
file).  The HTTP shape stays: a JSON `POST /solve` over plain sockets, no
framework to install.

    POST /solve
      {"sitekey": "0x4AAA...", "siteurl": "https://platform.iteracompute.com/sign-up",
       "action": "register", "cdata": "<registration_nonce>",
       "proxy": "host:port", "timeout": 45}
      -> {"token": "0.abc...", "elapsed": 4.23, "exit": "host:port"}
      -> {"error": "..."}                       on failure

    GET /health
      -> {"ok": true, "browsers": 2, "solves": 41, "failures": 2, "avg_ms": 5210}

Differences from upstream, and why:

* `action` / `cdata` / `proxy` passthrough, because the farm's target binds the
  token to the sign-up flow and expects the solve to come from the same exit as
  the registration POST.
* one persistent Chrome **per exit** instead of one for the whole service.
  Upstream reuses a single profile, which shares `_cfuvid` between all solves
  and makes a fleet look like one visitor; here each exit gets its own browser
  and profile, and different exits solve in parallel while requests to the same
  exit serialize on that browser.
* `MAX_BROWSERS` (env, default 3) caps open Chromes, evicting the
  least-recently-used exit -- about 180MB each, so the cap is the memory dial.
* `/health`, so the farm can tell "solver offline" from "Cloudflare said no"
  before spending a mailbox.
"""

import asyncio
import hashlib
import json
import os
import platform
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from socketserver import ThreadingMixIn
from typing import Optional

import nodriver as uc
from solver import (  # noqa: F401  (re-exported for tools that import the service)
    _find_chrome, _get_profile_dir, _start_xvfb_if_needed, profile_dir_for,
    solve_on_page, start_browser,
)

PORT = int(os.environ.get("PORT", 8191))
HOST = os.environ.get("HOST", "127.0.0.1")
MAX_BROWSERS = int(os.environ.get("MAX_BROWSERS", 3))
DEFAULT_TIMEOUT = int(os.environ.get("SOLVE_TIMEOUT", 45))


def exit_key(proxy: Optional[str]) -> str:
    """Stable key for one exit; `None` (direct) is its own key."""
    if not proxy:
        return "direct"
    return hashlib.sha1(proxy.encode("utf-8")).hexdigest()[:12]


class ExitSolver:
    """One Chrome, one event loop, one thread, pinned to one exit."""

    def __init__(self, proxy: Optional[str]):
        self.proxy = proxy
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._browser: Optional[uc.Browser] = None
        self._page: Optional[uc.Tab] = None
        self._lock = threading.Lock()
        self._started = False
        self.last_used = time.time()
        self.solves = 0
        self.failures = 0

    def _run_loop(self):
        asyncio.set_event_loop(self._loop)
        self._loop.run_forever()

    def start(self):
        if self._started:
            return
        self._thread.start()
        future = asyncio.run_coroutine_threadsafe(self._init_browser(), self._loop)
        future.result(timeout=45)
        self._started = True

    async def _init_browser(self):
        self._browser = await start_browser(
            profile_dir=profile_dir_for(self.proxy), proxy=self.proxy)
        self._page = await self._browser.get("about:blank")

    def solve(self, sitekey: str, siteurl: str, timeout: int,
              action: Optional[str] = None,
              cdata: Optional[str] = None) -> str:
        with self._lock:
            self.last_used = time.time()
            future = asyncio.run_coroutine_threadsafe(
                self._solve_async(sitekey, siteurl, timeout, action, cdata),
                self._loop)
            try:
                token = future.result(timeout=timeout + 20)
                self.solves += 1
                return token
            except Exception:
                self.failures += 1
                raise

    async def _solve_async(self, sitekey: str, siteurl: str, timeout: int,
                           action: Optional[str], cdata: Optional[str]) -> str:
        try:
            token = await solve_on_page(self._page, sitekey, siteurl, timeout,
                                        action=action, cdata=cdata)
            await self._page.get("about:blank")
            return token
        except Exception:
            # If the page or the browser crashed, attempt recovery once.
            try:
                await self._page.get("about:blank")
            except Exception:
                try:
                    self._browser.stop()
                except Exception:
                    pass
                await self._init_browser()
            raise

    def stop(self):
        if self._browser:
            try:
                self._browser.stop()
            except Exception:
                pass
        self._loop.call_soon_threadsafe(self._loop.stop)


class BrowserPool:
    """Bounded, exit-keyed pool of `ExitSolver` instances."""

    def __init__(self, max_browsers: int = MAX_BROWSERS):
        self.max_browsers = max(1, max_browsers)
        self._solvers: dict = {}
        self._lock = threading.Lock()

    def solve(self, sitekey: str, siteurl: str, timeout: int,
              action: Optional[str] = None, cdata: Optional[str] = None,
              proxy: Optional[str] = None) -> str:
        key = exit_key(proxy)
        with self._lock:
            solver = self._solvers.get(key)
            if solver is None:
                self._evict_if_needed()
                solver = ExitSolver(proxy)
                self._solvers[key] = solver
            else:
                solver.last_used = time.time()
        if not solver._started:
            solver.start()
        return solver.solve(sitekey, siteurl, timeout, action, cdata)

    def _evict_if_needed(self):
        while len(self._solvers) >= self.max_browsers:
            oldest_key = min(self._solvers,
                             key=lambda k: self._solvers[k].last_used)
            solver = self._solvers.pop(oldest_key)
            threading.Thread(target=solver.stop, daemon=True).start()

    def stats(self) -> dict:
        with self._lock:
            solvers = list(self._solvers.values())
        return {
            "browsers": len(solvers),
            "solves": sum(s.solves for s in solvers),
            "failures": sum(s.failures for s in solvers),
            "exits": [{"exit": s.proxy or "direct",
                       "solves": s.solves,
                       "failures": s.failures,
                       "age_s": round(time.time() - s.last_used, 1)}
                      for s in solvers],
        }

    def stop(self):
        with self._lock:
            solvers = list(self._solvers.values())
            self._solvers.clear()
        for solver in solvers:
            solver.stop()


_pool = BrowserPool()
_elapsed_total = 0.0
_elapsed_count = 0
_elapsed_lock = threading.Lock()


class ThreadedHTTPServer(ThreadingMixIn, HTTPServer):
    """One thread per request so a solve never blocks socket acceptance."""

    daemon_threads = True


def _ensure_display() -> Optional[subprocess.Popen]:
    """On Linux headless servers, start a virtual display so Chrome can run."""
    if platform.system() != "Linux":
        return None
    if os.environ.get("DISPLAY"):
        return None
    return _start_xvfb_if_needed()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep the console for solve results
        pass

    def _send(self, payload: dict, status: int = 200):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path.split("?")[0] in ("/health", "/"):
            with _elapsed_lock:
                avg_ms = round(1000 * _elapsed_total / _elapsed_count, 1) \
                    if _elapsed_count else 0.0
                solves = _elapsed_count
            stats = _pool.stats()
            stats.update({"ok": True, "solves": solves, "avg_ms": avg_ms,
                          "max_browsers": MAX_BROWSERS,
                          "default_timeout": DEFAULT_TIMEOUT})
            self._send(stats)
            return
        self._send({"error": "not found"}, 404)

    def do_POST(self):  # noqa: N802
        global _elapsed_total, _elapsed_count
        if self.path.split("?")[0] != "/solve":
            self._send({"error": "not found"}, 404)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            request = json.loads(self.rfile.read(length) or b"{}")
        except Exception as error:  # noqa: BLE001
            self._send({"error": f"bad json: {error}"}, 400)
            return

        sitekey = request.get("sitekey") or ""
        siteurl = request.get("siteurl") or ""
        if not sitekey or not siteurl:
            self._send({"error": "sitekey and siteurl are required"}, 400)
            return

        proxy = request.get("proxy") or None
        timeout = int(request.get("timeout") or DEFAULT_TIMEOUT)
        started = time.time()
        try:
            token = _pool.solve(
                sitekey, siteurl, timeout,
                action=request.get("action") or None,
                cdata=request.get("cdata") or None,
                proxy=proxy,
            )
        except Exception as error:  # noqa: BLE001
            elapsed = time.time() - started
            print(f"[service] FAIL {elapsed:.2f}s exit={proxy or 'direct'} "
                  f"{type(error).__name__}: {str(error)[:160]}")
            self._send({"error": f"{type(error).__name__}: {error}"}, 500)
            return

        elapsed = time.time() - started
        with _elapsed_lock:
            _elapsed_total += elapsed
            _elapsed_count += 1
        print(f"[service] OK {elapsed:.2f}s exit={proxy or 'direct'} "
              f"action={request.get('action') or '-'} token={token[:24]}...")
        self._send({"token": token, "elapsed": round(elapsed, 2),
                    "exit": proxy or "direct"})


def main():
    _ensure_display()
    server = ThreadedHTTPServer((HOST, PORT), Handler)
    print(f"[service] Turnstile solver service running on http://{HOST}:{PORT}")
    print(f"[service] POST /solve  GET /health  browsers<={MAX_BROWSERS} "
          f"timeout={DEFAULT_TIMEOUT}s")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        _pool.stop()
        server.server_close()


if __name__ == "__main__":
    main()
