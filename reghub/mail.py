# language: Python, file: reghub/mail.py
"""TokenHarbor registrar: mail layer."""

import json
import random
import string
import threading
import time
from requests.exceptions import RequestException
from typing import Optional
import requests
from .config import (
    DROPMAIL_API, DROPMAIL_TOKEN, MAIL_CREATE_MIN_INTERVAL, TEMPMAIL_BASE,
    USER_AGENT,
)
from .errors import MailRouteBlocked, TempMailError
from .log import log_raw, wait_backoff
from .provider_const import VERIFY_LINK_RE
from .proxy import Proxy


# ============================== TEMP MAIL ==============================
#
# temp.tf is kept only as a last resort: it hands out gmail/outlook/hotmail
# bases from a tiny shared pool, and TokenHarbor normalizes dots and +tags,
# so every alias collapses onto an already-registered address.
#
# Real backends below issue random locals on their own domains and expose a
# plain HTTP inbox.

# Order matters and is measured, not guessed:
#   dropmail.me  -> GraphQL session API on a token; rotating domains
#                   (dropmail.me, emlpro.com), fresh local per session.
#   tempmail.lol -> random subdomain per inbox (m77.arcadehearth.com); TokenHarbor
#                   accepts it, mail arrives in <40s, verification completes.
#   mail.tm      -> euploading.com; the submit step answers with a Turnstile
#                   challenge, so the domain is on their disposable list.
#   temp.tf      -> gmail/outlook/hotmail bases from a shared pool; every local
#                   is already registered and dots/+tags are normalized.
MAIL_BACKEND_ORDER = ["dropmail", "tempmail_lol", "mailgw", "mailtm"]

# temp.tf is compiled in but off by default: it hands out gmail/outlook/hotmail
# bases from a shared pool, TokenHarbor normalizes dots and +tags, so every
# alias collapses onto an already-registered address. In a parallel run that is
# worse than useless -- it burns a proxy and two minutes to produce
# "this email is already on board" six times. Enable only as a deliberate
# experiment by putting "temp.tf" back in MAIL_BACKEND_ORDER.
MAIL_BACKENDS_AVAILABLE = ["dropmail", "tempmail_lol", "mailgw", "mailtm", "temp.tf"]


def _rand_local(n: int = 12) -> str:
    alphabet = string.ascii_lowercase + string.digits
    return "".join(random.choice(alphabet) for _ in range(n))


class _ThreadSessionMixin:
    """One `requests.Session` per thread.

    `TempMailClient` is shared by every worker, and `requests.Session` is not
    thread-safe.  A thread-local session keeps connection pooling while removing
    the cookie/pool races; cookies are irrelevant to these APIs anyway.
    """

    def _session(self) -> requests.Session:
        local = getattr(self, "_tl", None)
        if local is None:
            local = threading.local()
            self._tl = local
        session = getattr(local, "session", None)
        if session is None:
            session = requests.Session()
            session.headers.update(getattr(self, "_session_headers", {}))
            local.session = session
        return session


class MailBackend(_ThreadSessionMixin):
    name = "base"
    _session_headers: dict = {}

    def create_address(self, proxy: Optional[Proxy] = None) -> str:
        raise NotImplementedError

    def get_messages(self, email: str,
                     proxy: Optional[Proxy] = None,
                     is_cancelled=None) -> list:
        raise NotImplementedError

    @staticmethod
    def _route(proxy: Optional[Proxy]) -> Optional[dict]:
        return proxy.req_proxies() if proxy else None


