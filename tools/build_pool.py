# language: Python, file: tools/build_pool.py
"""Build good_proxies.txt using the registrar's own probe.

This used to be a second, independent validator (ipify + JS bundle + chunk
downloads) with criteria that diverged from `proxy.probe`.  The HTTP chain no
longer needs a JS bundle, so the scanner was wrong twice: it rejected exits the
chain could use and accepted exits that died on the first POST.

Now: fetch public SOCKS5 lists, dedupe, and run the exact two-leg provider
probe (`page_leg` + mailbox mutation) with `proxy.probe_batch`.  No second
source of truth.

Usage:
  python tools/build_pool.py          # default 1200 candidates
  python tools/build_pool.py 400      # cap candidates
"""

import concurrent.futures as cf
import os
import re
import sys

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from reghub.config import PROBE_TIMEOUT_MS  # noqa: E402
from reghub.providers.registry import all_providers  # noqa: E402
from reghub.proxy import parse_proxy_line, probe_batch  # noqa: E402

UA = {"user-agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/124.0.0.0 Safari/537.36"}
OUT = os.path.join(ROOT, "good_proxies.txt")
TSV = os.path.join(ROOT, "logs", "pool_ok.tsv")

SOURCES = [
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
    "https://raw.githubusercontent.com/vakhov/fresh-proxy-list/master/"
    "socks5.txt",
    "https://raw.githubusercontent.com/zloi-user/hideip.me/main/socks5.txt",
    "https://raw.githubusercontent.com/MuRongPIG/Proxy-Master/main/socks5.txt",
    "https://raw.githubusercontent.com/ErcinDedeoglu/proxies/main/proxies/"
    "socks5.txt",
]

HOSTPORT_RE = re.compile(r"^(\d{1,3}(?:\.\d{1,3}){3}):(\d{1,5})$")


def fetch_source(url: str):
    try:
        r = requests.get(url, headers=UA, timeout=25)
        if r.status_code != 200:
            return []
        return r.text.splitlines()
    except Exception:
        return []


def collect(limit: int):
    lines = []
    with cf.ThreadPoolExecutor(max_workers=min(16, len(SOURCES))) as ex:
        for result in ex.map(fetch_source, SOURCES):
            lines.extend(result)
    seen, out = set(), []
    for raw in lines:
        s = raw.strip()
        if "://" in s:
            s = s.split("://", 1)[1]
        if not HOSTPORT_RE.match(s) or s in seen:
            continue
        proxy = parse_proxy_line(f"socks5://{s}")
        if proxy is None:
            continue
        seen.add(s)
        out.append(proxy)
    print(f"[pool] sources -> {len(out)} unique socks5 exits", flush=True)
    return out[:limit]


def geo_lookup(proxies):
    """Best-effort country info; never blocks writing the pool."""
    return {}


def main() -> int:
    limit = int(sys.argv[1]) if len(sys.argv) > 1 else 1200
    os.makedirs(os.path.dirname(TSV), exist_ok=True)
    candidates = collect(limit)
    providers = all_providers()
    if not providers:
        print("[pool] no providers registered", file=sys.stderr)
        return 2
    provider = providers[0]()

    live = probe_batch(candidates, PROBE_TIMEOUT_MS, provider)
    print(f"[pool] GOOD {len(live)}/{len(candidates)}", flush=True)

    with open(OUT, "w", encoding="utf-8") as f:
        for _, proxy in live:
            f.write(proxy.host_port + "\n")
    with open(TSV, "w", encoding="utf-8") as f:
        for lat, proxy in live:
            f.write(f"{proxy.host_port}\t{lat:.2f}\n")
    print(f"[pool] wrote {len(live)} exits -> {OUT}", flush=True)
    for lat, proxy in live[:20]:
        print(f"  {proxy.host_port:<24} {lat:.2f}s", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())