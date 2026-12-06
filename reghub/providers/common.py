# language: Python, file: reghub/providers/common.py
"""Shared plumbing for the OpenAI-compatible provider plugins.

Everything here is provider-agnostic:

* the four-field row shape (`provider|api_key|email|password`);
* the honest key check -- `/v1/models` is public on every provider in this
  list, so a 200 there proves nothing; only `chat/completions` with
  `max_tokens: 1` distinguishes a live key from a dead one;
* the one-off smoke probe used by `tools/provider_keys.py`;
* a local disposable-address fast-fail so a refused mailbox does not burn a
  mail mutation.

A plugin supplies its URLs, its model id and the part of signup that is its
own.  Nothing here knows a provider's name.
"""

from __future__ import annotations

import json
import re
import secrets
import string
from typing import Any, Optional

import requests
from requests.exceptions import RequestException

from ..config import HTTP_TIMEOUT, USER_AGENT
from .base import Account, BaseProvider, RegistrationContext  # noqa: F401


# Domains the free-mail backends in this project hand out.  Short on purpose:
# this is a fast-fail, not an authority -- the provider's own list decides.
DISPOSABLE_HINTS = (
    "dropmail.me", "emlpro.com", "temp-mail", "tempmail", "mail.tm",
    "mail.gw", "10minutemail", "guerrillamail", "yopmail", "sharklasers",
    "temp.tf", "mailinator", "tempmailo", "fakeinbox", "dispostable",
)


def looks_disposable(email: str) -> bool:
    domain = (email.rsplit("@", 1)[-1] or "").lower()
    return any(hint in domain for hint in DISPOSABLE_HINTS)


def random_password(length: int = 20) -> str:
    alphabet = string.ascii_letters + string.digits + "!@#$%^&*"
    return "".join(secrets.choice(alphabet) for _ in range(length))


def provider_row(slug: str, key: str, email: str, password: str) -> str:
    """Legacy `provider|api_key|email|password` line.

    Kept for one release so an existing operator file stays readable; new rows
    are `provider|n|api_key` plus a credentials sidecar.
    """
    for value in (slug, key, email, password):
        if "|" in str(value):
            raise ValueError("a provider row field cannot contain '|'")
    return f"{slug}|{key}|{email}|{password}"


def proxies_for(proxy: Any) -> Optional[dict]:
    try:
        return proxy.req_proxies() if proxy is not None else None
    except Exception:
        return None


def json_body(response: requests.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def error_text(body: Any, response: Optional[requests.Response] = None) -> str:
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err.get("code") or err)[:300]
        if err:
            return str(err)[:300]
        return str(body.get("message") or body)[:300]
    if body not in (None, ""):
        return str(body)[:300]
    if response is not None:
        return (response.text or "")[:300]
    return ""


def _post_chat(url: str, model: str, key: str, max_tokens: int,
               timeout: float, proxy: Any) -> requests.Response:
    return requests.post(
        url,
        headers={
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
            "User-Agent": USER_AGENT,
        },
        json={
            "model": model,
            "messages": [{"role": "user", "content": "ping"}],
            "max_tokens": max_tokens,
        },
        timeout=timeout,
        proxies=proxies_for(proxy),
    )


# A reasoning model answers a one-token probe with a 400 that names its floor
# ("reasoning requires max_tokens of at least 128").  Retrying at a ceiling
# every reasoning model in this list accepts is the difference between a true
# key reported as a transport error and the same key reported as valid.
_REASONING_RETRY_TOKENS = 128


def chat_completion(base_url: str, model: str, key: str,
                    proxy: Any = None,
                    timeout: float = HTTP_TIMEOUT * 2) -> dict:
    """One `max_tokens:1` call, mapped to the three-state key verdict.

    valid            200
    invalid          401, or 403 carrying a JSON error (a real refusal)
    transport_error  anything else -- 402 is a quota fact about the account,
                     not a verdict on the key, so it is not "invalid"
    """
    url = base_url.rstrip("/") + "/chat/completions"
    try:
        response = _post_chat(url, model, key, 1, timeout, proxy)
        if response.status_code == 400 and "max_tokens" in (response.text or ""):
            response = _post_chat(url, model, key, _REASONING_RETRY_TOKENS,
                                  timeout, proxy)
    except RequestException as e:
        return {"ok": False, "status": 0, "kind": "transport_error",
                "detail": f"{type(e).__name__}: {str(e)[:160]}"}

    if response.status_code == 200:
        return {"ok": True, "status": 200, "kind": "valid",
                "detail": "chat/completions 200",
                "body": json_body(response)}

    content_type = (response.headers.get("content-type") or "").lower()
    if response.status_code in (401, 403) and "json" in content_type:
        return {"ok": False, "status": response.status_code, "kind": "invalid",
                "detail": error_text(json_body(response), response)
                or f"http {response.status_code}"}

    return {"ok": False, "status": response.status_code,
            "kind": "transport_error",
            "detail": f"http {response.status_code}: {response.text[:160]}"}


