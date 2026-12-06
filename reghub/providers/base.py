# language: Python, file: reghub/providers/base.py
"""Provider abstraction.

A provider owns everything that is specific to one registration target: URLs,
outcome strings, the verification-link shape, the key label, the output row and
the account password.  The engine owns none of that; it only reserves numbers,
commits rows in order and handles shared policies (proxy pool, mail, Telegram).
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Literal, Optional, Tuple

from .. import rowfmt

KeyState = Literal["valid", "invalid", "transport_error"]
OutcomeKind = Literal[
    "created", "network_blocked", "throwaway", "email_taken", "rejected",
]


@dataclass
class Account:
    provider: str
    email: str
    password: str
    api_key: str
    created_at: datetime
    proxy: Optional[str] = None


@dataclass
class Outcome:
    """Verdict of one signup submit."""

    kind: OutcomeKind
    detail: str = ""


@dataclass
class RegistrationContext:
    email: str
    password: str
    proxy: Any = None                  # reghub.proxy.Proxy | None
    log: Optional[Callable[[str, dict], None]] = None
    n: int = 0                         # account number / key label suffix
    mail: Any = None                   # reghub.mail.TempMailClient | None
    options: dict = field(default_factory=dict)
    is_cancelled: Optional[Callable[[], bool]] = None

    def emit(self, level: str, **data: Any) -> None:
        """Structured progress callback for the API worker.  Optional."""
        if self.log is None:
            return
        payload = {"level": level}
        payload.update(data)
        try:
            self.log(level, payload)
        except Exception:
            # A broken observer must never take a registration down.
            pass

    def cancelled(self) -> bool:
        """True when the operator asked to stop.

        A stop signal that itself raises is treated as "stop": running on
        because the flag could not be read is the worse failure.
        """
        if self.is_cancelled is None:
            return False
        try:
            return bool(self.is_cancelled())
        except Exception:
            return True

    def checkpoint(self, step: str = "") -> None:
        """Raise `TaskCancelled` if a stop was requested since the last step."""
        if self.cancelled():
            from ..errors import TaskCancelled

            raise TaskCancelled(step or "cancelled")


class BaseProvider(ABC):
    slug: str = "base"
    display_name: str = "Base"
    needs_proxy: bool = True
    needs_email: bool = True
    account_password: str = ""
    config_schema: dict = {}
    # Shown in the run summary: the operator must know which host and which
    # model the delivered key belongs to without opening this file.
    base_url: str = ""
    model: str = ""
    # Preferred mail chain, in order.  Empty means the project default.  A
    # provider that blocks disposable domains needs its own backend first.
    mail_backends: tuple = ()
    # False means the TokenHarbor contract: `output.txt` + `output_counter.txt`.
    # A provider with a different row shape sets this and gets its own files,
    # so both the frozen format and the numbering stay untouched.
    uses_provider_output: bool = False
    # Row shapes used when the operator has not configured a template.
    default_row_format: str = "{n}|{api_key}"
    default_credentials_format: str = "{provider}|{n}|{email}|{password}"

    @classmethod
    def output_paths(cls):
        """`(output_file, counter_file)` for this provider, or `(None, None)`.

        Resolved on every call instead of being pinned at import time, so a
        test or a relocated bench can redirect `config` without the class
        holding a stale absolute path.
        """
        if not cls.uses_provider_output:
            from .. import config

            return None, None
        from .. import config

        return config.PROVIDERS_OUTPUT_FILE, config.PROVIDERS_COUNTER_FILE

    @abstractmethod
    def register(self, ctx: RegistrationContext) -> Account:
        """Run a full registration and return the account or raise."""

    @abstractmethod
    def validate_key(self, key: str, proxy: Any = None) -> KeyState:
        """Three-state key check: valid / invalid / transport_error."""

    def account_row(self, n: int, key: str, account: Any = None) -> str:
        """The rows line, default `n|api_key`.  No secrets, no email.

        The account record is a list of keys.  Email and password go into
        `credentials.txt` through `credential_row`, so a rows file can be
        pasted into a client or a chat without leaking a login.

        An operator who needs a different shape sets `[output] row_format` in
        the panel config (or `TOKENHARBOR_OUTPUT_FORMAT` in the environment);
        `default_row_format` below is what an untouched install writes.
        """
        from .. import config

        template = (config.PROVIDER_ROW_FORMAT if self.uses_provider_output
                    else config.OUTPUT_ROW_FORMAT) or self.default_row_format
        return rowfmt.render(template, self._row_values(n, key, account))

    def credential_row(self, n: int, email: str, password: str,
                       account: Any = None) -> str:
        """The sidecar line, default `scope|n|email|password`.

        Scope is `tokenharbor` or the provider slug, which is what keeps two
        independent numberings from colliding in one file.
        """
        from .. import config

        template = config.CREDENTIALS_ROW_FORMAT or self.default_credentials_format
        values = self._row_values(n, "", account)
        values.update(email=email, password=password)
        return rowfmt.render(template, values)

    def _row_values(self, n: int, key: str, account: Any = None) -> dict:
        """Everything a template may ask for, taken from the finished account."""
        return {
            "n": n,
            "api_key": key,
            "provider": self.slug,
            "email": getattr(account, "email", "") or "",
            "password": getattr(account, "password", "") or "",
            "proxy": str(getattr(account, "proxy", "") or ""),
            "created_at": getattr(account, "created_at", "") or "",
        }

    # ----- optional hooks -------------------------------------------------

    def key_label(self, n: int) -> str:
        return f"key_api_{n}"

    def probe_endpoint(self) -> Tuple[str, int]:
        """host:port the tunnel must reach for this provider to count.

        Used by the cheap SOCKS5 pre-filter, so it must be the same host the
        `page_leg` request opens. Providers without an HTTP base fall back to
        a neutral TLS endpoint.
        """
        from urllib.parse import urlsplit

        url = str(getattr(self, "base_url", "") or "")
        if url:
            parts = urlsplit(url)
            if parts.hostname:
                port = parts.port or (443 if parts.scheme == "https" else 80)
                return parts.hostname, port
        return "1.1.1.1", 443

    def page_leg(self, proxy: Any, timeout_ms: int) -> bool:
        """Cheap reachability check used by the proxy probe."""
        return True

    def mailbox_leg(self, proxy: Any, timeout_ms: int) -> bool:
        from ..mail import probe_mail_host  # local: mail imports proxy

        if proxy is None:
            return False
        name = self.mail_backends[0] if self.mail_backends else "dropmail"
        return probe_mail_host(name, proxy, timeout_ms) is not None

    def probe(self, proxy: Any, timeout_ms: int) -> Optional[float]:
        """Latency in seconds when both legs pass, else None.

        Sequential on purpose.  The mailbox leg opens a real session, so an
        exit whose page does not even load must not cost one.  The page is also
        the slower leg -- TLS plus a 150 KB page behind Cloudflare takes 8-20 s
        through a healthy tunnel -- and the old version ran both legs in
        parallel under a single 5 s budget, which reported 2 alive out of 250
        while 46 of those exits could actually open the site.
        """
        import time

        from .. import config

        t0 = time.monotonic()
        if not self.page_leg(proxy, timeout_ms):
            return None
        # When the mailbox is opened direct (the default) the exit carries only
        # the site leg, so asking it to open a mailbox would burn one unit of
        # the mail provider's quota per probed exit -- 200 sessions a batch --
        # and reject exits for a route the run will never use.
        if not config.MAIL_DIRECT and not self.mailbox_leg(proxy, timeout_ms):
            return None
        return time.monotonic() - t0

    def recover(self, email: str, password: str, label: str,
                proxy: Any = None) -> str:
        raise NotImplementedError(f"{self.slug} does not support recover")

    def smoke_test(self, key: str, proxy: Any = None) -> dict:
        """One real `max_tokens:1` chat call.  Providers without a chat
        endpoint return `unsupported` instead of pretending."""
        return {"ok": False, "status": 0, "kind": "unsupported",
                "detail": f"{self.slug} has no chat endpoint"}

    def list_models(self, key: str, proxy: Any = None) -> list:
        """Model ids the key can reach, from the provider's own `/models`.

        Used for the run summary, so an operator knows what the key is good
        for without a second tool.  An empty list means "could not ask"; it is
        never an error the run should die on.
        """
        return []

    @classmethod
    def describe(cls) -> dict:
        return {
            "slug": cls.slug,
            "display_name": cls.display_name,
            "needs_proxy": cls.needs_proxy,
            "needs_email": cls.needs_email,
            "config_schema": cls.config_schema,
            "output_file": cls.output_paths()[0] or "",
            "base_url": cls.base_url,
            "model": cls.model,
        }