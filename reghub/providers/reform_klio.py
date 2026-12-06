"""klio.tech -- reform/klio-autoreg orchestrator wrapper.

The vendored pipeline (autoregs/klio-autoreg, see SOURCE.md) mints
free-credit keys in three phases, and the adapter drives all three through the
scripts' own CLIs without editing them:

1. `klio_orchestrator.py 1 pending.jsonl egress.txt --lane L --providers P`
   -- creates an inbox (mail.tm / neighbours.sh, fallback chain), replays the
   Next-Action signup through the reghub exit (action ids are re-discovered by
   `klio_actions` when a deploy rotates them), waits for the magic-link and
   appends `{email, pw, link, ws, px, lane}` to `pending.jsonl`.
2. `klio_redeem_pw.py pending.jsonl sessions.jsonl` -- opens each link in a
   real Chrome (Playwright); the better-auth session cookie is only ever set
   for a browser client, curl gets `INVALID_TOKEN`.  The script redeems via
   the record's proxy and retries direct if that proxy is dead.  This is the
   operator's machine step, so it runs behind an explicit opt-in.
3. `klio_orchestrator.py --mint sessions.jsonl --bank bank.jsonl` -- reuses
   the signup org (or creates a workspace), polls out `workspace_not_ready`
   and `POST /api/compute/keys` over plain HTTP, appends `{email, ws,
   session, key, ts}`.

Config:
* `REFORM_KLIO_BROWSER=1` acknowledges a desktop session with Chrome +
  `playwright` installed; `CHROME_PATH` overrides the auto-detected binary.
* `REFORM_KLIO_LANE` -- `signup` (default) is the only lane that grants the
  free credit; `auth` and `auto` still mint a key when the signup mailer is
  down, but that account starts at $0 (`402 insufficient_credit`).
* `REFORM_KLIO_MAIL` -- mail providers for `mail_provider.create`, comma list
  (default `mailtm,neighbours`).
* `REFORM_KLIO_HEADLESS=1` -- headless redeem (upstream warns the session
  capture may fail).

The key lands in `output_providers.txt` as `reform_klio|n|<key>` through the
normal engine commit.
"""

import importlib.util
import json
import os
from datetime import datetime, timezone

from ..errors import AttemptFailed, RegistrationBlocked
from .base import Account, RegistrationContext
from .common import OpenAIProvider
from .reform_common import ReformScriptMeta, run_script, scratch_copy, tail

REPO = "klio-autoreg"
FILES = ["klio_orchestrator.py", "klio_redeem_pw.py", "klio_actions.py",
         "mail_provider.py"]
PHASE1_TIMEOUT = 360   # action discovery + mailbox retries + 150 s link wait
REDEEM_TIMEOUT = 240   # browser launch, proxy try, direct retry
MINT_TIMEOUT = 120     # workspace provisioning poll (15 x 3 s) + requests
LANES = ("signup", "auth", "auto")


def _lane() -> str:
    lane = os.environ.get("REFORM_KLIO_LANE", "").strip().lower()
    return lane if lane in LANES else "signup"


def _mail_providers() -> str:
    return os.environ.get("REFORM_KLIO_MAIL", "").strip() or "mailtm,neighbours"


def _browser_ready() -> bool:
    if os.environ.get("REFORM_KLIO_BROWSER", "").strip() not in ("1", "true"):
        return False
    return importlib.util.find_spec("playwright") is not None


def _gate():
    if not _browser_ready():
        return ("magic-link redeem needs a real browser",
                "install playwright + Chrome and set REFORM_KLIO_BROWSER=1 "
                "on a machine with a desktop session; the klio server only "
                "issues the session cookie to a browser client")
    return "", ""