class _MailTMCompatible(MailBackend):
    """Shared implementation for the mail.tm API and its clones (mail.gw).

    POST /accounts -> POST /token -> GET /messages (Bearer).
    """

    BASE = "https://api.mail.tm"

    _session_headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Content-Type": "application/json",
    }

    def __init__(self):
        self._tl = threading.local()
        self._domain = None
        self._tokens = {}
        self._lock = threading.Lock()

    @staticmethod
    def _member(payload) -> list:
        """mail.tm answers either a flat list or a hydra:Collection."""
        if isinstance(payload, list):
            return payload
        if isinstance(payload, dict):
            return payload.get("hydra:member") or payload.get("member") or []
        return []

    def _pick_domain(self, proxy: Optional[Proxy] = None) -> str:
        if self._domain:
            return self._domain
        r = self._session().get(f"{self.BASE}/domains?page=1", timeout=20,
                                proxies=self._route(proxy))
        if r.status_code != 200:
            raise TempMailError(f"mail.tm domains: http {r.status_code}")
        items = self._member(r.json())
        usable = [d["domain"] for d in items
                  if d.get("isActive") and not d.get("isPrivate") and d.get("domain")]
        if not usable:
            raise TempMailError("mail.tm: no active public domain")
        self._domain = random.choice(usable)
        return self._domain

    def create_address(self, proxy: Optional[Proxy] = None) -> str:
        domain = self._pick_domain(proxy)
        route = self._route(proxy)
        session = self._session()
        for _ in range(5):
            local = _rand_local(13)
            address = f"{local}@{domain}"
            password = _rand_local(20)
            r = session.post(
                f"{self.BASE}/accounts",
                json={"address": address, "password": password},
                timeout=20, proxies=route,
            )
            if r.status_code in (200, 201):
                break
            if r.status_code in (422, 409):
                continue  # local taken, try another
            raise TempMailError(f"mail.tm create: http {r.status_code}: {r.text[:200]}")
        else:
            raise TempMailError("mail.tm: could not allocate a local part")

        t = session.post(
            f"{self.BASE}/token",
            json={"address": address, "password": password},
            timeout=20, proxies=route,
        )
        if t.status_code != 200:
            raise TempMailError(f"mail.tm token: http {t.status_code}: {t.text[:200]}")
        tok = (t.json() or {}).get("token")
        if not tok:
            raise TempMailError("mail.tm token: empty")
        with self._lock:
            self._tokens[address] = tok
        return address

    def get_messages(self, email: str,
                     proxy: Optional[Proxy] = None) -> list:
        with self._lock:
            tok = self._tokens.get(email)
        if not tok:
            raise TempMailError(f"mail.tm: no token for {email}")
        h = {"Authorization": f"Bearer {tok}"}
        route = self._route(proxy)
        session = self._session()
        r = session.get(f"{self.BASE}/messages?page=1", headers=h, timeout=20,
                        proxies=route)
        if r.status_code == 401:
            raise TempMailError("mail.tm: token expired")
        if r.status_code != 200:
            raise TempMailError(f"mail.tm list: http {r.status_code}")
        items = self._member(r.json())
        out = []
        for it in items:
            mid = it.get("id")
            if not mid:
                continue
            d = session.get(f"{self.BASE}/messages/{mid}", headers=h, timeout=20,
                            proxies=route)
            if d.status_code != 200:
                continue
            body = d.json() or {}
            html = body.get("html") or []
            text = body.get("text") or ""
            out.append({
                "subject": it.get("subject") or body.get("subject") or "",
                "text": text if isinstance(text, str) else json.dumps(text),
                "html": "\n".join(html) if isinstance(html, list) else str(html),
            })
        return out


class MailTMBackend(_MailTMCompatible):
    """mail.tm. Its only public domain (euploading.com) trips Turnstile at
    submit, so this backend usually gets retired on first contact -- kept
    because domain lists change and the code is two lines."""

    name = "mail.tm"
    BASE = "https://api.mail.tm"


class MailGWBackend(_MailTMCompatible):
    """mail.gw -- same API, different domain pool. Independent of mail.tm."""

    name = "mail.gw"
    BASE = "https://api.mail.gw"


