# language: Python, file: backend/app/services/runtime.py
"""Push panel settings into `reghub` at runtime.

`reghub` reads its row templates and its dropmail token from module
globals, so a change in `config.local.toml` has to be written into that module
before the next run uses it.  The API applies on startup, after a settings save
and on reset; the worker applies again when it claims a task, because it is a
separate process and may have started before the save.
"""

from reghub import config as th_config
from reghub import rowfmt
from reghub.mail import MAIL_BACKEND_ORDER

from ..core.config import SECRET_SET, AppConfig

# Which backend the operator's choice puts first.
MAIL_PREFERRED = {
    "dropmail": "dropmail",
    "tempmail": "temp.tf",
    "temp.tf": "temp.tf",
}


def apply(cfg: AppConfig) -> None:
    """Write `[output]` and the mail settings into the registrar's globals.

    An invalid template is dropped rather than allowed to reach a commit: a
    broken template parked in the config would otherwise write garbage rows or
    raise mid-run.  The settings validator already rejects those, so this only
    catches a hand-edited TOML.
    """
    output = cfg.output
    _set("OUTPUT_ROW_FORMAT", output.row_format)
    _set("PROVIDER_ROW_FORMAT", output.provider_row_format)
    _set("CREDENTIALS_ROW_FORMAT", output.credentials_format)
    _apply_mail_token(cfg)


def mail_order(cfg: AppConfig, base: list[str] | None = None) -> list[str]:
    """Backend chain for this run.

    A provider that declares `mail_backends` ("target only accepts outlook")
    keeps its chain in front: putting the panel's default ahead of it would burn
    one attempt per run on a domain the target rejects.  The panel choice then
    joins as the last fallback if the declared chain dies.

    Providers that accept any disposable domain declare nothing, and there the
    panel choice goes first.  Never "only the chosen one": TokenHarbor retires a
    backend that reports `MAIL_DOMAIN_BLOCKED`, so keeping the rest turns one
    blocked domain into one wasted attempt instead of a dead run.
    """
    chain = list(base or MAIL_BACKEND_ORDER)
    preferred = MAIL_PREFERRED.get((cfg.temp_mail.provider or "").strip())
    if not preferred:
        return chain
    if base:
        return chain + ([preferred] if preferred not in chain else [])
    return [preferred] + [name for name in chain if name != preferred]


def _apply_mail_token(cfg: AppConfig) -> None:
    """`temp_mail.api_key` is the dropmail token.

    It lives in a module global that `mail.py` imported by value, so both
    copies have to move.  A masked placeholder (`__SET__`) means "unchanged":
    writing it would replace the real token with the mask on the next save.
    """
    token = (cfg.temp_mail.api_key or "").strip()
    if not token or token == SECRET_SET:
        return
    th_config.DROPMAIL_TOKEN = token
    from reghub import mail as th_mail

    th_mail.DROPMAIL_TOKEN = token


def _set(name: str, template: str) -> None:
    text = rowfmt.normalize(template or "")
    if rowfmt.validate(text):
        return
    setattr(th_config, name, text)