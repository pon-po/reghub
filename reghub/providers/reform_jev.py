# language: Python, file: reghub/providers/reform_jev.py
"""jev-ai.pro -- reform/jev-decision-hub `auto_register.py` wrapper.

The vendored script (autoregs/jev-decision-hub, commit a141bf2) registers an
account through a passwordless magic-link: it asks `POST /api/auth/magic-link`,
reads the link out of an IMAP mailbox, follows it, and mints an API key via
`POST /api/api-keys`, appending the secret to `keys.txt` and the full record to
`accounts.jsonl` next to itself.  No captcha, no password.

The adapter does not touch that logic.  It copies the script to a scratch
directory, points the script's own `JEV_*` environment variables at the
operator's IMAP and at a one-line proxy file built from the reghub pool,
runs `auto_register.py reg 1`, and reads the new key back out of the scratch
`keys.txt`.

Config comes from the reghub environment (`.env` / process), mirroring the
script's own names under a `REFORM_JEV_` prefix:
`REFORM_JEV_IMAP_HOST/USER/PASS`, `REFORM_JEV_EMAIL_MODE` (alias|catchall),
`REFORM_JEV_EMAIL_DOMAIN`.  The script-native `JEV_IMAP_*` names work as a
fallback so an existing shell setup keeps functioning.
"""

import os
from datetime import datetime, timezone

from ..errors import AttemptFailed, RegistrationBlocked
from .base import Account, RegistrationContext
from .common import OpenAIProvider
from .reform_common import ReformScriptMeta, run_script, scratch_copy, tail

REPO = "jev-decision-hub"
SCRIPT = "auto_register.py"
# magic-link mail wait is up to 18 tries x 6 s, and the script retries up to
# 3 proxies per registration; the budget is the worst of those paths.
RUN_TIMEOUT = 600


def _imap_settings() -> dict:
    # `.env` is folded into the environment by `reghub.config`, imported via
    # `.common` above, so reading `os.environ` here sees the panel's secrets.
    host = (os.environ.get("REFORM_JEV_IMAP_HOST")
            or os.environ.get("JEV_IMAP_HOST") or "").strip()
    user = (os.environ.get("REFORM_JEV_IMAP_USER")
            or os.environ.get("JEV_IMAP_USER") or "").strip()
    pw = (os.environ.get("REFORM_JEV_IMAP_PASS")
          or os.environ.get("JEV_IMAP_PASS") or "").strip()
    mode = (os.environ.get("REFORM_JEV_EMAIL_MODE")
            or os.environ.get("JEV_EMAIL_MODE") or "alias").strip()
    domain = (os.environ.get("REFORM_JEV_EMAIL_DOMAIN")
              or os.environ.get("JEV_EMAIL_DOMAIN") or "").strip()
    return {"imap_host": host, "imap_user": user, "imap_pass": pw,
            "email_mode": mode, "email_domain": domain}


def _gate():
    imap = _imap_settings()
    if not (imap["imap_host"] and imap["imap_user"] and imap["imap_pass"]):
        return ("autoreg script needs an IMAP mailbox "
                "(REFORM_JEV_IMAP_HOST/USER/PASS)",
                "put a Gmail app-password or a catch-all IMAP into .env; "
                "see autoregs/jev-decision-hub/README.md")
    if imap["email_mode"] == "catchall" and not imap["email_domain"]:
        return ("catchall mode needs REFORM_JEV_EMAIL_DOMAIN",
                "set the domain that receives the tags")
    return "", ""


class ReformJevProvider(OpenAIProvider, metaclass=ReformScriptMeta):
    slug = "reform_jev"
    display_name = "JEV (reform auto_register)"
    _gate = staticmethod(_gate)
    base_url = "https://jev-ai.pro/api/v1"
    model = "jev-latest"
    needs_proxy = True
    # The mailbox is the operator's own IMAP (alias or catch-all domain), not a
    # reghub temp-mail address: the script talks IMAP, the panel does not.
    needs_email = False
    uses_provider_output = True
    # A key is proved against the authenticated catalog: the chat API is not a
    # plain OpenAI surface (`/systemone` decisions), so a chat probe would
    # have to guess a model id the key may not hold.
    models_require_key = True
    config_schema = {
        "type": "object",
        "properties": {
            "base_url": {"type": "string", "title": "Base URL",
                         "default": "https://jev-ai.pro/api/v1"},
            "model": {"type": "string", "title": "Model",
                      "default": "jev-latest"},
        },
    }

    # ----- signup -----------------------------------------------------------

    def register(self, ctx: RegistrationContext) -> Account:
        ctx.checkpoint("reform-jev")
        gate, remedy = _gate()
        if gate:
            raise RegistrationBlocked(self.slug, gate, remedy)
        if ctx.proxy is None:
            raise RegistrationBlocked(
                self.slug, "registration needs a proxy exit",
                "the welcome bonus is per-IP: run through the engine pool")

        scratch = scratch_copy(REPO, [SCRIPT], "jev")
        try:
            imap = _imap_settings()
            proxies_file = scratch / "proxies.txt"
            from .reform_common import proxy_url
            proxies_file.write_text(proxy_url(ctx.proxy) + "\n",
                                    encoding="utf-8")

            keys_file = scratch / "keys.txt"
            before = set(keys_file.read_text(encoding="utf-8").split()) \
                if keys_file.exists() else set()

            env = {
                "JEV_IMAP_HOST": imap["imap_host"],
                "JEV_IMAP_USER": imap["imap_user"],
                "JEV_IMAP_PASS": imap["imap_pass"],
                "JEV_EMAIL_MODE": imap["email_mode"],
                "JEV_EMAIL_DOMAIN": imap["email_domain"],
                "JEV_PROXIES_FILE": str(proxies_file),
            }
            ctx.emit("info", step="reform-jev",
                     msg="running auto_register.py reg 1",
                     proxy=ctx.proxy.display())
            code, out, err = run_script(scratch, SCRIPT, ["reg", "1"],
                                        env=env, timeout=RUN_TIMEOUT)
            ctx.checkpoint("reform-jev-parse")

            new = [k for k in (keys_file.read_text(encoding="utf-8").split()
                               if keys_file.exists() else [])
                   if k not in before]
            if not new:
                raise AttemptFailed(
                    f"auto_register produced no key (exit {code}): "
                    f"{tail(out or err)}")

            email = ""
            secret = new[-1].strip()
            acc_file = scratch / "accounts.jsonl"
            if acc_file.exists():
                import json
                lines = [l for l in
                         acc_file.read_text(encoding="utf-8").splitlines()
                         if l.strip()]
                if lines:
                    rec = json.loads(lines[-1])
                    email = rec.get("email", "")
                    secret = rec.get("secret") or secret

            ctx.emit("success", step="reform-jev", msg="key minted",
                     email=email or "unknown")
            return Account(provider=self.slug, email=email,
                           password="magic-link", api_key=secret,
                           created_at=datetime.now(timezone.utc),
                           proxy=ctx.proxy.display())
        finally:
            import shutil
            shutil.rmtree(scratch, ignore_errors=True)


# The gate lives in `_gate` and is resolved through `ReformScriptMeta`, so the
# panel and `register()` always agree on what is missing right now.


def readiness_reasons() -> list:
    """Extra panel reasons: script presence, checked live (not at import)."""
    from .reform_common import autoregs_dir
    if not (autoregs_dir() / REPO / SCRIPT).exists():
        return [f"vendored script missing: autoregs/{REPO}/{SCRIPT}"]
    return []
