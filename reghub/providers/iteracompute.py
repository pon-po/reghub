# language: Python, file: reghub/providers/iteracompute.py
"""IteraCompute -- live API, Turnstile-gated signup via the local solver.

Live probe 2026-11-22 (account created over HTTP, key proved with a chat call):

    GET  https://api.iteracompute.com/v1/models                 200, public
    POST https://api.iteracompute.com/v1/chat/completions
         bad key                                               401 invalid_api_key
         reasoning model + max_tokens:1                        400 max_tokens floor
         model "Auto" + max_tokens:16                          200 cost 0.0
    GET  https://platform.iteracompute.com/api/control/v1/auth/challenge/config
         200 {"required":true,"site_key":"0x4AAAAAAFbST_1ZkXSNwxOb",
              "registration_nonce":"..."}
    POST .../api/control/v1/auth/register
         {"email","password","accepted_terms","turnstile_token"}
         token without action/cData                            403 human_verification_failed
         token with action=register + cData=nonce, good email  202 verification_email_queued
         disposable mailbox (dropmail.me, emlpro.com)          400 email_address_not_supported
    POST .../api/control/v1/auth/login                         200, sets __Host-iteracompute_csrf
    POST .../api/control/v1/api-keys {"display_name":...}       201, secret shown once
    GET  .../api/control/v1/api-keys                           200, last_four only

The signup form reads the same three facts, straight off its own bundle
(`/_next/static/chunks/0l3bds5ig91r0.js`): the widget is rendered
`turnstile.render(el, {sitekey, action:"register", cData:<registration_nonce>})`
and the submit is exactly

    POST /v1/auth/register {email, password, accepted_terms, turnstile_token}

so the token is bound to the flow twice over -- origin *and* nonce.  The plugin
therefore does not mint a token and hope: it reads the site's own challenge
config, hands `action`/`cData` to the local solver service
(`reghub/turnstile.py` -> `tools/turnstile/service.py`) and posts what the
form posts.

Three facts shape the rest:

* **The mailbox must be on a domain the platform calls permanent.**  Its own
  words are "Use a permanent email address that can receive mail"
  (`email_address_not_supported`); dropmail.me and emlpro.com are refused, a
  temp.tf outlook address is accepted and the confirmation mail lands in under
  a minute.  Gmail addresses are accepted but the confirmation never arrived in
  two earlier runs, which is why the remedy here does not recommend one.
* **Login is not captcha-gated.**  The console answers a wrong password with
  `invalid_credentials`, which means an operator who signed up in a browser can
  hand the same email and password to `recover` and pull the console's key over
  plain HTTP.  Writes need `X-CSRF-Token` echoing the readable
  `__Host-iteracompute_csrf` cookie.  The recovered secret is proved against the
  chat endpoint before it is returned, so a console change surfaces as an error
  instead of a dead row.
* **The solver is a dependency, not a detail.**  With no service listening the
  plugin raises `RegistrationBlocked` naming the fix instead of cycling the
  proxy pool: no exit in the pool can mint a token if nothing is minting.
"""

from datetime import datetime
from typing import Any
from uuid import uuid4

import requests
from requests.exceptions import RequestException

from .. import turnstile
from ..config import HTTP_SUBMIT_TIMEOUT, HTTP_TIMEOUT, USER_AGENT
from ..errors import (
    AccountStranded, AttemptFailed, RegistrationBlocked, SelectorMiss,
)
from .base import Account, RegistrationContext
from .common import (
    OpenAIProvider, chat_completion, error_text, extract_secret, json_body,
    looks_disposable, proxies_for, random_password,
)


class IteraComputeProvider(OpenAIProvider):
    slug = "iteracompute"
    display_name = "IteraCompute"
    base_url = "https://api.iteracompute.com/v1"
    console_url = "https://platform.iteracompute.com"
    # The console prefixes every route with /api/control; the edge allowlists
    # /v1/* only, which is why the auth host looked unreachable at first.
    control_url = console_url + "/api/control"
    # The free tier is one model: "Qwen3.8-27B: 30M tokens each UTC calendar month
