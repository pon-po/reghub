# language: Python, file: reghub/providers/tokenharbor.py
"""TokenHarbor provider: the whole wire contract in one plugin.

Moved 1:1 out of `site.py` + `httpflow.py`.  The chain, as measured live:

  GET  /signup                     SSR form with `$ACTION_*` fields
  GET  /api/auth/signup-precheck   {"needCaptcha": bool}
  POST /login?mode=signup          multipart server action
  GET  <verify link>               lands on /dashboard
  POST /login                      the same dance with the signIn action
  GET  /api/keys                   the session's keys
  POST /api/keys                   -> plaintext `thk_live_...`
  GET  /v1/models                  key validation
"""

import re
import time
import uuid
from datetime import datetime, timezone
from typing import Dict, Optional, Tuple

import requests
from requests.exceptions import RequestException

from ..config import (
    HTTP_GET_RETRIES, HTTP_SUBMIT_TIMEOUT, HTTP_TIMEOUT, MAX_EMAIL_RETRIES,
    POLL_INTERVAL, POLL_TIMEOUT, USER_AGENT,
)
from ..errors import (
    AccountStranded, AttemptFailed, CaptchaRequired, NetworkBlocked, ProxyDead,
    SelectorMiss, SignupsPaused, TaskCancelled,
)
from ..log import log, log_raw, mark
from .base import Account, BaseProvider, Outcome, RegistrationContext
from ..provider_const import (
    ACCOUNT_CAP_HINT, ACCOUNT_CAP_MARKERS, ACCOUNT_PASSWORD, API_KEYS_PAGE,
    CAPTCHA_MARKERS, CAPTCHA_TEXT_HINT, CLOUDFLARE_CHALLENGE_HINT,
    DASHBOARD_URL, EMAIL_TAKEN_HINT, FREE_TIER_URL, KEYS_URL, LOGIN_URL,
    MODELS_URL, NETWORK_BLOCK_HINTS, PRECHECK_RETRY_HINT, PRECHECK_URL,
    PRIVACY_URL, SIGNUPS_PAUSED_HINT, SIGNUP_POST_URL, SIGNUP_URL, SITE_BASE,
    THROWAWAY_HINT, TIMEZONE, VERCEL_CHECKPOINT_HINT, VERIFY_LINK_RE,
)
from ..consent import build_shown_text

# ============================== PARSING ==============================

_HIDDEN_TAG = re.compile(r"<input[^>]*type=\"hidden\"[^>]*>", re.I)
_ATTR_NAME = re.compile(r"name=\"([^\"]*)\"")
_ATTR_VALUE = re.compile(r"value=\"([^\"]*)\"")
_ERR_PLAIN = re.compile(r"\"error\"\s*:\s*\"([^\"]{0,300})\"")
_ERR_ESCAPED = re.compile(r"\\\"error\\\"\s*:\s*\\\"([^\"\\]{0,300})")
_CODE_PLAIN = re.compile(r"\"code\"\s*:\s*\"([A-Za-z0-9_]{0,40})\"")
_ACTION_ID = re.compile(r"\"id\"\s*:\s*\"([0-9a-f]{40,64})\"")

# Phrases the signup page also carries in its inline i18n table.  A body match
# on one of these says only that the page has a dictionary, so they count only
# when they arrive in the server's own error text or code.  The rest were
# checked against a captured page and do not appear there -- a body match on
# those still means something happened.
_DICTIONARY_PHRASES = frozenset((
    EMAIL_TAKEN_HINT,
    CAPTCHA_TEXT_HINT,
    SIGNUPS_PAUSED_HINT,
    "not supported for new accounts",
    "not supported for token harbor accounts",
))


def _unescape(value: str) -> str:
    return (value.replace("&quot;", "\"")
                 .replace("&#x27;", "'")
                 .replace("&amp;", "&")
                 .replace("&lt;", "<")
                 .replace("&gt;", ">"))


