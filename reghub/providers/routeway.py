# language: Python, file: reghub/providers/routeway.py
"""Routeway -- the API is open, every operator route is behind Cloudflare.

Live probe 2026-11-21:

    GET  https://api.routeway.ai/                     200 {"..."} bare JSON
    GET  https://api.routeway.ai/v1/models            200, 599 kB, 284 ids
    POST https://api.routeway.ai/v1/chat/completions
         bad key                                      401 invalid_api_key
    GET  https://api.routeway.ai/api/status           403 "Attention Required!"
    GET  https://routeway.ai/                         403 "Just a moment..."
    GET  https://routeway.ai/signup                   403 "Just a moment..."

The split is exact: `/v1/*` answers normally, everything else is intercepted
before the application sees it.  There is no host to fall back on -- `console.`,
`app.` and `dash.routeway.ai` do not resolve -- so the browser is the only way
into an account.  `validate_key`, `smoke_test` and `list_models` work fully.
"""

from ..errors import RegistrationBlocked
from .base import RegistrationContext
from .common import OpenAIProvider


class RoutewayProvider(OpenAIProvider):
    slug = "routeway"
    display_name = "Routeway"
    base_url = "https://api.routeway.ai/v1"
    site_url = "https://routeway.ai"
    model = "deepseek-v4.1-flash:free"
    needs_proxy = False
    needs_email = True
    registration_gate = (
        "Cloudflare managed challenge and WAF on every non-/v1 path: "
        "routeway.ai and routeway.ai/signup answer 403 'Just a moment...', "
        "api.routeway.ai/api/* answers 403 'Attention Required!'")
    registration_remedy = (
        "register at https://routeway.ai in a browser, then paste the key with "
        "`python tools/provider_keys.py add --provider=routeway --key=...`; "
        "the API host is open, the operator surface is not")
    config_schema = {
        "type": "object",
        "properties": {
            "base_url": {"type": "string", "title": "Base URL",
                         "default": "https://api.routeway.ai/v1"},
            "model": {"type": "string", "title": "Model",
                      "default": "deepseek-v4.1-flash:free"},
        },
    }

    def register(self, ctx: RegistrationContext):
        raise RegistrationBlocked(
            self.slug, self.registration_gate, self.registration_remedy)