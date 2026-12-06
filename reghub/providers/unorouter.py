# language: Python, file: reghub/providers/unorouter.py
"""UnoRouter -- live API, Turnstile-gated fork of new-api.

Live probe 2026-11-21:

    GET  https://api.unorouter.com/v1/models                200, 282 ids
    POST https://api.unorouter.com/v1/chat/completions
         bad key                                            401 Invalid token
    GET  https://api.unorouter.com/api/status               200
         {"turnstile_check":true,"turnstile_site_key":"0x4AAAAAACuPK5b5SmOxRGAW",
          "email_verification":true}
    POST https://api.unorouter.com/api/user/register        200
         {"message":"Turnstile token is empty","success":false}
    POST https://api.unorouter.com/api/user/login           200, same message
    GET  https://api.unorouter.com/api/token/?p=1&size=10   403 Cloudflare page

Two details matter to anyone reading this file later: the fork answers a
refused write with **http 200** and `success:false`, and the token route sits
behind a Cloudflare interstitial for anonymous callers, so neither can be
detected by status code alone.

Registration *and* login are Turnstile-gated server-side, so there is no
recovery path either: an account is made in a browser and the key is pasted.
"""

from ..errors import RegistrationBlocked
from .base import RegistrationContext
from .common import OpenAIProvider


class UnoRouterProvider(OpenAIProvider):
    slug = "unorouter"
    display_name = "UnoRouter"
    base_url = "https://api.unorouter.com/v1"
    status_url = "https://api.unorouter.com/api/status"
    # `deepseek-v4-flash:free` answers the max_tokens:1 probe with a real 401,
    # which makes it a usable key oracle as well as the cheapest free route.
    model = "deepseek-v4-flash:free"
    needs_proxy = False
    needs_email = True
    registration_gate = (
        "Cloudflare Turnstile, turnstile_check=true on /api/status (site key "
        "0x4AAAAAACuPK5b5SmOxRGAW); POST /api/user/register and "
        "/api/user/login both answer success:false, 'Turnstile token is empty'")
    registration_remedy = (
        "register at https://unorouter.com/register in a browser (email, "
        "GitHub or Discord), then paste the key with "
        "`python tools/provider_keys.py add --provider=unorouter --key=...`; "
        "login is gated the same way, so recover cannot sign in")
    config_schema = {
        "type": "object",
        "properties": {
            "base_url": {"type": "string", "title": "Base URL",
                         "default": "https://api.unorouter.com/v1"},
            "model": {"type": "string", "title": "Model",
                      "default": "deepseek-v4-flash:free"},
        },
    }

    def register(self, ctx: RegistrationContext):
        raise RegistrationBlocked(
            self.slug, self.registration_gate, self.registration_remedy)