def parse_action_fields(html: str) -> Dict[str, str]:
    fields: Dict[str, str] = {}
    for tag in _HIDDEN_TAG.findall(html or ""):
        name = _ATTR_NAME.search(tag)
        if not name:
            continue
        value = _ATTR_VALUE.search(tag)
        fields[name.group(1)] = _unescape(value.group(1) if value else "")
    return fields


def action_id(fields: Dict[str, str]) -> str:
    blob = fields.get("$ACTION_1:0") or ""
    found = _ACTION_ID.search(blob)
    return found.group(1) if found else ""


def error_text(html: str) -> Optional[str]:
    for pattern in (_ERR_PLAIN, _ERR_ESCAPED):
        found = pattern.search(html or "")
        if found:
            return found.group(1)[:300]
    return None


def error_code(html: str) -> Optional[str]:
    found = _CODE_PLAIN.search(html or "")
    return found.group(1) if found else None


def extract_verify_link(msgs: list) -> Optional[str]:
    import json

    for m in reversed(msgs):  # newest first
        text = m if isinstance(m, str) else json.dumps(m, ensure_ascii=False)
        found = VERIFY_LINK_RE.search(text)
        if found:
            return found.group(0)
    return None


# ============================== CLIENT / PROVIDER ==============================

class TokenHarborProvider(BaseProvider):
    """One HTTP session plus the TokenHarbor policy around it.

    Instances are cheap and per-attempt: they hold cookies, the per-deploy
    action fields and the fingerprint.  The class-level attributes are the
    plugin contract used by the registry and the UI.
    """

    slug = "tokenharbor"
    display_name = "TokenHarbor"
    needs_proxy = True
    needs_email = True
    account_password = ACCOUNT_PASSWORD
    base_url = SITE_BASE + "/v1"
    # The provider is model-agnostic for registration; the free route is only
    # needed when the minted key is smoke-tested or used by the operator.
    free_model = "deepseek-v4.1-flash:free"
    model = "deepseek-v4.1-flash:free"
    config_schema = {
        "type": "object",
        "properties": {
            "base_url": {"type": "string", "title": "Base URL",
                         "default": SITE_BASE},
            "account_password": {"type": "string", "title": "Account password",
                                 "default": ACCOUNT_PASSWORD},
            "model": {"type": "string", "title": "Free model",
                      "default": "deepseek-v4.1-flash:free",
                      "description": "Model id used by the smoke test on a "
                                     "minted key"},
            "timezone": {"type": "string", "title": "Timezone",
                         "default": TIMEZONE},
            "confirmed": {"type": "boolean", "title": "Confirmed",
                          "default": False,
                          "description": "Operator confirms the registrar "
                                         "works against this site"},
        },
    }

    def __init__(self, proxy=None, account_password: Optional[str] = None):
        self.proxy = proxy
        self.fp = str(uuid.uuid4())
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept-Language": "en-US,en;q=0.9",
        })
        self.action: Dict[str, str] = {}
        self.precheck_token: Optional[str] = None
        self.last_body = ""
        self.last_url = ""
        self.last_status = 0
        if account_password:
            self.account_password = account_password

    # ----- transport -----

    @property
    def _proxies(self) -> Optional[dict]:
        return self.proxy.req_proxies() if self.proxy else None

    def _request(self, method: str, url: str, timeout: float = HTTP_TIMEOUT,
                 **kw) -> requests.Response:
        """One request, with retries only for idempotent GETs.

        A single read-timeout used to turn into a dead exit.  GET is safe to
        replay; POST is not, so a failed submit still means ProxyDead.
        """
        attempts = (HTTP_GET_RETRIES + 1) if method.upper() == "GET" else 1
        last_exc: Optional[RequestException] = None
        for attempt in range(attempts):
            try:
                r = self.session.request(method, url, proxies=self._proxies,
                                         timeout=timeout, **kw)
            except RequestException as e:
                last_exc = e
                if attempt + 1 < attempts:
                    from ..log import wait_backoff
                    wait_backoff(0.4 * (attempt + 1))
                    continue
                raise ProxyDead(f"{type(e).__name__}: {str(e)[:140]}")
            if (method.upper() == "GET" and r.status_code in (502, 503, 504)
                    and attempt + 1 < attempts):
                from ..log import wait_backoff
                wait_backoff(0.4 * (attempt + 1))
                continue
            self.last_body, self.last_url, self.last_status = (
                r.text, r.url, r.status_code)
            self._guard(r)
            return r
        raise ProxyDead(f"{type(last_exc).__name__}: {str(last_exc)[:140]}")

    def _guard(self, r: requests.Response) -> None:
        head = (r.text or "")[:6000].lower()
        mitigated = ""
        for key, value in r.headers.items():
            if key.lower() == "cf-mitigated":
                mitigated = value.lower()
        if mitigated == "challenge" or CLOUDFLARE_CHALLENGE_HINT in head:
            raise ProxyDead(f"Cloudflare challenge (http {r.status_code}) "
                            "on this exit")
        if VERCEL_CHECKPOINT_HINT in head:
            raise ProxyDead(f"Vercel security checkpoint (http {r.status_code}) "
                            "on this exit")

    def dump(self, tag: str) -> None:
        if self.last_body:
            from ..log import dump_html
            dump_html(self.last_body, tag, note=f"url={self.last_url}")

    def authed(self) -> bool:
        return any(k.startswith("sb-auth-auth-token")
                   for k in self.session.cookies.keys())

    # ----- steps -----

    def open(self) -> Dict[str, str]:
        r = self._request("GET", SIGNUP_URL)
        if r.status_code != 200:
            raise AttemptFailed(f"GET /signup -> http {r.status_code}")
        fields = parse_action_fields(r.text)
        if "$ACTION_REF_1" not in fields or not action_id(fields):
            raise SelectorMiss("$ACTION_* hidden fields in the SSR signup form")
        self.action = fields
        return fields

    # Kept for the old `dump` subcommand and any external caller.
    open_signup = open

    def precheck(self) -> Optional[bool]:
        """Ask the gate for a signup token and keep it.

        The token is not optional.  A signup posted without a live token is
        answered with the code-less "Too many sign-ups from this network."
        string -- which reads exactly like a network cap and is why every exit
        was being burned for no reason.  Keep the token, hand it to `submit`.
        """
        try:
            r = self._request("GET", PRECHECK_URL, params={"fp": self.fp})
        except ProxyDead:
            raise
        if r.status_code != 200:
            log_raw(f"PRECHECK_SKIPPED: http={r.status_code}")
            return None
        try:
            data = r.json() or {}
        except ValueError:
            log_raw("PRECHECK_SKIPPED: non-json body")
            return None
        token = data.get("token")
        if isinstance(token, str) and token:
            self.precheck_token = token
        else:
            log_raw("PRECHECK_SKIPPED: no token in body")
        need = bool(data.get("needCaptcha"))
        if need:
            raise CaptchaRequired(
                "signup-precheck says needCaptcha=true for this "
                "fingerprint/exit -- no HTTP path through Turnstile")
        return need

    def refresh_precheck_token(self) -> Optional[str]:
        """Second, fresh token for the same fingerprint.

        The site's own JS does this once when the action answers with
        `PRECHECK_RETRY_HINT`.  Returns the new token, or None when the gate
        hands back the same one (nothing to gain by re-posting).
        """
        old = self.precheck_token
        self.precheck()
        if self.precheck_token and self.precheck_token != old:
            return self.precheck_token
        return None

    def _post_signup(self, email: str, password: str) -> requests.Response:
        if not self.action:
            self.open()
        form = dict(self.action)
        form.update({
            "device_fingerprint": self.fp,
            "email": email,
            "password": password,
            "age_confirmed": "1",
            "timezone": TIMEZONE,
            "next": "",
        })
        if self.precheck_token:
            form["precheck_token"] = self.precheck_token
        return self._request(
            "POST", SIGNUP_POST_URL,
            files=[(k, (None, v)) for k, v in form.items()],
            timeout=HTTP_SUBMIT_TIMEOUT,
            headers={"Origin": SITE_BASE,
                     "Referer": SIGNUP_POST_URL,
                     "Accept": "text/html,application/xhtml+xml"},
        )

    @staticmethod
    def _dead_token(r: requests.Response) -> bool:
        low = (r.text or "").lower()
        if ACCOUNT_CAP_HINT in low:
            return False
        return PRECHECK_RETRY_HINT in low

    def submit(self, email: str, password: str) -> Outcome:
        if not self.precheck_token:
            self.precheck()
        r = self._post_signup(email, password)
        if self._dead_token(r):
            fresh = self.refresh_precheck_token()
            if fresh:
                log_raw(f"PRECHECK_RETRY: {fresh[:20]}... same exit")
                r = self._post_signup(email, password)
        return self._classify(r)

    def submit_signup(self, email: str, password: str) -> Tuple[str, str]:
        outcome = self.submit(email, password)
        return outcome.kind, outcome.detail

    def _seen(self, phrase: str, signal: str, low: str) -> bool:
        """Whether the phrase is the server's own message.

        A phrase the page also carries in its inline i18n table needs the
        server to have sent it; a body match alone is evidence of a dictionary,
        not of an outcome.
        """
        if phrase in signal:
            return True
        return phrase not in _DICTIONARY_PHRASES and phrase in low

    def _classify(self, r: requests.Response) -> Outcome:
        body = r.text or ""
        low = body.lower()

        if self.authed():
            return Outcome("created", f"cookies={len(self.session.cookies)}")
        if "/dashboard" in (r.url or "").lower():
            return Outcome("created", "redirected to dashboard")

        signal = f"{error_text(body) or ''} {error_code(body) or ''}".strip().lower()

        for marker in ACCOUNT_CAP_MARKERS:
            if marker in low:
                return Outcome("network_blocked", f"account_cap ({marker})")
        if self._seen(PRECHECK_RETRY_HINT, signal, low):
            return Outcome("network_blocked",
                           "precheck token refused twice (token retry signal)")
        for hint in NETWORK_BLOCK_HINTS:
            if self._seen(hint, signal, low):
                return Outcome("network_blocked", hint)

        if self._seen(SIGNUPS_PAUSED_HINT, signal, low):
            raise SignupsPaused("'New sign-ups are paused' rendered after submit")

        if self._seen(THROWAWAY_HINT, signal, low):
            return Outcome("throwaway", THROWAWAY_HINT)
        if self._seen(EMAIL_TAKEN_HINT, signal, low):
            return Outcome("email_taken", EMAIL_TAKEN_HINT)

        for marker in CAPTCHA_MARKERS:
            if marker in low:
                raise CaptchaRequired(f"captcha demanded at submit ({marker})")
        if self._seen(CAPTCHA_TEXT_HINT, signal, low):
            raise CaptchaRequired("Turnstile widget rendered instead of the form")

        detail = error_text(body) or error_code(body) or f"http {r.status_code}"
        return Outcome("rejected", detail)

    def verify(self, link: str) -> str:
        r = self._request("GET", link, timeout=HTTP_TIMEOUT * 2)
        if "/dashboard" not in r.url.lower():
            raise AttemptFailed(f"verify link landed on {r.url}")
        return r.url

    def signin(self, email: str, password: str) -> None:
        r = self._request("GET", LOGIN_URL)
        if r.status_code != 200:
            raise AttemptFailed(f"GET /login -> http {r.status_code}")
        fields = parse_action_fields(r.text)
        if not action_id(fields):
            raise SelectorMiss("$ACTION_* hidden fields in the SSR sign-in form")
        form = dict(fields)
        form.update({
            "device_fingerprint": self.fp,
            "email": email,
            "password": password,
            "timezone": TIMEZONE,
            "next": "",
        })
        self._request(
            "POST", LOGIN_URL,
            files=[(k, (None, v)) for k, v in form.items()],
            timeout=HTTP_SUBMIT_TIMEOUT,
            headers={"Origin": SITE_BASE,
                     "Referer": LOGIN_URL,
                     "Accept": "text/html,application/xhtml+xml"},
        )
        if not self.authed():
            raise AttemptFailed(
                "sign-in rejected: " + (error_text(self.last_body)
                                        or f"http {self.last_status}"))

    # ----- keys -----

    def keys(self) -> list:
        r = self._request("GET", KEYS_URL)
        if r.status_code != 200:
            raise AttemptFailed(f"GET /api/keys -> http {r.status_code}")
        try:
            return (r.json() or {}).get("keys") or []
        except ValueError:
            raise AttemptFailed("GET /api/keys returned non-json")

    def mint_key(self, label: str) -> str:
        r = self._request(
            "POST", KEYS_URL,
            json={"label": label, "name": label, "providerBlock": [],
                  "smartRoutingEnabled": True, "fallbackEnabled": True},
            headers={"Origin": SITE_BASE, "Referer": API_KEYS_PAGE},
        )
        if r.status_code not in (200, 201):
            raise AttemptFailed(
                f"POST /api/keys -> http {r.status_code}: "
                f"{error_text(r.text) or r.text[:120]}")
        try:
            data = r.json() or {}
        except ValueError:
            raise AttemptFailed("POST /api/keys returned non-json")
        key = data.get("plaintext") or (data.get("key") or {}).get("key")
        if not key:
            raise AttemptFailed("key minted but no plaintext returned")
        return key

    # ----- free models -----

    def enable_free_models(self) -> bool:
        """Turn free models on for the signed-in account.

        The dashboard's consent modal is the only switch, and it is a plain
        `POST /api/me/privacy`.  It is refused with `stale_text` unless
        `shown_text` matches the string the server builds for the account's
        `required_consent_version`, so the text is rebuilt from the live model
        labels.  Idempotent: an account already on answers `ok` and changes
        nothing.
        """
        try:
            r = self._request("GET", PRIVACY_URL)
            state = r.json() or {}
        except (RequestException, ValueError):
            state = {}
        if state.get("free_models_enabled") is True:
            return True

        try:
            labels = (self._request("GET", FREE_TIER_URL).json()
                      or {}).get("model_labels") or []
        except (RequestException, ValueError):
            labels = []

        payload = {
            "free_models_enabled": True,
            "shown_text": build_shown_text(labels),
            "screen": "consent_modal",
            "path": "/dashboard",
        }
        r = self._request(
            "POST", PRIVACY_URL, json=payload,
            headers={"Origin": SITE_BASE, "Referer": DASHBOARD_URL},
        )
        try:
            data = r.json() or {}
        except ValueError:
            data = {}
        return data.get("free_models_enabled") is True

    # ----- provider contract -----

    def key_label(self, n: int) -> str:
        return f"key_api_{n}"

    def validate_key(self, key: str, proxy=None) -> str:
        return validate_key(key, proxy or self.proxy)

    def list_models(self, key: str, proxy=None) -> list:
        """The site's own `/v1/models`, for the run summary."""
        try:
            r = requests.get(
                MODELS_URL,
                headers={"Authorization": f"Bearer {key}"},
                proxies=self._proxies() if self.proxy else None,
                timeout=HTTP_TIMEOUT,
            )
        except RequestException:
            return []
        if r.status_code != 200:
            return []
        try:
            data = r.json().get("data") or []
        except ValueError:
            return []
        return [m.get("id") for m in data if isinstance(m, dict) and m.get("id")]

    def smoke_test(self, key: str, proxy=None) -> dict:
        """`max_tokens:1` against the free route -- the only usage proof.

        The key itself is minted by `register`; this call says whether the
        account can actually serve the model the whole exercise is about.
        """
        from .common import chat_completion

        return chat_completion(SITE_BASE.rstrip("/") + "/v1", self.free_model,
                               key, proxy or self.proxy)

    def page_leg(self, proxy, timeout_ms: int) -> bool:
        try:
            r = requests.get(
                SIGNUP_URL, proxies=proxy.req_proxies() if proxy else None,
                timeout=timeout_ms / 1000.0,
                headers={"User-Agent": USER_AGENT, "Accept": "text/html"},
                allow_redirects=True,
            )
        except Exception:
            return False
        return r.status_code == 200 and "$ACTION_REF_1" in (r.text or "")

    def register(self, ctx: RegistrationContext) -> Account:
        proxy = ctx.proxy
        display = proxy.display() if proxy else "direct"
        password = ctx.password or self.account_password

        ctx.checkpoint("start")
        ctx.emit("info", step="signup-page", msg="opening signup form",
                 proxy=display)
        mark(1, "signup-page")
        fields = self.open()
        log(ctx.n, "signup-page", None, display, "OK",
            f"action={action_id(fields)[:12]}")

        ctx.checkpoint("precheck")
        ctx.emit("info", step="precheck", msg="checking captcha gate",
                 proxy=display)
        mark(2, "precheck")
        self.precheck()
        log(ctx.n, "precheck", None, display, "OK", "needCaptcha=false")

        ctx.checkpoint("email")
        email = ctx.email or ""
        if not email:
            if ctx.mail is None:
                raise AttemptFailed("no mailbox client and no email supplied")
            email = ctx.mail.create_address(proxy)
            ctx.emit("info", step="email", msg=f"mailbox {email}",
                     email=email, proxy=display)
            log(ctx.n, "email", email, display, "OK")

        last = Outcome("rejected", "no attempt")
        for attempt in range(MAX_EMAIL_RETRIES):
            ctx.checkpoint("email")
            if attempt:
                email = ctx.mail.create_address(proxy)
                ctx.emit("info", step="email", msg=f"retry mailbox {email}",
                         email=email, proxy=display)
                log(ctx.n, "email", email, display, "OK")

            ctx.checkpoint("submit")
            mark(3, "submit")
            ctx.emit("info", step="submit", msg="posting signup form",
                     email=email, proxy=display)
            outcome = self.submit(email, password)

            if outcome.kind == "created":
                ctx.emit("success", step="signup", msg="account created",
                         email=email, proxy=display)
                log(ctx.n, "signup", email, display, "OK", outcome.detail)
                break

            if outcome.kind == "network_blocked":
                ctx.emit("warn", step="signup", msg="network blocked; "
                         "discarding proxy", email=email, proxy=display)
                log(ctx.n, "signup", email, display, "FAIL",
                    f"{outcome.detail} -> new proxy")
                raise NetworkBlocked(outcome.detail)

            last = outcome
            if outcome.kind == "email_taken":
                # The address came from a backend that reuses its bases (temp.tf
                # hands out gmail/outlook/hotmail with a plus-tag, and the site
                # canonicalizes those).  Tell the mailer so the chain can fall
                # through instead of burning attempts on a spent base.
                try:
                    ctx.mail.note_refused(email)
                except Exception:
                    pass
            ctx.emit("warn", step="signup", msg=f"{outcome.kind}: "
                     f"{outcome.detail}; retrying address", email=email,
                     proxy=display)
            log(ctx.n, "signup", email, display, "FAIL",
                f"{outcome.kind} ({outcome.detail}) -> new address")
            self.dump(f"signup_{outcome.kind}")
        else:
            raise AttemptFailed(
                f"{MAX_EMAIL_RETRIES} fresh addresses all refused; "
                f"last={last.kind} ({last.detail})")

        ctx.checkpoint("verify-mail")
        mark(4, "verify-mail")
        ctx.emit("info", step="verify-mail", msg="waiting for verification "
                 "email", email=email, proxy=display)
        link = self.wait_for_verify_link(ctx.mail, email, ctx.n, display,
                                        is_cancelled=ctx.is_cancelled)
        if not link:
            raise AttemptFailed("verify email not received within 5 min")

        ctx.checkpoint("verify-link")
        mark(5, "verify-link")
        ctx.emit("info", step="verify-link", msg="confirming email",
                 email=email, proxy=display)
        self.verify(link)
        log(ctx.n, "verify", email, display, "OK", "dashboard")
        ctx.emit("success", step="verify", msg="email verified",
                 email=email, proxy=display)

        ctx.checkpoint("free-models")
        mark(6, "free-models")
        ctx.emit("info", step="free-models", msg="enabling free models",
                 email=email, proxy=display)
        try:
            if self.enable_free_models():
                log(ctx.n, "free-models", email, display, "OK",
                    "free_models_enabled=true")
                ctx.emit("success", step="free-models",
                         msg="free models enabled", email=email, proxy=display)
            else:
                log(ctx.n, "free-models", email, display, "WARN",
                    "consent POST refused; key may not serve :free routes")
                ctx.emit("warn", step="free-models",
                         msg="free-models toggle refused; continuing",
                         email=email, proxy=display)
        except Exception as e:
            log(ctx.n, "free-models", email, display, "WARN",
                f"{type(e).__name__}: {str(e)[:120]}")
            ctx.emit("warn", step="free-models",
                     msg="free-models toggle errored; continuing",
                     email=email, proxy=display)

        ctx.checkpoint("create-key")
        mark(7, "create-key")
        ctx.emit("info", step="create-key", msg="minting API key",
                 email=email, proxy=display)
        try:
            self.keys()
            label = self.key_label(ctx.n)
            api_key = self.mint_key(label)
            log(ctx.n, "create-key", email, display, "OK", label)
        except (AttemptFailed, SelectorMiss, ProxyDead) as e:
            raise AccountStranded(email, f"{type(e).__name__}: {str(e)[:200]}")

        ctx.checkpoint("key-check")
        mark(8, "key-check")
        state = self.validate_key(api_key, proxy)
        if state == "invalid":
            raise AccountStranded(email, "key rejected by /v1/models")
        if state == "transport_error":
            # A minted key is evidence; a transport failure is not a verdict.
            # Writing the row beats parking a probably-valid account.
            log(ctx.n, "key-check", email, display, "WARN",
                "/v1/models unreachable; keeping minted key")
            ctx.emit("warn", step="key-check", msg="key check unreachable; "
                     "keeping minted key", email=email, proxy=display)
        else:
            log(ctx.n, "key-check", email, display, "OK", "/v1/models 200")
            ctx.emit("success", step="key-check", msg="key validated",
                     email=email, proxy=display)

        ctx.checkpoint("smoke")
        mark(9, "smoke")
        try:
            smoke = self.smoke_test(api_key, proxy)
        except Exception as e:
            smoke = {"ok": False, "detail": f"{type(e).__name__}: {str(e)[:120]}"}
        if smoke.get("ok"):
            log(ctx.n, "smoke", email, display, "OK", self.free_model)
            ctx.emit("success", step="smoke",
                     msg=f"live {self.free_model} completion", email=email,
                     proxy=display)
        else:
            detail = str(smoke.get("detail") or "")[:140]
            log(ctx.n, "smoke", email, display, "WARN",
                f"{self.free_model} not served: {detail}")
            ctx.emit("warn", step="smoke",
                     msg=f"live call not confirmed: {detail}", email=email,
                     proxy=display)

        return Account(
            provider=self.slug, email=email, password=password,
            api_key=api_key, created_at=datetime.now(timezone.utc),
            proxy=display,
        )

    def recover(self, email: str, password: str, label: str, proxy=None) -> str:
        client = TokenHarborProvider(proxy, self.account_password)
        display = proxy.display() if proxy else "direct"
        log_raw(f"RECOVER: signing in {email} via {display}")
        client.signin(email, password)
        try:
            client.enable_free_models()
        except Exception:
            pass
        existing = client.keys()
        log_raw(f"RECOVER: {email} has {len(existing)} key(s); minting {label}")
        api_key = client.mint_key(label)
        state = client.validate_key(api_key, proxy)
        if state == "invalid":
            raise AttemptFailed("minted key rejected by /v1/models")
        log_raw(f"RECOVER: OK {email} -> {label}")
        return api_key

    # ----- chain helpers -----

    def wait_for_verify_link(self, mail, email: str, n: int,
                             proxy_display: str,
                             is_cancelled=None) -> Optional[str]:
        """Poll the inbox until the letter lands, until the deadline, or until
        the operator cancels.

        The wait is the longest step in the chain (up to 5 minutes), so this is
        where a soft stop has to be heard first: the sleep is sliced to 250 ms
        and every slice is a chance to abort.
        """
        deadline = time.monotonic() + POLL_TIMEOUT
        errors = 0

        def stopped() -> bool:
            return bool(is_cancelled and is_cancelled())

        def nap(seconds: float) -> None:
            end = time.monotonic() + seconds
            while True:
                if stopped():
                    raise TaskCancelled("verify-wait")
                left = end - time.monotonic()
                if left <= 0:
                    return
                time.sleep(min(0.25, left))

        while time.monotonic() < deadline:
            if stopped():
                raise TaskCancelled("verify-wait")
            try:
                msgs = mail.get_messages(email, self.proxy,
                                         is_cancelled=is_cancelled)
            except TaskCancelled:
                raise
            except RequestException as e:
                errors += 1
                log(n, "poll", email, proxy_display, "WAIT",
                    f"inbox error {errors}: {str(e)[:80]}")
                nap(POLL_INTERVAL)
                continue
            except Exception as e:
                from ..errors import TempMailError

                if not isinstance(e, TempMailError):
                    raise
                errors += 1
                log(n, "poll", email, proxy_display, "WAIT",
                    f"inbox error {errors}: {str(e)[:80]}")
                nap(POLL_INTERVAL)
                continue
            link = extract_verify_link(msgs)
            if link:
                return link
            log(n, "poll", email, proxy_display, "WAIT",
                f"messages={len(msgs)}")
            nap(POLL_INTERVAL)
        return None


