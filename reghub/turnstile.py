# language: Python, file: reghub/turnstile.py
"""Client for the local Turnstile solver service.

The registrar never drives a browser itself.  A provider whose signup is gated
by Cloudflare Turnstile asks this module for a token, and the module asks the
solver service -- a separate process (`tools/turnstile/service.py`, vendored
from EzSolver, MIT) that holds a real Chrome open per exit and clicks the
checkbox.  Two consequences worth knowing before reading the plugin:

* **A token is bound to how it was minted.**  Turnstile checks the page origin,
  the `action` and the `cData` the widget was rendered with.  A token minted on
  the wrong origin or without the site's nonce is refused by the platform even
  while it is fresh, so the caller must pass the site's own `action`/`cdata`
  through.  This module does not invent them.
* **"Solver offline" is not "site said no".**  `SolverUnavailable` exists so a
  stopped service lands as a blocked registration with a one-line fix, instead
  of burning a proxy pool retrying an exit that was never the problem.

Environment:

    TOKENHARBOR_TURNSTILE_URL   service base url (default http://127.0.0.1:8191)
    TOKENHARBOR_TURNSTILE_TIMEOUT  per-token budget in seconds (default 60)
"""

import os
from typing import Any, Optional

import requests
from requests.exceptions import RequestException

from .config import USER_AGENT

DEFAULT_TIMEOUT = float(os.environ.get("TOKENHARBOR_TURNSTILE_TIMEOUT", "60"))
START_HINT = ("start it with `python tools/turnstile/service.py` "
              "(needs Chrome and `pip install -r requirements-dev.txt`)")


class SolverUnavailable(RuntimeError):
    """The solver service is not answering -- nothing was attempted."""


class SolveFailed(RuntimeError):
    """The service ran and could not mint a token: this exit is the suspect."""


def base_url() -> str:
    return os.environ.get("TOKENHARBOR_TURNSTILE_URL", "http://127.0.0.1:8191").rstrip("/")


def exit_arg(proxy: Any) -> Optional[str]:
    """Turn the engine's proxy object into a Chrome `--proxy-server` value.

    Credentials stay in the string: the service turns them into a small
    extension, because Chrome cannot take proxy auth on the command line.
    """
    if proxy is None:
        return None
    if isinstance(proxy, str):
        return proxy or None
    try:
        if getattr(proxy, "raw", "") == "direct" or proxy.host_port == "direct":
            return None
        scheme = getattr(proxy, "scheme", "http") or "http"
        host_port = proxy.host_port
        user = getattr(proxy, "user", None)
        if user:
            return f"{scheme}://{user}:{getattr(proxy, 'pw', '') or ''}@{host_port}"
        return f"{scheme}://{host_port}"
    except Exception:
        return None


def health(timeout: float = 3.0) -> Optional[dict]:
    """Service stats, or `None` when it is not running."""
    try:
        response = requests.get(f"{base_url()}/health", timeout=timeout,
                                headers={"User-Agent": USER_AGENT})
        if response.status_code == 200:
            return response.json()
    except (RequestException, ValueError):
        return None
    return None


def is_available(timeout: float = 3.0) -> bool:
    return health(timeout) is not None


def solve(sitekey: str, siteurl: str, action: Optional[str] = None,
          cdata: Optional[str] = None, proxy: Any = None,
          timeout: Optional[float] = None) -> str:
    """Mint one token, or raise.

    `siteurl` must be a page **on the site's own origin**: Turnstile checks
    where the widget was rendered, so a solve pointed at the API host produces
    a token the platform will not accept.
    """
    if not sitekey:
        raise SolveFailed("no sitekey: the site's challenge config did not "
                          "carry one, so there is nothing to solve")
    budget = float(timeout or DEFAULT_TIMEOUT)
    payload = {
        "sitekey": sitekey,
        "siteurl": siteurl,
        "timeout": int(budget),
    }
    if action:
        payload["action"] = action
    if cdata:
        payload["cdata"] = cdata
    exit_value = exit_arg(proxy)
    if exit_value:
        payload["proxy"] = exit_value

    try:
        response = requests.post(
            f"{base_url()}/solve", json=payload,
            timeout=budget + 20, headers={"User-Agent": USER_AGENT})
    except RequestException as e:
        raise SolverUnavailable(
            f"no solver service at {base_url()} ({type(e).__name__}); "
            f"{START_HINT}") from e

    try:
        body = response.json()
    except ValueError:
        raise SolveFailed(f"solver answered non-JSON (http {response.status_code})")

    token = (body or {}).get("token")
    if response.status_code == 200 and token:
        return token
    raise SolveFailed(f"solver: {body.get('error') or f'http {response.status_code}'}")
