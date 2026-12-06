# language: Python, file: reghub/provider_const.py
"""Provider-owned constants for the TokenHarbor wire contract.

This module exists so the provider layer owns its URLs, hint strings,
verification regex and account password instead of `config.py`.  `config.py`
re-exports the old names for backward compatibility because the archived
`legacy_selenium.py` module still imports them and must not be touched.
"""

import os
import re

# --- site -----------------------------------------------------------------
SITE_BASE        = "https://tokenharbor.ai"
SIGNUP_URL       = SITE_BASE + "/signup"              # 307 -> /login?mode=signup
LOGIN_URL        = SITE_BASE + "/login"               # sign-in form, SSR
SIGNUP_POST_URL  = SITE_BASE + "/login?mode=signup"   # form action is "" here
PRECHECK_URL     = SITE_BASE + "/api/auth/signup-precheck"
KEYS_URL         = SITE_BASE + "/api/keys"            # GET list, POST mint
MODELS_URL       = SITE_BASE + "/v1/models"           # key validation
DASHBOARD_URL    = SITE_BASE + "/dashboard"
API_KEYS_PAGE    = SITE_BASE + "/dashboard/api-keys"
PRIVACY_URL      = SITE_BASE + "/api/me/privacy"       # GET state, POST consent
FREE_TIER_URL    = SITE_BASE + "/api/me/free-tier"     # GET model labels

TIMEZONE = "Europe/Berlin"

# The account password is provider config now: TOKENHARBOR_PASSWORD in .env,
# or `account_password` in the provider's config entry.  No tracked default --
# fill TOKENHARBOR_PASSWORD in your local .env before running the registrar.
ACCOUNT_PASSWORD = os.environ.get("TOKENHARBOR_PASSWORD", "")

# --- outcome hints --------------------------------------------------------
EMAIL_TAKEN_HINT = "this email is already on board"
THROWAWAY_HINT = "not a throwaway address"

# The server action answers a signup that arrives without a live precheck
# token with a code-less "Too many sign-ups from this network." -- and the
# site's own JS reads exactly that string as "fetch a fresh token for this
# fingerprint and submit once more".  It is the token gate, not a network cap:
# sending the token from `/api/auth/signup-precheck?fp=` turns the same exit
# into a real verdict.  Only `account_cap` (which carries a code) is the cap.
PRECHECK_RETRY_HINT = "too many sign-ups from this network"
ACCOUNT_CAP_HINT = "account_cap"

NETWORK_BLOCK_HINTS = (
    "another account from this network",
    "too many sign-ups from this network",
    "too many signups from this network",
    "not supported for new accounts",
    "not supported for token harbor accounts",
)
ACCOUNT_CAP_MARKERS = ("account_cap", "account-cap-oauth")
CAPTCHA_TEXT_HINT = "quick human check"
CAPTCHA_MARKERS = ("cf-turnstile-response", "challenges.cloudflare.com")
SIGNUPS_PAUSED_HINT = "new sign-ups are paused"
VERCEL_CHECKPOINT_HINT = "vercel security checkpoint"
CLOUDFLARE_CHALLENGE_HINT = "just a moment"

VERIFY_LINK_RE = re.compile(
    r"https://tokenharbor\.ai/verify-email\?token=[\w.\-%]+")