class ReformKlioProvider(OpenAIProvider, metaclass=ReformScriptMeta):
    slug = "reform_klio"
    display_name = "klio.tech (reform orchestrator)"
    _gate = staticmethod(_gate)
    # GUIDE.md: keys minted on the site are called on api.klio.tech, the
    # marketing host does not proxy /v1.
    base_url = "https://api.klio.tech/v1"
    model = "deepseek/deepseek-v4.1-flash-1017"
    needs_proxy = True
    # Inboxes are minted by the script itself (mail.tm / neighbours.sh);
    # reghub temp-mail is not part of this chain.
    needs_email = False
    uses_provider_output = True
    # The gateway's catalog answers for the key; the $5 free credit buys a
    # chat too, but the catalog is what the farm actually measured.
    models_require_key = True
    config_schema = {
        "type": "object",
        "properties": {
            "base_url": {"type": "string", "title": "Base URL",
                         "default": "https://api.klio.tech/v1"},
            "model": {"type": "string", "title": "Model",
                      "default": "deepseek/deepseek-v4.1-flash-1017"},
        },
    }

    # ----- signup -----------------------------------------------------------

    def register(self, ctx: RegistrationContext) -> Account:
        ctx.checkpoint("reform-klio")
        gate, remedy = _gate()
        if gate:
            raise RegistrationBlocked(self.slug, gate, remedy)
        if ctx.proxy is None:
            raise RegistrationBlocked(
                self.slug, "signup is IP-rate-limited per egress",
                "run through the engine pool (~8-10 regs per 20 min/IP)")

        from .reform_common import proxy_url
        scratch = scratch_copy(REPO, FILES, "klio")
        try:
            pending = scratch / "pending.jsonl"
            sessions = scratch / "sessions.jsonl"
            bank = scratch / "bank.jsonl"
            egress = scratch / "egress.txt"
            egress.write_text(proxy_url(ctx.proxy) + "\n", encoding="utf-8")

            # 1. signup + link collection
            lane = _lane()
            ctx.emit("info", step="reform-klio",
                     msg=f"phase1 signup (lane {lane}, mail {_mail_providers()})",
                     proxy=ctx.proxy.display())
            code, out, err = run_script(
                scratch, "klio_orchestrator.py",
                [1, str(pending), str(egress), "--lane", lane,
                 "--providers", _mail_providers(), "--pause", 0],
                timeout=PHASE1_TIMEOUT)
            rec = _last_json_line(pending)
            if rec is None or not rec.get("link"):
                raise AttemptFailed(
                    f"phase1 produced no pending link (exit {code}): "
                    f"{tail(out or err)}")
            email = str(rec.get("email", ""))
            if rec.get("lane") and rec["lane"] != "signup":
                ctx.emit("warn",step="reform-klio",
                         msg=f"link came from the {rec['lane']} lane: "
                             "the account has no free credit", email=email)

            # 2. browser redeem -- the only step that needs Chrome
            ctx.checkpoint("reform-klio-redeem")
            ctx.emit("info", step="reform-klio",
                     msg=f"phase2 redeem in browser for {email}", email=email)
            redeem_args = [str(pending), str(sessions)]
            if os.environ.get("REFORM_KLIO_HEADLESS", "").strip() in ("1", "true"):
                redeem_args.append("--headless")
            code, out, err = run_script(
                scratch, "klio_redeem_pw.py", redeem_args,
                timeout=REDEEM_TIMEOUT)
            if not _record_for(sessions, email).get("session"):
                raise AttemptFailed(
                    f"browser redeem produced no session (exit {code}): "
                    f"{tail(out or err)}")

            # 3. workspace + key mint through the orchestrator's --mint mode
            ctx.checkpoint("reform-klio-key")
            code, out, err = run_script(
                scratch, "klio_orchestrator.py",
                ["--mint", str(sessions), "--bank", str(bank)],
                timeout=MINT_TIMEOUT)
            key = _record_for(bank, email).get("key")
            if not key:
                raise AttemptFailed(
                    f"mint produced no key for the session (exit {code}): "
                    f"{tail(out or err)}")

            ctx.emit("success", step="reform-klio", msg="key minted",
                     email=email)
            return Account(provider=self.slug, email=email,
                           password=str(rec.get("pw") or "magic-link"),
                           api_key=str(key),
                           created_at=datetime.now(timezone.utc),
                           proxy=ctx.proxy.display())
        finally:
            import shutil
            shutil.rmtree(scratch, ignore_errors=True)


def _read_jsonl(path) -> list:
    if not os.path.exists(path):
        return []
    rows = []
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def _last_json_line(path) -> dict | None:
    rows = _read_jsonl(path)
    return rows[-1] if rows else None


def _record_for(path, email: str) -> dict:
    """The newest record for `email` (any record when email is unknown)."""
    for rec in reversed(_read_jsonl(path)):
        if not email or rec.get("email") == email:
            return rec
    return {}
