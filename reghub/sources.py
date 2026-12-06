# language: Python, file: reghub/sources.py
"""TokenHarbor registrar: where the proxy list comes from.

Two first-class sources, selected by `--source`:

  proxyscrape   the jsDelivr mirror of the proxyscrape SOCKS5 feed -- a JSON
                array of exits with a measured `uptime_percent`, `latency_ms`
                and `country_code`. 789 entries at the time of writing, median
                uptime 25.8%, refreshed upstream every few minutes.
  file          valid_socks5.txt (or any path), one `host:port` per line.

The remote list is the default because it is the only one that carries quality
data. A flat list is a lottery: measured on the local file, one live exit per
ten probed. The feed publishes uptime, so the probe batch can be *chosen*
rather than sampled -- ten exits at 100% uptime instead of ten random ones. Both
lists are then filtered by `used_proxies.txt`, so a burned exit is not re-tried
whichever way it arrived.

Ranking, not filtering:
  score = uptime_percent
          - 40 if the exit is outside the countries the site accepts
          - 100 if the exit is in a country the site refuses outright
  ties broken by advertised latency, then by nothing (stable order).
Penalties rather than removal: a 100% uptime HK exit still beats a dead 5% one,
and if the list ever runs dry the tail is there instead of an empty pool.
"""

import json
import os
import time
from dataclasses import dataclass
from typing import List
from typing import Optional
from typing import Sequence
from typing import Tuple

import requests

from .config import (
    COUNTRY_BLOCK_PENALTY, COUNTRY_PENALTY, PREFERRED_COUNTRIES,
    PROXY_FETCH_TIMEOUT, PROXY_LIST_URLS, PROXYSCRAPE_URL, REFUSED_COUNTRIES,
    USER_AGENT,
)
from .log import log_raw
from .proxy import Proxy, parse_proxy_line


@dataclass
class Candidate:
    """One exit plus whatever the feed claimed about it."""

    proxy: Proxy
    uptime: float = 0.0
    latency_ms: float = float("inf")
    country: str = ""

    def score(self) -> float:
        value = self.uptime
        code = (self.country or "").upper()
        if code in REFUSED_COUNTRIES:
            value -= COUNTRY_BLOCK_PENALTY
        elif code not in PREFERRED_COUNTRIES:
            value -= COUNTRY_PENALTY
        return value

    def rank_key(self) -> Tuple[float, float, str]:
        return (-self.score(), self.latency_ms, self.proxy.host_port)


# ============================== PARSING ==============================
#
# The live shape is a flat array:
#   [{"protocol":"socks5","ip":"1.2.3.4","port":1080,
#     "country_code":"NL","uptime_percent":99.7,"latency_ms":1428.4,
#     "last_checked":1795196734.5}, ...]
# Older proxyscrape dumps group by protocol instead:
#   {"socks5":[...], "http":[...]}
# Both are accepted; anything that is not SOCKS5 is dropped either way.

def _candidate(obj: dict) -> Optional[Candidate]:
    if not isinstance(obj, dict):
        return None
    proto = str(obj.get("protocol") or obj.get("type") or "socks5").lower()
    if "socks5" not in proto:
        return None
    ip = str(obj.get("ip") or obj.get("host") or "").strip()
    port = obj.get("port")
    if not ip or port in (None, ""):
        return None
    try:
        port = int(port)
    except (TypeError, ValueError):
        return None
    line = f"socks5://{ip}:{port}"
    proxy = parse_proxy_line(line)
    if proxy is None:
        return None
    return Candidate(
        proxy=proxy,
        uptime=float(obj.get("uptime_percent") or 0.0),
        latency_ms=float(obj.get("latency_ms") or float("inf")),
        country=str(obj.get("country_code") or obj.get("country") or "")[:8],
    )


def parse_payload(payload) -> List[Candidate]:
    """Normalize either feed shape into candidates, deduplicated by host:port."""
    rows: List[dict] = []
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        if isinstance(payload.get("proxies"), list):
            rows = payload["proxies"]
        else:
            for key, value in payload.items():
                if isinstance(value, list) and "socks5" in str(key).lower():
                    rows = rows + value
    out: List[Candidate] = []
    seen = set()
    for row in rows:
        cand = _candidate(row)
        if cand is None:
            continue
        if cand.proxy.host_port in seen:
            continue
        seen.add(cand.proxy.host_port)
        out.append(cand)
    return out


def rank(candidates: Sequence[Candidate]) -> List[Candidate]:
    return sorted(candidates, key=lambda c: c.rank_key())


def describe_prefixes(proxies: Sequence[object]) -> str:
    """`N /24s` -- the width that decides how many accounts a pool can carry."""
    seen = {p.host.rsplit(".", 1)[0] for p in proxies if getattr(p, "host", "")}
    return f"{len(seen)} /24s"


# ============================== FETCHING ==============================

def fetch_remote(url: str = PROXYSCRAPE_URL,
                 timeout: float = PROXY_FETCH_TIMEOUT
                 ) -> List[Candidate]:
    """Download and rank the feed. Raises on transport or shape failure."""
    log_raw(f"PROXY_SOURCE: fetching {url}")
    try:
        r = requests.get(url, timeout=timeout,
                         headers={"User-Agent": USER_AGENT,
                                  "Accept": "application/json"})
    except requests.RequestException as e:
        raise RuntimeError(f"{type(e).__name__}: {str(e)[:140]}")
    if r.status_code != 200:
        raise RuntimeError(f"http {r.status_code}")
    try:
        payload = r.json()
    except ValueError:
        raise RuntimeError("body is not JSON")
    candidates = rank(parse_payload(payload))
    if not candidates:
        raise RuntimeError("no SOCKS5 entries in the payload")
    return candidates