def validate_openai_key(base_url: str, model: str, key: str,
                        proxy: Any = None) -> str:
    return chat_completion(base_url, model, key, proxy)["kind"]


def list_models(base_url: str, key: str, proxy: Any = None) -> list:
    """Model ids from an OpenAI-compatible `/models`.

    A public catalog answers without a key, so a 200 here is reachability, not
    a key verdict -- this is only ever used to describe the run, never to
    accept or reject a key.
    """
    try:
        response = requests.get(
            base_url.rstrip("/") + "/models",
            headers={"Authorization": f"Bearer {key}",
                     "User-Agent": USER_AGENT,
                     "Accept": "application/json"},
            timeout=HTTP_TIMEOUT,
            proxies=proxies_for(proxy),
        )
    except RequestException:
        return []
    if response.status_code != 200:
        return []
    data = json_body(response)
    items = (data or {}).get("data") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return []
    return [m.get("id") for m in items if isinstance(m, dict) and m.get("id")]


_SECRET_RE = re.compile(r"^(?:sk-|thk_|ick_)[A-Za-z0-9_\-]{8,}$")


def extract_secret(body: Any) -> str:
    """First key-shaped secret anywhere in a JSON body.

    A console's key payload is not documented, so the shape is not guessed --
    only a candidate is picked.  The caller proves it with `validate_key`
    before it is written anywhere, so a wrong candidate fails loudly instead of
    becoming a dead row.

    The prefix list is deliberate: `sk-` (OpenAI-style resellers), `thk_`
    (tokenharbor), `ick_` (IteraCompute).  A new provider with a new prefix
    gets a line here rather than a looser pattern -- "any long string" would
    happily return a display name or an id.
    """
    found: list[str] = []

    def walk(node: Any) -> None:
        if len(found) >= 4:
            return
        if isinstance(node, dict):
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)
        elif isinstance(node, str):
            text = node.strip()
            if _SECRET_RE.match(text):
                found.append(text)

    walk(body)
    return found[0] if found else ""


