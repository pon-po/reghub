# language: Python, file: reghub/providers/cheapllm.py
"""cheapllm.shop -- JSON signup, one key per account.

The signup endpoint is public and plain:

    POST /api/signup  {"email", "password", "website", "consent"}
    -> 200 {"key": ...} + session cookie

`website` is a honeypot and must stay empty; `consent` is the terms checkbox.
The server refuses known disposable domains itself (`http 400 "Temporary email
address detected"`).  That is the provider's anti-abuse rule, so the plugin
does not try to outsmart it: without a real inbox it raises
`RegistrationBlocked` before the request instead of burning a mailbox.
"""

from typing import Optional

from requests.exceptions import RequestException

from ..config import HTTP_SUBMIT_TIMEOUT
from ..errors import AttemptFailed, ProxyDead, RegistrationBlocked
from .base import Account, RegistrationContext
from .common import (
    OpenAIProvider, error_text, json_body, looks_disposable, proxies_for,
    random_password,
)


class CheapLLMProvider(OpenAIProvider):
    slug = "cheapllm"
    display_name = "cheapllm.shop"
    base_url = "https://cheapllm.shop/v1"
    # The signup API is not under /v1: the site root serves it.
    site_url = "https://cheapllm.shop"
    model = "deepseek-v4.1-flash-1017"
    needs_proxy = True
    needs_email = True
    # The site rejects every disposable domain this project owns, but accepts a
    # Gmail alias: temp.tf hands out `first.last+tag@gmail.com`, dots and all.
    mail_backends = ("temp.tf:gmail",)
    # The key is usable at signup, then the site mails a confirmation link.
    verify_pattern = r"https://cheapllm\.shop/verify\?token=[A-Za-z0-9_\-]+"
    registration_gate = ""
    # The advertised model names do not answer: they return plausible text with
    # no backing weights, and the prompts sent to them are likely kept.  The
    # catalog says so out loud instead of letting a key look trustworthy.
    warning_code = "prompt-harvest"
    config_schema = {
        "type": "object",
        "properties": {
            "base_url": {"type": "string", "title": "Base URL",
                         "default": "https://cheapllm.shop/v1"},
            "model": {"type": "string", "title": "Model",
                      "default": "deepseek-v4.1-flash-1017"},
            "confirmed": {"type": "boolean", "title": "Confirmed",
                          "default": False,
                          "description": "Operator confirms the signup form "
                                         "still matches this contract"},
        },
    }

    # ----- signup ---------------------------------------------------------

    def register(self, ctx: RegistrationContext) -> Account:
        ctx.checkpoint("signup")
        email = ctx.email or ""
        if not email:
            # The chain is pinned to temp.tf/gmail for this provider, because
            # every disposable domain the project owns is on the site's
            # blocklist and a Gmail alias is not.
            if ctx.mail is None:
                raise RegistrationBlocked(
                    self.slug, "no mailbox to sign up with",
                    "run through the engine with a mail client, or pass "
                    "ctx.email from a real inbox")
            email = ctx.mail.create_address(ctx.proxy)
            ctx.emit("info", step="mail", msg="mailbox created", email=email)
        if looks_disposable(email):
            raise RegistrationBlocked(
                self.slug,
                f"fast-fail: {email.rsplit('@', 1)[-1]} is a disposable domain",
                "use a real inbox; the server rejects these with http 400")

        password = ctx.password or random_password()
        # Pending recovery needs the exact password, and the engine reads the
        # instance attribute, not the local.
        self.account_password = password

        session = self._session()
        ctx.emit("info", step="signup", msg="posting /api/signup",
                 email=email, proxy=ctx.proxy.display() if ctx.proxy else "direct")
        try:
            response = session.post(
                self.site_url + "/api/signup",
                json={"email": email, "password": password,
                      "website": "", "consent": True},
                timeout=HTTP_SUBMIT_TIMEOUT,
                proxies=proxies_for(ctx.proxy),
            )
        except RequestException as e:
            raise ProxyDead(f"{type(e).__name__}: {str(e)[:140]}")

        body = json_body(response)
        detail = error_text(body, response)
        lowered = detail.lower()

        if response.status_code == 400 and "temporary email" in lowered:
            raise RegistrationBlocked(
                self.slug,
                "the server rejected the mailbox as disposable",
                "use a real inbox; do not rotate temp-mail domains around it")
        if response.status_code == 409 or "already an account" in lowered \
                or "already registered" in lowered:
            raise AttemptFailed(f"email already registered: {detail}")
        if response.status_code not in (200, 201):
            raise AttemptFailed(
                f"POST /api/signup -> http {response.status_code}: {detail}")

        key = self._extract_key(body)
        if not key:
            from ..errors import AccountStranded
            raise AccountStranded(
                email, "signup accepted but the response carried no key")

        ctx.checkpoint("verify")
        # Signup hands back a working key, but the account is only whole once
        # the mailed confirmation link is opened.  Do it before reporting, so
        # the key that leaves here is the key that stays alive.
        if ctx.mail is not None:
            link = self.wait_for_verify_link(ctx, email)
            if link:
                status = self.open_verify_link(link, ctx.proxy)
                ctx.emit("info", step="verify",
                         msg=f"confirmation link -> http {status}", email=email)
            else:
                ctx.emit("warn", step="verify",
                         msg="no confirmation mail; key kept unverified",
                         email=email)

        ctx.checkpoint("key-check")
        state = self.validate_key(key, ctx.proxy)
        if state == "invalid":
            raise AttemptFailed("signup returned a key the chat endpoint refuses")
        if state == "transport_error":
            ctx.emit("warn", step="key-check", msg="key check unreachable; "
                     "keeping the minted key", email=email)
        else:
            ctx.emit("success", step="key-check", msg="key validated",
                     email=email)

        return Account(provider=self.slug, email=email, password=password,
                       api_key=key, created_at=self._now(),
                       proxy=ctx.proxy.display() if ctx.proxy else "direct")

    # ----- helpers --------------------------------------------------------

    @staticmethod
    def _extract_key(body) -> Optional[str]:
        if not isinstance(body, dict):
            return None
        key = body.get("key") or body.get("api_key") or body.get("plaintext")
        if isinstance(key, dict):
            key = key.get("key") or key.get("plaintext")
        if isinstance(key, str) and key.strip():
            return key.strip()
        return None

    @staticmethod
    def _now():
        from datetime import datetime, timezone
        return datetime.now(timezone.utc)