def cache_rows(candidates: Sequence[Candidate], path: str) -> None:
    """Persist the fetched list as plain `socks5://host:port` lines.

    Written as a normal proxy file so `--source=<path>` reads it with the same
    loader after a failed fetch -- and so `unix` tools can look at what the run
    actually had in hand.
    """
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"# proxyscrape snapshot {time.strftime('%Y-%m-%d %H:%M:%S')}"
                    f" -- {len(candidates)} ranked socks5 exits\n")
            f.write("# rank: uptime desc (country-adjusted), latency asc\n")
            for cand in candidates:
                f.write(f"{cand.proxy.scheme}://{cand.proxy.host_port}"
                        f"  # uptime={cand.uptime:g} "
                        f"latency={cand.latency_ms:g}ms "
                        f"country={cand.country or '??'}\n")
    except OSError as e:
        log_raw(f"PROXY_CACHE_FAILED: {type(e).__name__}: {e}")


def describe(candidates: Sequence[Candidate], limit: int = 3) -> str:
    if not candidates:
        return "none"
    head = ", ".join(
        f"{c.proxy.host_port}[{c.country or '??'} {c.uptime:g}%]"
        for c in candidates[:limit]
    )
    return (f"{len(candidates)} exits, top: {head}")


# ============================== SELECTION ==============================

def resolve(spec: str, local_file: str, cache_file: str
            ) -> Tuple[List[Proxy], bool]:
    """Turn a `--source` value into an ordered proxy list.

    Returns `(proxies, ranked)`. `ranked` matters because it decides the probe
    batch size: a ranked head is dense in live exits, while an unranked file is
    mostly dead and needs a wide sweep to find anything (see PROXY_BATCH*).

    `proxyscrape`  live fetch -> cache -> local file (each a real fallback, so
                   a dead CDN degrades the run instead of stopping it)
    `file`         the local list, unchanged
    anything else  treated as a URL if it has a scheme, otherwise a path
    """
    spec = (spec or "proxyscrape").strip()

    if spec.lower() in ("proxyscrape", "remote", "cdn"):
        try:
            candidates = fetch_remote()
            cache_rows(candidates, cache_file)
            ranked = rank(candidates)
            log_raw(f"PROXY_SOURCE: proxyscrape -> {describe(ranked)}")
            return [c.proxy for c in ranked], True
        except RuntimeError as e:
            log_raw(f"PROXY_SOURCE: proxyscrape failed ({e})")
            for fallback in (cache_file, local_file):
                if os.path.exists(fallback):
                    log_raw(f"PROXY_SOURCE: falling back to {fallback}")
                    return _from_file(fallback)
            raise SystemExit("no proxy source available: "
                             f"{cache_file} and {local_file} are both missing")

    if spec.lower() in ("file", "local", ""):
        return _from_file(local_file)

    if spec.lower() in ("harvest", "all", "lists"):
        # Every public list at once.  A single 548-row snapshot is dense in
        # exits but not in *prefixes*, and the site's cap is per network: the
        # width that matters for a long run is how many distinct /24s the pool
        # spans.  Re-read on every pass, so a drive that loops this source
        # keeps picking up lists that rotate underneath it.
        proxies = harvest()
        log_raw(f"PROXY_SOURCE: harvest -> {len(proxies)} socks5 exits "
                f"(unranked, {describe_prefixes(proxies)} prefixes)")
        return proxies, False

    if spec.lower().startswith(("http://", "https://")):
        try:
            candidates = fetch_remote(spec)
        except RuntimeError as e:
            raise SystemExit(f"proxy source {spec}: {e}")
        cache_rows(candidates, cache_file)
        ranked = rank(candidates)
        log_raw(f"PROXY_SOURCE: {spec} -> {describe(ranked)}")
        return [c.proxy for c in ranked], True

    return _from_file(spec)


def _from_file(path: str) -> Tuple[List[Proxy], bool]:
    from .proxy import load_proxies  # local import: proxy imports config only

    proxies = load_proxies(path)
    log_raw(f"PROXY_SOURCE: {path} -> {len(proxies)} socks5 exits (unranked)")
    return proxies, False


# ============================== LIVE HARVEST ==============================

def _fetch_lines(url: str, timeout: float = 25.0) -> List[str]:
    try:
        r = requests.get(url, headers={"User-Agent": USER_AGENT},
                         timeout=timeout)
        if r.status_code != 200:
            return []
        return r.text.splitlines()
    except Exception:
        return []


def harvest(urls: Optional[Sequence[str]] = None) -> List[Proxy]:
    """Every list, right now, deduplicated by host.

    This is what a long run feeds on.  A batch of 250 from one snapshot is
    exhausted in minutes; the lists behind it change every few minutes, and an
    exit that was saturated by another farmer an hour ago is what the hourly
    reset makes usable again.
    """
    import concurrent.futures as cf

    urls = list(urls or PROXY_LIST_URLS)
    if not urls:
        return []
    lines: List[str] = []
    with cf.ThreadPoolExecutor(max_workers=min(16, len(urls))) as ex:
        for chunk in ex.map(_fetch_lines, urls):
            lines.extend(chunk)

    out: List[Proxy] = []
    seen_hosts = set()
    for raw in lines:
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        if "://" not in s:
            s = "socks5://" + s
        proxy = parse_proxy_line(s)
        if proxy is None or proxy.host in seen_hosts:
            continue
        seen_hosts.add(proxy.host)
        out.append(proxy)
    log_raw(f"PROXY_HARVEST_SOURCE: {len(urls)} lists -> {len(out)} unique exits")
    return out