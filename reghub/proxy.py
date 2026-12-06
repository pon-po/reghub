# language: Python, file: reghub/proxy.py
"""Proxy layer: parsing, two-leg liveness probe, rotating pool.

The probe is provider-agnostic now.  `probe()` asks a provider object for its
two legs (`page_leg` + `mailbox_leg`) instead of hard-coding TokenHarbor's
signup URL and dropmail mutation here.
"""

import concurrent.futures as cf
import os
import socket
import struct
import threading
import time
from dataclasses import dataclass
from typing import List
from typing import Optional
from typing import Tuple
from urllib.parse import quote

from . import health
from .health import DEAD_TTL, SLOW_TTL
from .config import (
    BLOCK_TTL_S, HARVEST_PAUSE_S, KEEP_GOING, PROBE_TIMEOUT_MS, PROXY_BATCH,
    USED_PROXY_FILE,
)
from .log import log_raw

# Concurrent probes.  Was 32 while the log claimed "250 in parallel": the
# message lied and a batch of dead exits took eight timeout waves instead of
# four.  Each probe is a sequential pair of legs now, so this is the real
# number of sockets the pool opens at once.
PROBE_THREADS = 64

# Stage-one handshake budget.  Long enough for a slow TCP handshake, short
# enough that 250 corpses cost one wave instead of a page timeout each.
# Free SOCKS5 exits are slow to *establish*, not to carry: measured on exits
# that then load the 150 KB signup page fine -- 12 s before the method-selection
# reply, 15 s before the accept, 6 s for the CONNECT.  A 4 s budget here threw
# away every live exit in the feed, which is why a 250-row harvest produced no
# proxy at all.  Closed ports still refuse instantly, so this only costs time on
# the stalls.
TUNNEL_TIMEOUT_S = 20.0

# ============================== PROXIES ==============================


@dataclass
class Proxy:
    scheme: str
    host: str
    port: int
    user: Optional[str] = None
    pw: Optional[str] = None
    raw: str = ""

    @property
    def host_port(self) -> str:
        return f"{self.host}:{self.port}"

    def display(self) -> str:
        # Credentials are never shown in logs or Telegram cards.
        return f"{self.scheme}://{self.host_port}"

    def requests_url(self) -> str:
        scheme = "socks5h" if self.scheme.startswith("socks") else self.scheme
        if self.user:
            pw = quote(self.pw or "", safe="")
            return f"{scheme}://{quote(self.user, safe='')}:{pw}@{self.host_port}"
        return f"{scheme}://{self.host_port}"

    def req_proxies(self) -> dict:
        url = self.requests_url()
        return {"http": url, "https": url}


@dataclass
class DirectExit:
    """A provider that talks to its own API from this machine.

    It satisfies the small surface the engine uses (`display`, `host_port`,
    `req_proxies`) so a no-proxy provider runs through the same code path
    without a fake SOCKS5 row or a branch in the engine.
    """

    raw: str = "direct"

    @property
    def host_port(self) -> str:
        return "direct"

    def display(self) -> str:
        return "direct"

    def req_proxies(self):
        return None


class DirectPool:
    """Stand-in for `ProxyPool` when the provider needs no exit.

    `remaining()` is deliberately large: for a direct provider the stop
    condition is the account target, not a proxy count, and `take()` never
    waits on a probe.
    """

    batch = 0

    def __init__(self):
        self.current = None

    def take(self) -> DirectExit:
        return DirectExit()

    def give_back(self, p) -> None:
        return None

    def discard(self, p) -> None:
        return None

    def remaining(self) -> int:
        return 1_000_000

    def stats(self) -> str:
        return "direct (no proxy)"


def parse_proxy_line(line: str) -> Optional[Proxy]:
    line = line.strip().lstrip("\ufeff")  # PowerShell wrote lists carry a BOM
    # A snapshot row carries its rank inline (`host:port  # uptime=99.8 ...`)
    # and the farm writes that file itself.  Leaving the suffix on makes the
    # port unparsable, so the cached list after a failed CDN fetch read back as
    # zero exits and the run died pool-exhausted instead of degrading.
    line = line.split("#", 1)[0].strip()
    if not line:
        return None
    scheme = "socks5"
    rest = line
    if "://" in line:
        scheme, rest = line.split("://", 1)
    scheme = scheme.lower()
    if not scheme.startswith("socks5"):
        return None  # SOCKS5 only
    user = pw = None
    if "@" in rest:
        cred, hostport = rest.rsplit("@", 1)
        if ":" in cred:
            user, pw = cred.split(":", 1)
        else:
            user = cred
    else:
        hostport = rest
    if hostport.count(":") != 1:
        return None
    host, port_s = hostport.split(":")
    try:
        port = int(port_s)
    except ValueError:
        return None
    return Proxy(scheme=scheme, host=host, port=port, user=user, pw=pw, raw=line)