class TempMailLolBackend(MailBackend):
    """tempmail.lol -- random subdomain per inbox, so the domain rotates."""

    name = "tempmail.lol"
    BASE = "https://api.tempmail.lol"

    _session_headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
    }

    def __init__(self):
        self._tl = threading.local()
        self._tokens = {}
        self._lock = threading.Lock()

    def _accept(self, data) -> str:
        address, tok = (data or {}).get("address"), (data or {}).get("token")
        if not address or not tok:
            raise TempMailError(
                f"tempmail.lol create: unexpected {data!r}"[:300])
        with self._lock:
            self._tokens[address] = tok
        return address

    def create_address(self, proxy: Optional[Proxy] = None) -> str:
        # 429 "Rate limited (free)" and 403 "country ... not allowed" are
        # properties of the calling exit, not of the service. Both are answered
        # by routing through a different exit, so they raise MailRouteBlocked
        # and the attempt moves to the next proxy. Direct (no proxy) is kept
        # for `recover`, where there is no exit to route through, but it is
        # not on the registration path -- this machine's IP is rate-limited.
        #
        # A transport failure here is the exit's, but it is also the exit's
        # only job: it was picked by a probe that now includes the mailbox
        # host, so this means the tunnel died between probe and use.
        route = self._route(proxy)
        last = None
        for attempt in range(3):
            try:
                r = self._session().post(f"{self.BASE}/v2/inbox/create",
                                         json={}, timeout=25, proxies=route)
            except RequestException as e:
                raise MailRouteBlocked(
                    f"tempmail.lol: route dead ({type(e).__name__}: "
                    f"{str(e)[:90]})")
            if r.status_code in (200, 201):
                return self._accept(r.json())
            last = f"http {r.status_code}: {r.text[:140]}"
            if r.status_code == 429:
                wait_backoff(1.5 * (attempt + 1))
                continue
            if r.status_code == 403:
                raise MailRouteBlocked(f"tempmail.lol: {last}")
            if r.status_code >= 500:
                raise TempMailError(f"tempmail.lol create: {last}")
            raise MailRouteBlocked(f"tempmail.lol: {last}")
        raise MailRouteBlocked(f"tempmail.lol: still throttled on this exit: {last}")

    def get_messages(self, email: str,
                     proxy: Optional[Proxy] = None) -> list:
        with self._lock:
            tok = self._tokens.get(email)
        if not tok:
            raise TempMailError(f"tempmail.lol: no token for {email}")
        url = f"{self.BASE}/v2/inbox"
        r = self._session().get(url, params={"token": tok}, timeout=25,
                                proxies=self._route(proxy))
        if r.status_code != 200:
            raise TempMailError(f"tempmail.lol inbox: http {r.status_code}")
        data = r.json() or {}
        out = []
        for m in data.get("emails") or []:
            out.append({
                "subject": m.get("subject") or "",
                "text": m.get("body") or "",
                "html": m.get("body") or "",
            })
        return out


