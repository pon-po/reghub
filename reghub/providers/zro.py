# language: Python, file: reghub/providers/zro.py
"""Zro (MoonMath.ai) -- Clerk auth, key-authenticated catalog.

Live probe 2026-11-21:

    GET  https://zro.moonmath.ai/v1/models               401 "No api key passed in"
    POST https://zro.moonmath.ai/v1/chat/completions
         bad key                                         401 token_not_found_in_db
    GET  https://zro.moonmath.ai/pricing                 200, lists
         deepseek-v4.1-flash, glm-5.3, gemini-4-*
    GET  https://clerk.zro.moonmath.ai/v1/environment     200, no auth
         sign_up: {captcha_enabled:true, captcha_widget_type:"smart",
                   progressive:true}
         captcha_provider: turnstile, key 0x4AAAAAAAWXJGBD7bONzLBd
         password: off, first_factors: email_code, google_one_tap,
                   oauth_github, oauth_google, ticket
    POST https://clerk.zro.moonmath.ai/v1/client/sign_ups
         400 {"code":"captcha_missing_token"}

`/v1/models` refuses anonymous callers, so it is a real key oracle here -- the
one place in this project where a 200 on the catalog is a verdict rather than a
reachability fact.  That is what makes an audited key check possible without
guessing which of the free models the key can call.

Signup is Clerk's: the password is off entirely, an email code is the first
factor, and `sign_up` carries a captcha that Clerk answers per attempt
(`progressive`).  Sign-*in* is not gated -- a wrong address returns
`form_identifier_not_found` -- but the key lives in the signed-in app at
`/api-keys`, which the console serves, so minting a key still needs a session
the API surface does not expose.  Registration is a browser step; the plugin
owns the check.
"""

from ..errors import RegistrationBlocked
from .base import RegistrationContext
from .common import OpenAIProvider


class ZroProvider(OpenAIProvider):
    slug = "zro"
    display_name = "Zro (MoonMath)"
    base_url = "https://zro.moonmath.ai/v1"
    models_require_key = True
    # Listed on the site's own pricing page; `probe_model` prefers it when the
    # key's catalog offers it and falls back to the catalog's first id.
    model = "deepseek-v4.1-flash"
    needs_proxy = False
    needs_email = True
    registration_gate = (
        "Clerk captcha (Cloudflare Turnstile, key 0x4AAAAAAAWXJGBD7bONzLBd) on "
        "POST /v1/client/sign_ups: 400 captcha_missing_token; password auth is "
        "off, so the email code is the first factor")
    registration_remedy = (
        "sign up at https://accounts.zro.moonmath.ai/sign-up with an email "
        "code, create a key at https://zro.moonmath.ai/api-keys, then paste it "
        "with `python tools/provider_keys.py add --provider=zro --key=...`")
    config_schema = {
        "type": "object",
        "properties": {
            "base_url": {"type": "string", "title": "Base URL",
                         "default": "https://zro.moonmath.ai/v1"},
            "model": {"type": "string", "title": "Model",
                      "default": "deepseek-v4.1-flash"},
        },
    }

    def register(self, ctx: RegistrationContext):
        raise RegistrationBlocked(
            self.slug, self.registration_gate, self.registration_remedy)