def load_proxies(path: str) -> List[Proxy]:
    """Unique exits from a list file.

    Deduplicated by host, not just host:port.  Free lists repeat one box on
    several ports (45.66.156.107:2080/2082/2090), and the reputation that gets
    a signup refused belongs to the address, so the extra ports are the same
    burnt exit wearing a different number.
    """
    if not os.path.exists(path):
        raise SystemExit(f"proxy file not found: {path}")
    out: List[Proxy] = []
    seen_ports = set()
    seen_hosts = set()
    with open(path, encoding="utf-8") as f:
        for line in f:
            p = parse_proxy_line(line)
            if not p or p.host_port in seen_ports or p.host in seen_hosts:
                continue
            seen_ports.add(p.host_port)
            seen_hosts.add(p.host)
            out.append(p)
    return out


def load_used(path: str = USED_PROXY_FILE) -> set:
    """Exits already handed to a worker in an earlier run."""
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8", errors="replace") as f:
        return {line.strip() for line in f
                if line.strip() and not line.startswith("#")}


def mark_used(p: Proxy, path: str = USED_PROXY_FILE) -> None:
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(p.host_port + "\n")
    except OSError:
        pass


def _default_provider():
    """Lazy default: the registry's first provider, not a hard-coded URL."""
    from .providers.registry import all_providers

    providers = all_providers()
    if not providers:
        raise RuntimeError("no providers registered")
    return providers[0]()


def probe(p: Proxy, timeout_ms: int = PROBE_TIMEOUT_MS,
          provider=None) -> Optional[float]:
    """Latency in seconds if this exit passes both provider legs, else None.

    Leg 1 is the provider's own opening request; leg 2 is its mailbox
    mutation.  The provider decides what those are.
    """
    hooks = provider or _default_provider()
    return hooks.probe(p, timeout_ms)


def tunnel_ok(p: Proxy, host: str, port: int,
              timeout_s: float = TUNNEL_TIMEOUT_S) -> bool:
    """Cheap SOCKS5 pre-filter: does this exit speak the protocol at all?

    A dead exit costs the full `page_leg` budget (15 s of TLS connect) to
    reject.  A handshake costs `TUNNEL_TIMEOUT_S` and throws out the same
    corpse, so a 250-row batch of mostly dead exits finishes in seconds
    instead of minutes.  Authenticated exits are let through unprobed --
    negotiating a username here would duplicate `requests`' SOCKS layer.
    """
    if p.user:
        return True
    try:
        s = socket.create_connection((p.host, p.port), timeout=timeout_s)
    except OSError:
        return False
    try:
        s.settimeout(timeout_s)
        s.sendall(b"\x05\x01\x00")
        head = s.recv(2)
        if len(head) < 2 or head[0] != 5 or head[1] != 0:
            return False
        # ATYP 3 (domain): the exit resolves the name, same as `socks5h`.
        name = host.encode("idna")
        s.sendall(b"\x05\x01\x00\x03" + bytes([len(name)]) + name
                  + struct.pack("!H", port))
        rep = s.recv(4)
        return len(rep) == 4 and rep[0] == 5 and rep[1] == 0
    except OSError:
        return False
    finally:
        try:
            s.close()
        except OSError:
            pass


def _endpoint(hooks) -> Tuple[str, int]:
    """Where the tunnel must go for the provider's own opening request."""
    try:
        return hooks.probe_endpoint()
    except Exception:
        return "1.1.1.1", 443