class DropMailBackend(MailBackend):
    """dropmail.me -- GraphQL sessions, authenticated by token in the path.

    Shape of the service, as measured against the live API:

      mutation introduceSession -> {id, expiresAt, addresses:[{address}]}
      query    session(id:)     -> {mails:[{headerSubject, text, html, ...}]}

    One session yields one address on a rotating domain (`dropmail.me`,
    `emlpro.com`) and lives ten minutes -- comfortably longer than the 5-minute
    poll timeout, and short enough that a leaked address is worthless.

    Two things this backend must not do:

      * treat an HTTP 429 as the provider being down. The free tier quotas the
        token, not the exit, so a 429 after retries is reported as a route
        problem and burns a proxy exactly like tempmail.lol's per-IP quota.
      * cache the session id anywhere but memory. The id *is* the mailbox; on
        restart it is gone, and a stranded account is recovered through the
        sign-in form, not through the inbox.
    """

    name = "dropmail.me"
    CREATE = ("mutation { introduceSession { id expiresAt "
              "addresses { address } } }")
    POLL = ("query ($id: ID!) { session(id: $id) { mails { headerSubject "
            "text html sanitizedHtml raw fromAddr receivedAt } } }")

    _session_headers = {
        "User-Agent": USER_AGENT,
        "Content-Type": "application/json",
    }

    def __init__(self):
        self._tl = threading.local()
        self._ids = {}
        self._lock = threading.Lock()

    def adopt(self, address: str, sid: str) -> None:
        """Take ownership of a session the proxy probe created.

        The probe already paid for this mailbox; creating a second one for the
        same attempt would spend two units of a per-token free-tier quota for
        one account.
        """
        with self._lock:
            self._ids[address] = sid

    @property
    def url(self) -> str:
        return f"{DROPMAIL_API}/{DROPMAIL_TOKEN}"

    def _graphql(self, query: str, variables=None,
                 proxy: Optional[Proxy] = None) -> dict:
        route = self._route(proxy)
        payload = {"query": query}
        if variables:
            payload["variables"] = variables
        last = None
        for attempt in range(3):
            try:
                r = self._session().post(self.url, json=payload, timeout=25,
                                         proxies=route)
            except RequestException as e:
                raise MailRouteBlocked(
                    f"dropmail.me: route dead ({type(e).__name__}: "
                    f"{str(e)[:90]})")
            if r.status_code == 429:
                last = f"429 {r.text[:100]}"
                wait_backoff(1.5 * (attempt + 1))
                continue
            if r.status_code == 403:
                raise MailRouteBlocked(f"dropmail.me: 403 {r.text[:100]}")
            if r.status_code >= 500:
                raise TempMailError(f"dropmail.me: http {r.status_code}")
            if r.status_code != 200:
                raise MailRouteBlocked(f"dropmail.me: http {r.status_code} "
                                       f"{r.text[:100]}")
            data = r.json() or {}
            if data.get("errors"):
                # GraphQL answers 200 with an errors array; the message is the
                # only signal, and a rate-limit sentence here is still a quota,
                # not a dead provider.
                msg = json.dumps(data["errors"])[:160]
                if "rate" in msg.lower() or "limit" in msg.lower():
                    raise MailRouteBlocked(f"dropmail.me: {msg}")
                raise TempMailError(f"dropmail.me: {msg}")
            return data.get("data") or {}
        raise MailRouteBlocked(f"dropmail.me: still throttled: {last}")

    def create_address(self, proxy: Optional[Proxy] = None) -> str:
        data = self._graphql(self.CREATE, proxy=proxy)
        sess = data.get("introduceSession") or {}
        addrs = sess.get("addresses") or []
        address = (addrs[0] or {}).get("address") if addrs else None
        if not address or not sess.get("id"):
            raise TempMailError(f"dropmail.me create: unexpected {data!r}"[:300])
        with self._lock:
            self._ids[address] = sess["id"]
        return address

    def get_messages(self, email: str,
                     proxy: Optional[Proxy] = None) -> list:
        with self._lock:
            sid = self._ids.get(email)
        if not sid:
            raise TempMailError(f"dropmail.me: no session for {email}")
        data = self._graphql(self.POLL, {"id": sid}, proxy=proxy)
        sess = data.get("session")
        if not sess:
            raise TempMailError("dropmail.me: session expired")
        out = []
        for m in sess.get("mails") or []:
            html = m.get("html") or m.get("sanitizedHtml") or m.get("raw") or ""
            out.append({
                "subject": m.get("headerSubject") or "",
                "text": m.get("text") or "",
                "html": html,
            })
        return out


# ---- probe handoff -------------------------------------------------------
#
# The two-leg proxy probe creates a real dropmail session as its second leg,
# because that is the only test that predicts the chain: measured over 40 exits,
# an authenticated *read* query answers 200 on four exits whose actual mutation
# then dies on the next connection, and a first POST dies on three others whose
# second one succeeds. A plain GET is worse still -- it proves nothing about the
# POST path.
#
# So the probe runs the mutation and keeps the mailbox. The worker that gets
# that exit takes the session instead of opening a second one: one unit of a
# per-token free-tier quota per account, and a mailbox already proven to be
# reachable through the exit that is about to use it.
_SESSIONS: dict = {}
_SESSIONS_LOCK = threading.Lock()
SESSION_TTL_S = 480          # the service's own limit is 600s; leave a margin


def offer_session(host_port: str, address: str, sid: str) -> None:
    with _SESSIONS_LOCK:
        _SESSIONS[host_port] = (time.monotonic(), address, sid)


def take_session(host_port: str):
    """Returns (address, session_id) or None. Consumed once."""
    with _SESSIONS_LOCK:
        got = _SESSIONS.pop(host_port, None)
    if not got:
        return None
    born, address, sid = got
    if time.monotonic() - born > SESSION_TTL_S:
        return None
    return address, sid


