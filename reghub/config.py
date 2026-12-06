# language: Python, file: reghub/config.py
"""Shared runtime configuration: paths, timeouts, limits and secrets.

Provider-specific URLs, hint strings, the verification regex and the account
password live in `provider_const.py` and are re-exported here only because the
archived `legacy_selenium.py` module imports the old names and must not change.

Secrets are read from the environment / a local `.env` file.  Nothing secret is
hard-coded in this module any more.
"""

import os
import pathlib

# --- dotenv ---------------------------------------------------------------
# Tiny parser instead of python-dotenv: one dependency less, and the file is a
# flat KEY=VALUE list by contract.  Repo-root `.env` wins over cwd `.env`.
_ROOT = pathlib.Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    for candidate in (_ROOT / ".env", pathlib.Path.cwd() / ".env"):
        try:
            if not candidate.exists():
                continue
            for raw in candidate.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                # Real environment variables always win over the file.
                os.environ.setdefault(key, value)
        except OSError:
            continue


_load_dotenv()

# --- provider compatibility re-exports -----------------------------------
# Owned by the provider now; kept here for legacy_selenium.py and old imports.
from .provider_const import (  # noqa: E402,F401
    ACCOUNT_CAP_MARKERS, ACCOUNT_PASSWORD, CAPTCHA_MARKERS, CAPTCHA_TEXT_HINT,
    CLOUDFLARE_CHALLENGE_HINT, EMAIL_TAKEN_HINT, KEYS_URL, LOGIN_URL,
    MODELS_URL, NETWORK_BLOCK_HINTS, PRECHECK_URL, SIGNUPS_PAUSED_HINT,
    SIGNUP_POST_URL, SIGNUP_URL, SITE_BASE, THROWAWAY_HINT, TIMEZONE,
    VERCEL_CHECKPOINT_HINT, VERIFY_LINK_RE,
)

# --- HTTP -----------------------------------------------------------------
HTTP_TIMEOUT        = 20     # any single request on the chain
HTTP_SUBMIT_TIMEOUT = 40     # the signup action: it hashes a password
HTTP_GET_RETRIES    = 2      # idempotent GET retries before ProxyDead

# --- files ----------------------------------------------------------------
PROXY_FILE          = "valid_socks5.txt"
GOOD_PROXY_FILE     = "good_proxies.txt"
PROXY_CACHE_FILE    = "proxies_cdn.txt"
USED_PROXY_FILE     = "used_proxies.txt"
PROXY_HEALTH_FILE   = "proxy_health.db"
OUTPUT_FILE         = "output.txt"
# Email and password are not part of the account record any more.  The rows
# file keeps only `id|key`; the secrets live here as `scope|id|email|password`,
# where scope is `tokenharbor` or a provider slug.
CREDENTIALS_FILE    = "credentials.txt"
# Provider plugins that are not TokenHarbor keep their accounts apart: the
# frozen `id|key` contract in output.txt must not gain a provider's rows.
PROVIDERS_OUTPUT_FILE  = "output_providers.txt"
PROVIDERS_COUNTER_FILE = "output_providers.counter"
PENDING_FILE        = "pending.txt"
# Highest account number ever assigned.  Gaps (an account whose key step died)
# still advance this, so `key_api_N` is never minted twice.
OUTPUT_COUNTER_FILE = "output_counter.txt"
TG_DELIVERY_FILE    = "tg_delivery.json"
LOG_DIR             = "logs"

# --- account rows ---------------------------------------------------------
# What a committed account looks like inside those files.  Empty means "the
# provider's own default shape" (see `providers/base.py`).  The panel overwrites
# these three at worker start from `[output]` in config.toml; the CLI can pin
# them straight from the environment.
OUTPUT_ROW_FORMAT      = os.environ.get("TOKENHARBOR_OUTPUT_FORMAT", "")
PROVIDER_ROW_FORMAT    = os.environ.get("TOKENHARBOR_PROVIDER_FORMAT", "")
CREDENTIALS_ROW_FORMAT = os.environ.get("TOKENHARBOR_CREDENTIALS_FORMAT", "")

# --- telegram (secrets from env / .env) -----------------------------------
TG_BOT_TOKEN        = os.environ.get("TG_BOT_TOKEN", "")
TG_OWNER_ID         = os.environ.get("TG_OWNER_ID", "")
TG_GROUP_CHAT_ID    = os.environ.get("TG_GROUP_CHAT_ID", "")

# --- dropmail.me ----------------------------------------------------------
DROPMAIL_TOKEN      = os.environ.get("DROPMAIL_TOKEN", "")
DROPMAIL_API        = os.environ.get("DROPMAIL_API", "https://dropmail.me/api/graphql")