def probe_batch(batch: List[Proxy], timeout_ms: int = PROBE_TIMEOUT_MS,
                provider=None, refused: Optional[set] = None) -> List[Tuple[float, Proxy]]:
    """Probe candidates in parallel; return survivors, fastest first.

    Two stages: a short SOCKS5 handshake, then the provider's two real legs
    only for the exits that survived it.  Stage one is what keeps a dead list
    from costing a full timeout per row.

    `refused`, when passed, collects the host:ports the handshake turned away.
    Those are corpses and earn the long bench; an exit that spoke SOCKS5 and
    then stalled on the page is throttled, not gone.
    """
    if not batch:
        return []
    hooks = provider or _default_provider()
    open_tunnels = batch
    if all(isinstance(p, Proxy) for p in batch):
        host, port = _endpoint(hooks)
        workers = min(PROBE_THREADS, max(1, len(batch)))
        with cf.ThreadPoolExecutor(max_workers=workers) as ex:
            flags = list(ex.map(lambda p: tunnel_ok(p, host, port), batch))
        open_tunnels = [p for p, ok in zip(batch, flags) if ok]
        if refused is not None:
            refused.update(p.host_port for p, ok in zip(batch, flags) if not ok)
        if not open_tunnels:
            return []

    live: List[Tuple[float, Proxy]] = []
    workers = min(PROBE_THREADS, max(1, len(open_tunnels)))
    with cf.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(probe, p, timeout_ms, hooks): p
                for p in open_tunnels}
        for fut in cf.as_completed(futs):
            try:
                lat = fut.result()
            except Exception:
                lat = None
            if lat is not None:
                live.append((lat, futs[fut]))
    live.sort(key=lambda pair: pair[0])
    return live


def check_one(p: Proxy, timeout_ms: int = PROBE_TIMEOUT_MS):
    """UI helper: (ok, latency_seconds, error)."""
    from .log import log_raw

    t0 = time.monotonic()
    try:
        lat = probe(p, timeout_ms)
    except Exception as e:
        return False, None, f"{type(e).__name__}: {str(e)[:120]}"
    if lat is None:
        return False, None, "probe failed"
    log_raw(f"PROXY_CHECK {p.display()} {lat:.2f}s")
    return True, lat, ""