def probe_mailbox(p, timeout_ms: int):
    """Create a dropmail session through `p`; returns (latency, address, sid).

    `None` means the tunnel could not carry the request -- the exit is dead for
    this workflow. An HTTP answer of any status means the tunnel works: a 429 or
    a 403 is the provider's opinion of the token or the exit's IP, and the chain
    has its own handling for that. In that case the tuple carries no address and
    the worker falls back to `create_address`, which raises the proper error.
    """
    t0 = time.monotonic()
    try:
        r = requests.post(f"{DROPMAIL_API}/{DROPMAIL_TOKEN}",
                          json={"query": DropMailBackend.CREATE},
                          proxies=p.req_proxies(),
                          timeout=timeout_ms / 1000.0,
                          headers={"User-Agent": USER_AGENT,
                                   "Content-Type": "application/json"})
    except Exception:
        return None
    lat = time.monotonic() - t0
    if r.status_code != 200:
        return lat, None, None
    try:
        data = r.json() or {}
    except ValueError:
        return lat, None, None
    sess = (data.get("data") or {}).get("introduceSession") or {}
    addrs = sess.get("addresses") or []
    address = (addrs[0] or {}).get("address") if addrs else None
    if not address or not sess.get("id"):
        return lat, None, None
    return lat, address, sess["id"]


def probe_mail_host(name: str, p, timeout_ms: int):
    """Cheap reachability of the mailbox backend this provider actually uses.

    Dropmail is the historical default and its session probe is worth the
    round-trip.  Every other backend is checked with a plain GET: the point is
    whether this exit can carry the request, not whether a mailbox is free.
    """
    if name.startswith("dropmail"):
        return probe_mailbox(p, timeout_ms)
    t0 = time.monotonic()
    try:
        r = requests.get(TEMPMAIL_BASE if name.startswith("temp.tf") else name,
                         proxies=p.req_proxies(),
                         timeout=timeout_ms / 1000.0,
                         headers={"User-Agent": USER_AGENT})
    except Exception:
        return None
    return time.monotonic() - t0, None, None


class TempTFBackend(MailBackend):
    """temp.tf -- documented API, but its locals collide on TokenHarbor."""

    name = "temp.tf"
    PROVIDERS = ["gmail", "outlook", "hotmail"]

    _session_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}

    def __init__(self, providers=None):
        self.base = TEMPMAIL_BASE.rstrip("/")
        self.providers = list(providers) if providers else list(self.PROVIDERS)
        self._tl = threading.local()
        self._i = 0
        self._lock = threading.Lock()

    def _params(self) -> dict:
        with self._lock:
            prov = self.providers[self._i % len(self.providers)]
            self._i += 1
        if prov == "gmail":
            # Dots and a plus-tag: a fresh local part on a shared inbox that
            # sites treat as a normal Gmail address.
            return {"dot": "1", "plus": "1", "providers": "gmail"}
        return {"plus": "1", "providers": prov}

    def create_address(self, proxy: Optional[Proxy] = None) -> str:
        r = self._session().get(f"{self.base}/api/account",
                                params=self._params(), timeout=20,
                                proxies=self._route(proxy))
        if r.status_code != 200:
            raise TempMailError(f"temp.tf create: http {r.status_code}")
        email = (r.json() or {}).get("email")
        if not email or "@" not in str(email):
            raise TempMailError(f"temp.tf create: unexpected {r.text[:200]}")
        return str(email)

    def get_messages(self, email: str,
                     proxy: Optional[Proxy] = None) -> list:
        r = self._session().post(f"{self.base}/api/check",
                                 json={"email": email}, timeout=20,
                                 proxies=self._route(proxy))
        if r.status_code != 200:
            raise TempMailError(f"temp.tf check: http {r.status_code}")
        data = r.json()
        msgs = data.get("data") if isinstance(data, dict) else data
        if not isinstance(msgs, list):
            raise TempMailError(f"temp.tf check: unexpected {str(data)[:200]}")
        return msgs


# Address creation is paced globally: the free mailbox APIs police bursts per
# caller, and a burst of 12 workers is exactly a burst. This is a pacing sleep,
# not a poll -- the poll sleep is separate.
_MAIL_PACE_LOCK = threading.Lock()
_MAIL_LAST_CREATE = [0.0]
MAIL_CREATE_MIN_INTERVAL = 0.5


def _mail_create_pace() -> None:
    with _MAIL_PACE_LOCK:
        delta = time.monotonic() - _MAIL_LAST_CREATE[0]
        if delta < MAIL_CREATE_MIN_INTERVAL:
            time.sleep(MAIL_CREATE_MIN_INTERVAL - delta)
        _MAIL_LAST_CREATE[0] = time.monotonic()


