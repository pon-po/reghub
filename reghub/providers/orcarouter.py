# language: Python, file: reghub/providers/orcarouter.py
"""OrcaRouter -- live API, Turnstile-gated fork of new-api.

Live probe 2026-11-21:

    GET  https://api.orcarouter.ai/v1/models                 200, 213 ids
    POST https://api.orcarouter.ai/v1/chat/completions
         bad key                                             401 Invalid API key
    POST https://api.orcarouter.ai/api/user/register         200
         {"message":"Turnstile token is missing","success":false,
          "turnstile_required":true}
    POST https://www.orcarouter.ai/api/user/register          200, same message
    POST https://www.orcarouter.ai/api/user/magic_login       200, same message
    GET  https://www.orcarouter.ai/api/setup                  200 {"root_init":false}

The marketing app and the API host are different backends, but the gate is the
same on both: registration, magic-link login and password login all demand a
Turnstile token that cannot be minted over plain HTTP.  The plugin therefore
validates a hand-made key and names the gate instead of failing obscurely.
"""

from ..errors import RegistrationBlocked
from .base import RegistrationContext
from .common import OpenAIProvider


class OrcaRouterProvider(OpenAIProvider):
    slug = "orcarouter"
    display_name = "OrcaRouter"
    base_url = "https://api.orcarouter.ai/v1"
    site_url = "https://www.orcarouter.ai"
    # Free tier id as the catalog publishes it; a real 401 on the probe.
    model = "deepseek/deepseek-v4.1-flash-free"
    needs_proxy = False
    needs_email = True
    registration_gate = (
        "Cloudflare Turnstile (site key 0x4AAAAAAC-1NguHh8Yx0bZZ); "
        "POST /api/user/register answers 200 turnstile_required:true, and "
        "/api/user/login plus /api/user/magic_login answer the same")
    registration_remedy = (
        "register at https://www.orcarouter.ai in a browser, then paste the key "
        "with `python tools/provider_keys.py add --provider=orcarouter "
        "--key=...`; every login route is gated, so recover cannot sign in")
    config_schema = {
        "type": "object",
        "properties": {
            "base_url": {"type": "string", "title": "Base URL",
                         "default": "https://api.orcarouter.ai/v1"},
            "model": {"type": "string", "title": "Model",
                      "default": "deepseek/deepseek-v4.1-flash-free"},
        },
    }

    def register(self, ctx: RegistrationContext):
        raise RegistrationBlocked(
            self.slug, self.registration_gate, self.registration_remedy)