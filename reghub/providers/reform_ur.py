# language: Python, file: reghub/providers/reform_ur.py
"""unrestricted.sh -- reform/unrestricted-autoreg `ur_reg.py` wrapper.

The vendored script (autoregs/unrestricted-autoreg, commit 1ab29d0) registers
one account over pure HTTP: Turnstile is solved through 2captcha, the
magic-link arrives at a catch-all IMAP (read locally via `mail_reader.py` or
over SSH on the mail VPS), the verify redirect lands a session, and the key is
minted through the site's Next-Action `/keys` form.  One call prints one JSON
record: `{"email", "key", "balance", "result", ...}`.

The adapter is that call.  It copies `ur_reg.py` + `mail_reader.py` to a
scratch directory, passes the reghub exit as the script's proxy argument and
the mailbox credentials through the script's own environment names, and parses
the stdout JSON.  A `result` that is not `credit` becomes a failure carrying
the script's own field, never a silent pass.

Mailboxes: `REFORM_UR_MAILBOX="addr:imap_pass"` for a single catch-all, or
`REFORM_UR_POOL=<file>` with one credential per line (rotated like the
upstream `farm.py`).  Captcha keeps the upstream env name `TWOCAPTCHA_KEY`.
"""

import json
import os
from datetime import datetime, timezone

from ..errors import AttemptFailed, RegistrationBlocked
from .base import Account, RegistrationContext
from .common import OpenAIProvider
from .reform_common import (ReformScriptMeta, proxy_url, run_script,
                            scratch_copy, tail)

REPO = "unrestricted-autoreg"
SCRIPT = "ur_reg.py"
FILES = ["ur_reg.py", "mail_reader.py"]
# 40 x 5 s captcha poll + 120 s mail wait + a 3x verify retry loop.
RUN_TIMEOUT = 600

# Rotated across parallel workers: a lock is not needed, taking an item off a
# cycle is atomic per call, and double-using a mailbox only costs one attempt
# (`email taken` comes back as an AttemptFailed).
_POOL_CURSOR = [0]


def _pool() -> list:
    raw = []
    one = os.environ.get("REFORM_UR_MAILBOX", "").strip()
    if one:
        raw.append(one)
    path = os.environ.get("REFORM_UR_POOL", "").strip()
    if path and os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                raw.extend(l.strip() for l in f
                           if l.strip() and not l.startswith("#"))
        except OSError:
            pass
    return [c for c in raw if ":" in c]


def _gate():
    if not _pool():
        return ("autoreg needs a catch-all mailbox "
                "(REFORM_UR_MAILBOX / REFORM_UR_POOL)",
                "set REFORM_UR_MAILBOX=\"addr:imap_pass\" in .env; "
                "see autoregs/unrestricted-autoreg/env.example")
    if not os.environ.get("TWOCAPTCHA_KEY", "").strip():
        return ("signup is Turnstile-gated: TWOCAPTCHA_KEY is empty",
                "the vendored ur_reg.py solves Turnstile via 2captcha; "
                "without a key every attempt fails at /api/auth")
    return "", ""


class ReformUrProvider(OpenAIProvider, metaclass=ReformScriptMeta):
    slug = "reform_ur"
    display_name = "unrestricted.sh (reform ur_reg)"
    _gate = staticmethod(_gate)
    # keycheck.py and ur_shim.py call the API host, not the marketing site.
    base_url = "https://api.unrestricted.sh/v1"
    model = "qwen3.8-27b-uncensored"
    needs_proxy = True
    # Mail is the operator's catch-all IMAP, not a reghub temp-mail box.
    needs_email = False
    uses_provider_output = True
    # The upstream key check is `GET /v1/models` with the bearer key; the free
    # route list is exactly what a live key is allowed to see.
    models_require_key = True
    config_schema = {
        "type": "object",
        "properties": {
            "base_url": {"type": "string", "title": "Base URL",
                         "default": "https://api.unrestricted.sh/v1"},
            "model": {"type": "string", "title": "Model",
                      "default": "qwen3.8-27b-uncensored"},
        },
    }

    # ----- signup -----------------------------------------------------------

    def register(self, ctx: RegistrationContext) -> Account:
        ctx.checkpoint("reform-ur")
        gate, remedy = _gate()
        if gate:
            raise RegistrationBlocked(self.slug, gate, remedy)
        if ctx.proxy is None:
            raise RegistrationBlocked(
                self.slug, "registration needs a proxy exit",
                "the site rate-limits per egress; run through the engine pool")

        pool = _pool()
        idx = _POOL_CURSOR[0] % len(pool)
        _POOL_CURSOR[0] += 1
        cred = pool[idx]
        mailbox = cred.split(":", 1)[0]

        env = {}
        # Pass the script's own env names through when reghub carries them.
        for src, dst in (("REFORM_UR_MAIL_HOST", "UR_MAIL_HOST"),
                         ("REFORM_UR_MAIL_PATH", "UR_MAIL_PATH"),
                         ("REFORM_UR_SSH_KEY", "UR_SSH_KEY"),
                         ("REFORM_UR_NEXT_ACTION", "UR_NEXT_ACTION"),
                         ("REFORM_UR_MAIL_WAIT", "UR_MAIL_WAIT")):
            value = os.environ.get(src, "").strip()
            if value:
                env[dst] = value

        scratch = scratch_copy(REPO, FILES, "ur")
        try:
            ctx.emit("info", step="reform-ur",
                     msg=f"running ur_reg.py for {mailbox}",
                     proxy=ctx.proxy.display())
            code, out, err = run_script(
                scratch, SCRIPT, [cred, proxy_url(ctx.proxy)],
                env=env, timeout=RUN_TIMEOUT)
            ctx.checkpoint("reform-ur-parse")

            rec = _last_json(out)
            if rec is None:
                raise AttemptFailed(
                    f"ur_reg.py produced no JSON (exit {code}): "
                    f"{tail(out or err)}")

            result = str(rec.get("result", ""))
            key = str(rec.get("key", "")).strip()
            if result != "credit" or not key.startswith("unr_sk_"):
                detail = ", ".join(f"{k}={rec[k]}" for k in
                                   ("result", "keys_status", "balance",
                                    "verify_err") if rec.get(k) not in
                                   (None, ""))
                if result == "email_taken":
                    raise AttemptFailed(f"mailbox burned: {detail}")
                raise AttemptFailed(f"ur_reg result={result or '?'}: "
                                    f"{detail or tail(out)}")

            ctx.emit("success", step="reform-ur",
                     msg=f"key minted, balance={rec.get('balance')}",
                     email=str(rec.get("email", mailbox)))
            return Account(provider=self.slug,
                           email=str(rec.get("email", mailbox)),
                           password="magic-link", api_key=key,
                           created_at=datetime.now(timezone.utc),
                           proxy=ctx.proxy.display())
        finally:
            import shutil
            shutil.rmtree(scratch, ignore_errors=True)


def _last_json(stdout: str):
    for line in reversed((stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                continue
    return None