class TempMailClient:
    """Facade over the backend chain: first one that yields an address wins.

    Two failure kinds, and the difference is what keeps a parallel run alive:

      * `MailRouteBlocked` -- this exit cannot use the provider right now
        (429 per-IP quota, 403 Tor/country, dead tunnel). The proxy is the
        problem, so the caller retires it and retries on the next one.
      * `TempMailError` -- the provider itself is out. Retrying on other exits
        cannot help; three of these in a row stop the run.

    A backend that keeps failing globally is retired for the run so it stops
    costing a round-trip on every attempt.
    """

    RETIRE_AFTER = 3          # consecutive failures -> park it
    PARK_SECONDS = 180.0      # a quota refills; parking, not burial
    RETIRE_TOTAL = 9          # this many failures -> out for the run

    def __init__(self, order=None):
        self.backends = []
        names = list(order) if order else list(MAIL_BACKEND_ORDER)
        for name in names:
            base, _, sub = name.partition(":")
            if base == "dropmail":
                self.backends.append(DropMailBackend())
            elif base == "mailtm":
                self.backends.append(MailTMBackend())
            elif base == "mailgw":
                self.backends.append(MailGWBackend())
            elif base == "tempmail_lol":
                self.backends.append(TempMailLolBackend())
            elif base == "temp.tf":
                # `temp.tf:gmail` pins the upstream mailbox provider; a bare
                # `temp.tf` keeps the rotating default.
                self.backends.append(
                    TempTFBackend(providers=[sub] if sub else None))
        self._owner = {}
        self._dead = set()
        self._parked = {}
        self._failures = {}
        self._totals = {}
        self._lock = threading.Lock()

    def _live(self) -> list:
        now = time.monotonic()
        with self._lock:
            parked = dict(self._parked)
            dead = set(self._dead)
        live = [b for b in self.backends
                if b.name not in dead and parked.get(b.name, 0.0) <= now]
        if live:
            return live
        # Every backend is resting.  A long run cannot spin here waiting for a
        # cooldown: take whichever one is closest to coming back and let it
        # answer.  A real failure on it just re-parks it.
        with self._lock:
            resting = [b for b in self.backends if b.name not in self._dead]
        if not resting:
            return []
        return [min(resting, key=lambda b: parked.get(b.name, 0.0))]

    def _note_backend(self, name: str, ok: bool) -> None:
        """Park a failing backend, do not bury it.

        A 429 is a quota and quotas refill.  Retiring dropmail for the rest of
        the run after three early failures sent a 20-worker run onto temp.tf's
        shared gmail/outlook bases for hours, where the site answers "this
        email is already on board" once the base has been used.  Park it, and
        only take it out of the chain for good once it has proven dead.
        """
        event = ""
        with self._lock:
            if ok:
                self._failures[name] = 0
                self._parked.pop(name, None)
                return
            n = self._failures.get(name, 0) + 1
            self._failures[name] = n
            total = self._totals.get(name, 0) + 1
            self._totals[name] = total
            if total >= self.RETIRE_TOTAL:
                self._dead.add(name)
                event = (f"MAIL_BACKEND_RETIRED: {name} failed {total}x "
                         "-> out for the run")
            elif n >= self.RETIRE_AFTER:
                self._parked[name] = time.monotonic() + self.PARK_SECONDS
                event = (f"MAIL_BACKEND_PARKED: {name} failed {n}x in a row "
                         f"-> back in {self.PARK_SECONDS:.0f}s")
        if event:
            log_raw(event)

    def create_address(self, proxy: Optional[Proxy] = None) -> str:
        from .config import MAIL_DIRECT

        # A probe-created mailbox is already paid for and already proven to be
        # reachable through this exit. Consume it before spending another unit
        # of the provider's per-token quota.
        if proxy is not None:
            got = take_session(proxy.host_port)
            if got:
                address, sid = got
                drop = next((b for b in self.backends
                             if isinstance(b, DropMailBackend)), None)
                if drop is not None:
                    drop.adopt(address, sid)
                    self._note_backend(drop.name, True)
                    with self._lock:
                        self._owner[address] = drop
                    log_raw(f"MAIL {drop.name} -> {address} (from probe)")
                    return address

        # Direct first: mailbox hosts do not care which exit opened the
        # mailbox, and routing them through a slow tunnel turned a working exit
        # into a dead account (page OK, precheck OK, both mail backends failed
        # on the same exit).  The exit stays as a fallback for a blocked local
        # route.
        routes = []
        if MAIL_DIRECT or proxy is None:
            routes.append((None, "direct"))
        if proxy is not None:
            routes.append((proxy, "exit"))

        last_route: Optional[MailRouteBlocked] = None
        for route, label in routes:
            try:
                return self._create_on(route)
            except MailRouteBlocked as e:
                last_route = e
                log_raw(f"MAIL_ROUTE: {label} unusable ({str(e)[:110]})")
                continue
        raise last_route or TempMailError("no mail route configured")

    def _create_on(self, route: Optional[Proxy]) -> str:
        route_errors = []
        hard_errors = []
        for backend in self._live():
            _mail_create_pace()
            try:
                email = backend.create_address(route)
            except MailRouteBlocked as e:
                route_errors.append(f"{backend.name}: {str(e)[:110]}")
                # Every backend shares this route, so a route failure will
                # repeat on the next one -- and hopping to another backend
                # after a route failure cost a real run: tempmail.lol was
                # unreachable through the exit, the client fell through to
                # mail.tm, and four attempts went out on euploading.com
                # addresses that TokenHarbor answers with Turnstile at submit.
                break
            except (TempMailError, RequestException) as e:
                hard_errors.append(f"{backend.name}: {str(e)[:110]}")
                self._note_backend(backend.name, False)
                continue
            self._note_backend(backend.name, True)
            with self._lock:
                self._owner[email] = backend
            log_raw(f"MAIL {backend.name} -> {email}")
            return email

        # Route trouble on every backend is the common case with a bad exit,
        # and it is the case that must not kill the run.
        if route_errors and not hard_errors:
            raise MailRouteBlocked("no usable mail route: "
                                   + "; ".join(route_errors[-3:]))
        raise TempMailError("all mail backends failed: "
                            + "; ".join((hard_errors + route_errors)[-4:]))

    def get_messages(self, email: str,
                     proxy: Optional[Proxy] = None,
                     is_cancelled=None) -> list:
        from .config import MAIL_DIRECT

        # The poller asks once per cycle and the HTTP timeout bounds a single
        # call, so checking here is enough to make a 5-minute wait responsive:
        # the next request is never sent after a stop.
        if is_cancelled is not None and is_cancelled():
            from .errors import TaskCancelled

            raise TaskCancelled("mail-poll")
        with self._lock:
            backend = self._owner.get(email)
        if backend is None:
            raise TempMailError(f"no backend owns {email}")
        # An address is bound to the provider, not to the exit that opened it.
        # Polling through a tunnel that died in the meantime loses an account
        # whose verification mail already arrived.
        return backend.get_messages(email, None if MAIL_DIRECT else proxy)

    def note_refused(self, email: str) -> None:
        """The target refused an address this backend minted.

        temp.tf serves shared gmail/outlook/hotmail bases, and the target
        canonicalizes those: once the base has an account, every later address
        made from it reads "this email is already on board".  Counting the
        refusal through the same parking path lets the chain fall through to a
        backend that can still produce fresh addresses.
        """
        with self._lock:
            backend = self._owner.get(email)
            name = backend.name if backend is not None else None
        if name is not None:
            self._note_backend(name, ok=False)

    def mark_blocked(self, email: str) -> None:
        with self._lock:
            backend = self._owner.get(email)
            if backend is None:
                return
            already = backend.name in self._dead
            self._dead.add(backend.name)
        if not already:
            log_raw(f"MAIL_DOMAIN_BLOCKED: {backend.name} dropped for this run")


def extract_verify_link(msgs: list) -> Optional[str]:
    for m in reversed(msgs):  # newest first
        text = m if isinstance(m, str) else json.dumps(m, ensure_ascii=False)
        mt = VERIFY_LINK_RE.search(text)
        if mt:
            return mt.group(0)
    return None