class OpenAIProvider(BaseProvider):
    """Base for an OpenAI-compatible endpoint.

    `register` stays abstract: a provider that cannot create an account without
    a captcha must say so, not inherit a fake implementation.  Everything that
    is the same across these endpoints -- row shape, key check, probe, page
    leg -- lives here once.
    """

    slug = ""
    display_name = ""
    base_url = ""
    model = ""
    needs_proxy = False
    needs_email = True
    account_password = ""
    uses_provider_output = True
    # A plugin's rows carry the slug, because several plugins share one file.
    # `[output] provider_row_format` overrides it; `{provider}` is the one field
    # to keep if the file must stay attributable to a target.
    default_row_format = "{provider}|{n}|{api_key}"
    registration_gate = ""
    registration_remedy = ""
    # True when the provider's `/models` refuses anonymous callers: a 200 there
    # is then a real key verdict rather than a reachability fact, and it is the
    # only honest check for a provider whose free models would otherwise have
    # to be guessed before the key is known.
    models_require_key = False

    def __init__(self, proxy: Any = None, base_url: Optional[str] = None,
                 model: Optional[str] = None):
        self.proxy = proxy
        if base_url:
            self.base_url = base_url
        if model:
            self.model = model

    # ----- the provider contract ------------------------------------------

    def validate_key(self, key: str, proxy: Any = None) -> str:
        if self.models_require_key:
            return self._models_verdict(key, proxy)
        return validate_openai_key(
            self.base_url, self.model, key,
            proxy if proxy is not None else self.proxy)

    def smoke_test(self, key: str, proxy: Any = None) -> dict:
        where = proxy if proxy is not None else self.proxy
        if self.models_require_key:
            # The catalog is the provider's own answer to "what can this key
            # call".  A dead key must read as `invalid` here, not as "no model":
            # the verdict comes first, the model second.
            check = self._models_check(key, where)
            if check["kind"] != "valid":
                return check
            model = self.probe_model(key, where)
            if not model:
                return {"ok": False, "status": 200, "kind": "unsupported",
                        "detail": f"{self.slug} served no model for this key"}
            return chat_completion(self.base_url, model, key, where)
        return chat_completion(self.base_url, self.model, key, where)

    def probe_model(self, key: str, proxy: Any = None) -> str:
        """`model` when the key's own catalog offers it, else the first id."""
        ids = self.list_models(key, proxy)
        if self.model and self.model in ids:
            return self.model
        return ids[0] if ids else ""

    def _models_check(self, key: str, proxy: Any = None) -> dict:
        """Key verdict from an authenticated catalog endpoint."""
        try:
            response = requests.get(
                self.base_url.rstrip("/") + "/models",
                headers={"Authorization": f"Bearer {key}",
                         "User-Agent": USER_AGENT,
                         "Accept": "application/json"},
                timeout=HTTP_TIMEOUT,
                proxies=proxies_for(proxy if proxy is not None else self.proxy),
            )
        except RequestException as e:
            return {"ok": False, "status": 0, "kind": "transport_error",
                    "detail": f"{type(e).__name__}: {str(e)[:160]}"}

        if response.status_code == 200:
            return {"ok": True, "status": 200, "kind": "valid",
                    "detail": "/models 200"}

        content_type = (response.headers.get("content-type") or "").lower()
        if response.status_code in (401, 403) and "json" in content_type:
            return {"ok": False, "status": response.status_code, "kind": "invalid",
                    "detail": error_text(json_body(response), response)
                    or f"http {response.status_code}"}

        return {"ok": False, "status": response.status_code,
                "kind": "transport_error",
                "detail": f"http {response.status_code}: {response.text[:160]}"}

    def _models_verdict(self, key: str, proxy: Any = None) -> str:
        return self._models_check(key, proxy)["kind"]

    def list_models(self, key: str, proxy: Any = None) -> list:
        return list_models(self.base_url, key,
                           proxy if proxy is not None else self.proxy)

    # ----- shared plumbing -------------------------------------------------

    def page_leg(self, proxy: Any, timeout_ms: int) -> bool:
        """The API host answers before a mailbox is spent."""
        try:
            response = requests.get(
                self.base_url.rstrip("/") + "/models",
                timeout=timeout_ms / 1000.0,
                headers={"User-Agent": USER_AGENT,
                         "Accept": "application/json"},
                proxies=proxies_for(proxy),
                allow_redirects=True,
            )
        except Exception:
            return False
        if response.status_code >= 500:
            return False
        # 200 means the catalog is public; 401/403 means the host is there but
        # the route is guarded.  Both are reachability, not a verdict.
        return True

    def _blocked(self) -> "RegistrationBlocked":
        from ..errors import RegistrationBlocked
        return RegistrationBlocked(self.slug, self.registration_gate,
                                   self.registration_remedy)

    def _session(self) -> requests.Session:
        session = requests.Session()
        session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
        })
        return session

    # ----- email verification ---------------------------------------------

    def wait_for_verify_link(self, ctx, email: str,
                             timeout: float = 180.0) -> Optional[str]:
        """Poll the mailbox for the provider's confirmation URL.

        A key minted at signup is often provisional: the site sends a link and
        the account is only whole once that link is opened.  The caller decides
        whether the link matters; this only finds it.
        """
        import time as _time

        pattern = getattr(self, "verify_pattern", "")
        if not pattern or ctx.mail is None:
            return None
        rx = re.compile(pattern)
        deadline = _time.monotonic() + timeout
        while _time.monotonic() < deadline:
            ctx.checkpoint("verify-mail")
            try:
                messages = ctx.mail.get_messages(email, ctx.proxy)
            except Exception as e:
                ctx.emit("warn", step="verify-mail",
                         msg=f"inbox unreachable: {type(e).__name__}")
                return None
            for message in messages or []:
                hit = rx.search(json.dumps(message, ensure_ascii=False))
                if hit:
                    return hit.group(0)
            _time.sleep(6)
        return None

    def open_verify_link(self, link: str, proxy: Any = None) -> int:
        """GET the confirmation URL.  Status only; the page is HTML."""
        try:
            response = self._session().get(link, timeout=HTTP_TIMEOUT * 2,
                                           proxies=proxies_for(proxy))
        except RequestException as e:
            return 0
        return response.status_code