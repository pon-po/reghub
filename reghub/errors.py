# language: Python, file: reghub/errors.py
"""TokenHarbor registrar: errors layer."""



# ============================== ERRORS ===============================

class SelectorMiss(Exception):
    """A structural anchor the chain depends on is gone -- do not guess.

    Without a browser there are no selectors left to miss, so this now means
    the *wire contract* moved: the SSR signup form no longer carries its
    `$ACTION_*` hidden fields, or the dashboard stopped rendering a key. Fatal
    at the signup step, parked at the key step, exactly as before.
    """


class TaskCancelled(Exception):
    """The operator asked to stop this run; the current step must not finish.

    Deliberately *not* an `AttemptFailed` subclass: a cancellation says nothing
    about the exit or the site, so the proxy goes back into the pool and the
    account number is left alone.  Every long step checks for it, which is what
    turns "stop" into a few seconds instead of a whole mailbox timeout.
    """


class AttemptFailed(Exception):
    """This account attempt failed; discard proxy and try again."""


class RegistrationBlocked(AttemptFailed):
    """The public signup path is gated by something this project will not bypass.

    A captcha widget, a Cloudflare interstitial, a phone/card check or a
    disposable-mailbox rule is a deliberate decision by the provider, not a
    missing selector.  Carrying the gate and the remedy in the exception keeps
    the task feed honest: the operator sees *why* no account was made instead of
    a generic failure, and the plugin never pretends it could have.
    """

    def __init__(self, provider: str, gate: str, remedy: str = ""):
        self.provider = provider
        self.gate = gate
        self.remedy = remedy
        detail = f"{provider}: {gate}"
        if remedy:
            detail += f" -- {remedy}"
        super().__init__(detail)


class NetworkBlocked(AttemptFailed):
    """The site refused this exit (account cap, country, network quota).

    A provider raises this instead of returning a magic string, so the engine
    never has to know a provider's outcome vocabulary.  The proxy is discarded.
    """


class TempMailError(Exception):
    """The mail provider returned an unusable/unexpected response -- fatal."""


class MailRouteBlocked(TempMailError):
    """The mailbox API refused *this exit*, not the exit itself.

    Free mail providers answer `429 Rate limited (free)` per caller IP and
    `403 ... country ... not allowed` for Tor. Neither says the provider is
    down, and neither is fixed by waiting -- it is fixed by routing through a
    different exit. So the proxy is retired and the attempt restarts on the
    next one; the mail layer stays alive.
    """


class _RetryOnNewProxy(Exception):
    """Internal: this attempt needs another exit, same account number.

    Raised out of the per-proxy attempt so the retry loop can re-take a proxy
    without consuming a slot in the numbering and without touching the
    provider-level failure counters.
    """


class ProxyPoolExhausted(Exception):
    """No live SOCKS5 proxy remains."""


class ProxyDead(Exception):
    """The exit died or answered with something that is not the app.

    Transport errors, a Cloudflare/Vercel interception page, and a captive
    portal all land here: from the chain's point of view they are one fact --
    this tunnel cannot carry the workflow.
    """


class CaptchaRequired(Exception):
    """This exit is gated behind Turnstile.

    `GET /api/auth/signup-precheck` answers needCaptcha:true, so the signup
    view would render a challenge widget instead of the form. Detected before
    an email is spent. Nothing over plain HTTP can pass it; the exit is dead
    for registration.
    """


class SignupsPaused(Exception):
    """Site-wide: 'New sign-ups are paused.' Nothing can succeed; stop."""


class AccountStranded(Exception):
    """The account exists and is verified, but the key step failed.

    Nothing is wasted: the credentials are known, so the address is written to
    pending.txt and `python register.py recover` signs back in later to pull the
    key. This must never abort the whole run.
    """

    def __init__(self, email: str, reason: str):
        super().__init__(reason)
        self.email = email