class ProxyPool:
    """Lazy pool: probe a batch, serve its best, repeat."""

    def __init__(self, source: List[Proxy], batch: int = PROXY_BATCH,
                 timeout_ms: int = PROBE_TIMEOUT_MS, provider=None,
                 harvest=None, keep_going: bool = False,
                 should_stop=None):
        self._src = list(source)
        self.batch = max(1, batch)
        self.timeout_ms = timeout_ms
        self.provider = provider
        self._i = 0
        self._ready: List[Tuple[float, Proxy]] = []
        self._reuse: List[Proxy] = []
        self._busy = set()
        self._lock = threading.Lock()
        self._probe_lock = threading.Lock()
        self.probed = 0
        self.dead = 0
        self.skipped = 0
        self.harvested = 0
        self.laps = 0
        self.current: Optional[Proxy] = None
        # Health is per exit and per /24, kept between runs: without it every
        # batch re-probes the same 250 corpses and picks the same three burned
        # addresses the site already refused.
        self.health = health.store()
        self.harvest = harvest
        self.keep_going = keep_going
        self.should_stop = should_stop
        if keep_going:
            log_raw(f"PROXY_HEALTH: {self.health.stats()}")

    def _chunk(self) -> List[Proxy]:
        chunk = self._src[self._i:self._i + self.batch]
        self._i += len(chunk)
        return chunk

    def _refill(self) -> bool:
        lapped = False
        with self._probe_lock:
            while True:
                with self._lock:
                    if self._ready:
                        return True
                    chunk = self._chunk()
                    if not chunk and self._src and not lapped:
                        # One lap of the list is not a run.  The site's cap
                        # clears hourly and a tunnel's rest expires, so a row
                        # refused at 10:00 deserves another look at 11:00 --
                        # and `replenish` will not re-add a host the pool
                        # already holds, so without this a consumed list can
                        # only ever spin in place.
                        lapped = True
                        self.laps += 1
                        self._i = 0
                        chunk = self._chunk()
                        log_raw(f"PROXY_LAP {self.laps}: back to the head of "
                                f"{len(self._src)} rows")
                    left = max(0, len(self._src) - self._i)
                if not chunk:
                    return False
                skippable = [p for p in chunk
                             if not self.health.usable(p.host_port)]
                chunk = [p for p in chunk if self.health.usable(p.host_port)]
                refused: set = set()
                with self._lock:
                    self.skipped += len(skippable)
                if not chunk:
                    log_raw(f"PROXY_PROBE: {len(skippable)} candidates skipped "
                            f"(dead or cooling) ({left} left)")
                    continue
                log_raw(f"PROXY_PROBE: {len(chunk)} candidates, "
                        f"{min(PROBE_THREADS, len(chunk))} threads "
                        f"(timeout={self.timeout_ms}ms, {left} left)"
                        + (f", {len(skippable)} cooling" if skippable else ""))
                live = probe_batch(chunk, self.timeout_ms, self.provider,
                                   refused=refused)
                seen_live = set()
                for lat, p in live:
                    self.health.mark_alive(p.host_port, lat)
                    seen_live.add(p.host_port)
                for p in chunk:
                    if p.host_port not in seen_live:
                        # Refused the handshake -> a corpse, bench it for the
                        # long TTL.  Spoke SOCKS5 and stalled on the page ->
                        # throttled; a short rest, or 250 slow-but-live exits
                        # disappear for six hours on the first run of the day.
                        ttl = DEAD_TTL if p.host_port in refused else SLOW_TTL
                        self.health.mark_dead(p.host_port, "probe failed", ttl)
                with self._lock:
                    self.probed += len(chunk)
                    self.dead += len(chunk) - len(live)
                    for lat, p in live:
                        self._ready.append((lat, p))
                    if live:
                        self._ready.sort(key=lambda pair: pair[0])
                        log_raw(f"PROXY_PROBE: {len(live)}/{len(chunk)} alive, "
                                f"best {live[0][0]:.2f}s "
                                f"({self._ready[0][1].display()})")
                        return True

    def replenish(self) -> int:
        """Pull fresh candidates from the live sources into the tail."""
        if self.harvest is None:
            return 0
        try:
            fresh = self.harvest()
        except Exception as e:
            log_raw(f"PROXY_HARVEST_FAILED: {type(e).__name__}: {str(e)[:160]}")
            return 0
        with self._lock:
            known = {p.host_port for p in self._src}
            add = [p for p in fresh
                   if p.host_port not in known
                   and self.health.usable(p.host_port)]
            self._src.extend(add)
            self.harvested += len(add)
            left = len(self._src) - self._i
        log_raw(f"PROXY_HARVEST: {len(add)} usable of {len(fresh)} fetched "
                f"({left} queued)")
        return len(add)

    def take(self) -> Proxy:
        from .log import log_raw

        while True:
            with self._lock:
                if self._reuse:
                    p = self._reuse.pop()
                    self._busy.add(p.host_port)
                    self.current = p
                    mark_used(p)
                    return p
                if self._ready:
                    lat, p = self._ready.pop(0)
                    self._busy.add(p.host_port)
                    self.current = p
                    log_raw(f"PROXY_PICK {p.display()} {lat:.2f}s")
                    mark_used(p)
                    return p
            if not self._refill():
                from .errors import ProxyPoolExhausted

                if not self.keep_going:
                    raise ProxyPoolExhausted()
                if self.should_stop is not None and self.should_stop():
                    raise ProxyPoolExhausted()
                if not self.replenish():
                    log_raw(f"PROXY_WAIT: list is dry, harvesting again in "
                            f"{HARVEST_PAUSE_S:.0f}s ({self.health.stats()})")
                    time.sleep(HARVEST_PAUSE_S)

    def block(self, p: Proxy, reason: str = "") -> None:
        """The site refused this network: rest the exit and its /24."""
        self.health.mark_blocked(p.host_port, reason or "network blocked",
                                 BLOCK_TTL_S)
        self.discard(p)

    def bury(self, p: Proxy, reason: str = "") -> None:
        """The tunnel itself is gone: no point re-probing it this run."""
        self.health.mark_dead(p.host_port, reason or "proxy dead")
        self.discard(p)

    def give_back(self, p: Proxy) -> None:
        with self._lock:
            self._busy.discard(p.host_port)
            if p.host_port not in {q.host_port for q in self._reuse}:
                self._reuse.append(p)

    def discard(self, p: Proxy) -> None:
        with self._lock:
            self._busy.discard(p.host_port)
            if self.current and self.current.host_port == p.host_port:
                self.current = None

    def remaining(self) -> int:
        with self._lock:
            return (len(self._ready) + len(self._reuse)
                    + max(0, len(self._src) - self._i))

    def stats(self) -> str:
        with self._lock:
            return (f"probed={self.probed} dead={self.dead} "
                    f"skipped={self.skipped} harvested={self.harvested} "
                    f"queued={len(self._ready)} reuse={len(self._reuse)} "
                    f"left={max(0, len(self._src) - self._i)}")