# ============================== MODULE HELPERS ==============================

def validate_key(key: str, proxy=None) -> str:
    """Three-state check against /v1/models.

    valid           200 on either route
    invalid         401/403 on both routes (the key itself is refused)
    transport_error neither route produced a verdict (network, 5xx, timeout)
    """
    headers = {"Authorization": f"Bearer {key}"}
    verdicts = []
    routes = [None]
    if proxy is not None:
        routes.append(proxy.req_proxies())
    for route in routes:
        try:
            r = requests.get(MODELS_URL, headers=headers, timeout=HTTP_TIMEOUT,
                             proxies=route)
        except RequestException:
            verdicts.append("transport_error")
            continue
        if r.status_code == 200:
            return "valid"
        if r.status_code in (401, 403):
            verdicts.append("invalid")
            continue
        verdicts.append("transport_error")
    if "invalid" in verdicts:
        return "invalid"
    return "transport_error"


def register_one(client: TokenHarborProvider, mail, n: int, proxy,
                 email: str = "") -> Tuple[str, Optional[str], str]:
    """Backward-compatible wrapper around `provider.register`."""
    ctx = RegistrationContext(
        email=email, password=client.account_password, proxy=proxy,
        n=n, mail=mail,
    )
    try:
        account = client.register(ctx)
    except NetworkBlocked:
        return ("network_blocked", None, email)
    return ("success", account.api_key, account.email)


def recover_keys(email: str, password: str, label: str,
                 proxy=None) -> str:
    provider = TokenHarborProvider(proxy)
    return provider.recover(email, password, label, proxy)


def wait_for_verify_link(mail, email: str, n: int, proxy_display: str,
                         proxy=None) -> Optional[str]:
    """Compatibility shim used by the archived Selenium module."""
    provider = TokenHarborProvider(proxy)
    return provider.wait_for_verify_link(mail, email, n, proxy_display)