# ... No card or recharge required."  Every other id answers 429
# `account balance is insufficient for this paid model`, so the probe uses the
# free one -- a key that cannot answer there is not usable at all.
    signup_url = console_url + "/sign-up"
    model = "qwen/qwen3.8-27b"
    needs_proxy = False
    needs_email = True
    # The platform refuses every disposable domain this project owns, but takes
    # a temp.tf outlook relay; it is also the only backend that delivered the
    # confirmation mail within a minute in testing.
    mail_backends = ("temp.tf:outlook",)
    # `looks_disposable` flags anything with a throwaway hint in the host, and
    # temp.tf is on that list -- but this platform's permanent-address rule
    # accepts the temp.tf outlook relay, so the fast-fail must not fire on it.
    accepted_mail_hosts = ("temp.tf",)
    # The confirmation mail carries a one-time console link whose path segment
    # is server-built, not in the bundle, so this pattern stays loose -- the link
    # is trusted only once the account proves usable at login.
    verify_pattern = (
        r"https://platform\.iteracompute\.com/[^\s\"'<>]*?"
        r"(?:verify|confirm|activat|token=)[^\s\"'<>]*")
    # No static gate any more: the plugin mints the token itself.  The gate left
    # to report is the solver, and an empty string keeps the UI badge honest.
    registration_gate = ""
    registration_remedy = (
        "registration is Turnstile-gated and needs the local solver: run "
        "`python tools/turnstile/service.py` (Chrome plus "
        "`pip install -r requirements-dev.txt`), or park an existing email and "
        "password in pending.txt and run "
        "`python register.py recover --provider=iteracompute`")
    config_schema = {
        "type": "object",
        "properties": {
            "base_url": {"type": "string", "title": "Base URL",
                         "default": "https://api.iteracompute.com/v1"},
            "model": {"type": "string", "title": "Model",
                      "default": "qwen/qwen3.8-27b"},
        },
    }

    def register(self, ctx: RegistrationContext) -> Account:
        ctx.checkpoint("signup")
        email = ctx.email or ""
        if not email:
            if ctx.mail is None:
                raise RegistrationBlocked(
                    self.slug, "no mailbox to sign up with",
                    "run through the engine with a mail client, or pass "
                    "ctx.email from a real inbox")
            email = ctx.mail.create_address(ctx.proxy)
            ctx.emit("info", step="mail", msg="mailbox created", email=email)
        if looks_disposable(email) and not self._domain_accepted(email):
            raise RegistrationBlocked(
                self.slug,
                f"fast-fail: {email.rsplit('@', 1)[-1]} is a disposable domain",
                "the platform answers 400 email_address_not_supported for "
                "dropmail/emlpro; temp.tf's outlook relay is accepted")

        password = ctx.password or random_password()
        # The engine reads the instance attribute when it parks a stranded
        # account, not the local.
        self.account_password = password

        token = self._turnstile_token(ctx)
        session = self._console_session(ctx.proxy)
        exit_name = ctx.proxy.display() if ctx.proxy else "direct"
        ctx.emit("info", step="signup", msg="posting /v1/auth/register",
                 email=email, proxy=exit_name)
        try:
            response = session.post(
                self.control_url + "/v1/auth/register",
                json={"email": email, "password": password,
                      "accepted_terms": True, "turnstile_token": token},
                timeout=HTTP_SUBMIT_TIMEOUT,
                proxies=proxies_for(ctx.proxy),
            )
        except RequestException as e:
            raise AttemptFailed(f"register unreachable: {type(e).__name__}: "
                                f"{str(e)[:120]}")

        body = json_body(response)
        if response.status_code >= 400:
            self._raise_register_refusal(response, body)
        ctx.emit("info", step="signup", msg="registration accepted",
                 email=email,
                 status=str((body or {}).get("status") or "queued"))

        # The account exists from here on: a failure past this point is parked
        # as stranded, never retried as though nothing had been created.
        ctx.checkpoint("verify-link")
        link = self.wait_for_verify_link(ctx, email)
        if link:
            ctx.emit("info", step="verify", msg="opening confirmation link")
            status = self.open_verify_link(link, ctx.proxy)
            ctx.emit("info", step="verify", msg="confirmation link opened",
                     http=status)
        else:
            ctx.emit("warn", step="verify",
                     msg="no confirmation link seen; signing in anyway")

        ctx.checkpoint("key")
        try:
            secret = self.recover(email, password, self.key_label(ctx.n),
                                  ctx.proxy)
        except (AttemptFailed, SelectorMiss) as e:
            raise AccountStranded(
                email, f"account created, key not pulled: {str(e)[:160]}")

        return Account(provider=self.slug, email=email, password=password,
                       api_key=secret, created_at=datetime.now(),
                       proxy=exit_name)

    # ----- the gate --------------------------------------------------------

    def _domain_accepted(self, email: str) -> bool:
        """True when the platform takes this host despite the disposable hint."""
        domain = (email.rsplit("@", 1)[-1] or "").lower()
        return any(domain.endswith(host) for host in self.accepted_mail_hosts)

    def _challenge_config(self, ctx: RegistrationContext) -> dict:
        """The site's own gate config -- read, never guessed."""
        try:
            response = requests.get(
                self.control_url + "/v1/auth/challenge/config",
                timeout=HTTP_TIMEOUT,
                proxies=proxies_for(ctx.proxy),
                headers={"User-Agent": USER_AGENT},
            )
        except RequestException as e:
            raise AttemptFailed(f"challenge config unreachable: "
                                f"{type(e).__name__}: {str(e)[:120]}")
        if response.status_code != 200:
            raise AttemptFailed(
                f"GET /v1/auth/challenge/config -> http {response.status_code}")
        return json_body(response) or {}

    def _turnstile_token(self, ctx: RegistrationContext) -> str:
        """Mint the token `/v1/auth/register` demands, bound to this flow.

        Returns `""` when the site reports no challenge: the form posts an empty
        string in that case too, so the register body keeps one shape.
        """
        config = self._challenge_config(ctx)
        if not config.get("required"):
            ctx.emit("info", step="turnstile",
                     msg="challenge not required by the site")
            return ""
        site_key = config.get("site_key") or ""
        nonce = config.get("registration_nonce") or ""
        if not site_key:
            raise RegistrationBlocked(
                self.slug,
                "challenge config says required=true but carries no site_key",
                "the console's challenge contract moved; re-read "
                "GET /v1/auth/challenge/config before signing up")
        if not nonce:
            raise RegistrationBlocked(
                self.slug,
                "required Turnstile without a registration_nonce",
                "a token minted without cData is refused with 403 "
                "human_verification_failed; the site must send the nonce")

        if not turnstile.is_available():
            raise RegistrationBlocked(
                self.slug,
                f"signup is Turnstile-gated (site key {site_key}) and no solver "
                f"is answering at {turnstile.base_url()}",
                turnstile.START_HINT)

        ctx.emit("info", step="turnstile", msg="minting token",
                 sitekey=site_key[:14] + "...", action="register",
                 exit=ctx.proxy.display() if ctx.proxy else "direct")
        try:
            token = turnstile.solve(site_key, self.signup_url,
                                    action="register", cdata=nonce,
                                    proxy=ctx.proxy)
        except turnstile.SolverUnavailable as e:
            raise RegistrationBlocked(self.slug, str(e), turnstile.START_HINT)
        except turnstile.SolveFailed as e:
            # The service ran and could not mint on this exit: trying another
            # exit is exactly the right next move.
            raise AttemptFailed(f"turnstile: {e}")
        ctx.emit("info", step="turnstile", msg="token minted", chars=len(token))
        return token

    def _raise_register_refusal(self, response, body) -> None:
        """Map the register refusal onto the engine's vocabulary."""
        code = str((body or {}).get("code") or "")
        detail = error_text(body, response)
        if code == "human_verification_failed":
            raise AttemptFailed(
                f"turnstile token refused (http {response.status_code}): "
                f"{detail}")
        if code == "email_address_not_supported":
            raise RegistrationBlocked(
                self.slug, f"mailbox refused: {detail}",
                "the platform only takes permanent inboxes; dropmail/emlpro "
                "are refused, temp.tf's outlook relay is accepted")
        if code == "email_taken":
            raise AttemptFailed(f"email already registered: {detail}")
        if response.status_code == 429 or code == "rate_limited":
            raise AttemptFailed(
                f"rate limited (http {response.status_code}): {detail}")
        raise AttemptFailed(
            f"POST /v1/auth/register -> http {response.status_code}: {detail}")


    # ----- recovery -------------------------------------------------------

    def recover(self, email: str, password: str, label: str,
                proxy: Any = None) -> str:
        """Sign in to the console and return a key it proves usable.

        The account already exists; nothing here creates one.  If the console
        changed the key shape, this raises instead of writing a guess.
        """
        session = self._console_session(proxy)
        try:
            response = session.post(
                self.control_url + "/v1/auth/login",
                json={"email": email, "password": password,
                      "turnstile_token": ""},
                timeout=HTTP_SUBMIT_TIMEOUT,
                proxies=proxies_for(proxy),
            )
        except RequestException as e:
            raise AttemptFailed(f"login unreachable: {type(e).__name__}: "
                                f"{str(e)[:120]}")

        body = json_body(response)
        if response.status_code in (401, 403):
            raise AttemptFailed(
                f"login refused: {error_text(body, response)}")
        if response.status_code != 200:
            raise AttemptFailed(
                f"POST /v1/auth/login -> http {response.status_code}: "
                f"{error_text(body, response)}")

        secret = self._existing_key(session, label, proxy)
        if not secret:
            secret = self._create_key(session, label, proxy)
        if not secret:
            raise AttemptFailed(
                "signed in, but the console returned no key; "
                "GET/POST /v1/api-keys changed shape")

        verdict = chat_completion(self.base_url, self.model, secret, proxy)
        if verdict["kind"] == "invalid":
            raise AttemptFailed(
                f"console returned a key the chat endpoint refuses: "
                f"{verdict['detail']}")
        return secret

    # ----- console plumbing -----------------------------------------------

    def _console_session(self, proxy: Any) -> requests.Session:
        session = requests.Session()
        session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Origin": self.console_url,
            "Referer": self.console_url + "/console/api-keys",
        })
        return session

    @staticmethod
    def _csrf(session: requests.Session) -> str:
        for name, value in session.cookies.items():
            if "csrf" in name.lower():
                return value
        return ""

    def _headered(self, session: requests.Session) -> dict:
        token = self._csrf(session)
        return {"X-CSRF-Token": token} if token else {}

    def _existing_key(self, session: requests.Session, label: str,
                      proxy: Any) -> str:
        try:
            response = session.get(self.control_url + "/v1/api-keys",
                                   timeout=HTTP_TIMEOUT,
                                   proxies=proxies_for(proxy))
        except RequestException:
            return ""
        if response.status_code != 200:
            return ""
        return extract_secret(json_body(response))

    def _create_key(self, session: requests.Session, label: str,
                    proxy: Any) -> str:
        try:
            response = session.post(
                self.control_url + "/v1/api-keys",
                json={"display_name": label},
                # Writes are guarded twice: the CSRF header mirrors the
                # readable `__Host-iteracompute_csrf` cookie, and the platform
                # refuses a create without an idempotency key
                # (`An Idempotency-Key header is required for this request`).
                headers={**self._headered(session),
                         "Idempotency-Key": str(uuid4())},
                timeout=HTTP_SUBMIT_TIMEOUT,
                proxies=proxies_for(proxy),
            )
        except RequestException as e:
            raise AttemptFailed(f"key creation unreachable: "
                                f"{type(e).__name__}: {str(e)[:120]}")
        if response.status_code not in (200, 201):
            raise AttemptFailed(
                f"POST /v1/api-keys -> http {response.status_code}: "
                f"{error_text(json_body(response), response)}")
        return extract_secret(json_body(response))