# --- temp.tf API contract -------------------------------------------------
TEMPMAIL_BASE          = os.environ.get("TEMPMAIL_BASE", "https://temp.tf")
TEMPMAIL_API           = TEMPMAIL_BASE + "/api"
TEMPMAIL_ACCOUNT_URL   = TEMPMAIL_API + "/account"
TEMPMAIL_CHECK_URL     = TEMPMAIL_API + "/check"

# --- probe ----------------------------------------------------------------
# A cold tunnel plus a 150 KB Cloudflare-fronted page costs 8-28 s on exits
# that do serve the site, measured; the old 15 s budget rejected live exits and
# then benched them for the full 6 h DEAD_TTL.  The cheap SOCKS5 handshake
# (TUNNEL_TIMEOUT_S, 4 s) is what throws out corpses -- this budget is only
# spent on exits that already speak the protocol.
PROBE_TIMEOUT_MS    = 40000
PROXY_BATCH         = 250
PROXY_BATCH_RANKED  = 200

# Mailbox hosts do not care which exit opened the mailbox, and routing the mail
# API through a slow SOCKS5 tunnel cost real accounts: the page opened, the
# precheck passed, then temp.tf and dropmail both died on the same exit.  Direct
# is the default; the exit is the fallback when the local route is blocked.
MAIL_DIRECT         = True

# A run that hits the end of the proxy list waits for a fresh harvest instead of
# reporting PROXY_POOL_EXHAUSTED after 70 seconds.  Off in tests and one-shot
# CLI runs, on for the panel.
KEEP_GOING          = True
HARVEST_PAUSE_S     = 20.0     # between empty harvests
BLOCK_TTL_S         = 3600.0   # the site's own wording: "an hour"

# --- proxy source ---------------------------------------------------------
PROXYSCRAPE_URL     = ("https://cdn.jsdelivr.net/gh/proxyscrape/free-proxy-list"
                       "@main/proxies/protocols/socks5/data.json")
PROXY_FETCH_TIMEOUT = 60

# Public SOCKS5 lists, fetched in parallel by `sources.harvest()` while a run
# is alive.  A static file at the repo root is a snapshot of one afternoon;
# these are refreshed by their owners every few minutes, which is the only
# thing that keeps a free pool ahead of everyone else scraping the same feeds.
PROXY_LIST_URLS = [
    "https://raw.githubusercontent.com/TheSpeedX/PROXY-List/master/socks5.txt",
    "https://raw.githubusercontent.com/monosans/proxy-list/main/proxies/socks5.txt",
    "https://raw.githubusercontent.com/hookzof/socks5_list/master/proxy.txt",
    "https://raw.githubusercontent.com/roosterkid/openproxylist/main/SOCKS5_RAW.txt",
    "https://api.proxyscrape.com/v4/free-proxy-list/get?request=display_proxies"
    "&protocol=socks5&proxy_format=ipport&format=text",
    "https://www.proxy-list.download/api/v1/get?type=socks5",
    "https://openproxylist.xyz/socks5.txt",
    "https://proxyspace.pro/socks5.txt",
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/"
    "protocols/socks5/data.txt",
    "https://raw.githubusercontent.com/vakhov/fresh-proxy-list/master/socks5.txt",
    "https://raw.githubusercontent.com/zloi-user/hideip.me/main/socks5.txt",
    "https://raw.githubusercontent.com/MuRongPIG/Proxy-Master/main/socks5.txt",
    "https://raw.githubusercontent.com/ErcinDedeoglu/proxies/main/proxies/"
    "socks5.txt",
    "https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/"
    "all.txt",
]

PREFERRED_COUNTRIES = frozenset({
    "US", "CA", "GB", "DE", "NL", "FR", "SE", "FI", "NO", "DK", "IE", "ES",
    "IT", "PL", "CH", "AT", "BE", "CZ", "PT", "EE", "LV", "LT", "LU", "SI",
    "SK", "HR", "GR", "RO", "BG", "HU", "AU", "NZ", "JP",
})
REFUSED_COUNTRIES = frozenset({
    "HK", "CN", "IR", "KP", "RU", "BY", "SY", "CU", "VE", "MM", "SD", "AF",
})
COUNTRY_PENALTY = 40.0
COUNTRY_BLOCK_PENALTY = 100.0

# --- timing ---------------------------------------------------------------
POLL_TIMEOUT = 300
POLL_INTERVAL = 3
MAX_EMAIL_RETRIES = 6
DEFAULT_WORKERS = 24
MAIL_ROUTE_HOPS = 3
MAIL_CREATE_MIN_INTERVAL = 0.5
# How long a finished run waits for the summary upload.  Long enough for a
# document with retries, short enough that a dead Telegram cannot stall exit.
TG_SUMMARY_WAIT = 60

# --- HTTP identity --------------------------------------------------------
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
              "AppleWebKit/537.36 (KHTML, like Gecko) "
              "Chrome/124.0.0.0 Safari/537.36")