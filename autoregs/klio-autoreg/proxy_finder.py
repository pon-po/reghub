"""proxy_finder — pull free proxies and keep the ones that actually reach klio.

    python proxy_finder.py                 # test 200 socks5 + 200 http, write egress.txt
    python proxy_finder.py --limit 400 --out egress.txt --workers 200
    python proxy_finder.py --check-only    # re-test what is already in egress.txt

Sources (proxy-scraper, rebuilt hourly, best-first per the list):
    https://proxy-scraper.de/socks5.txt
    https://proxy-scraper.de/http.txt

A proxy is "good" when GET https://klio.tech/auth answers 200 with klio markup.
That filters dead hosts, TLS breakage and proxies klio already blocks.
"""
import argparse, concurrent.futures as cf, os, sys, time

UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0'
SOURCES = {
    'socks5': 'https://proxy-scraper.de/socks5.txt',
    'http': 'https://proxy-scraper.de/http.txt',
}
PROBE = 'https://klio.tech/auth'


def fetch(url, tmo=20):
    import requests
    r = requests.get(url, timeout=tmo, headers={'User-Agent': UA})
    r.raise_for_status()
    return [l.strip() for l in r.text.splitlines() if l.strip()]


def load(limit_per):
    out = []
    for kind, url in SOURCES.items():
        try:
            rows = fetch(url)
        except Exception as e:
            print(f'{kind}: source ERR {e}', flush=True)
            continue
        scheme = 'socks5h://' if kind == 'socks5' else 'http://'
        out += [scheme + r for r in rows[:limit_per]]
        print(f'{kind}: {len(rows)} listed, using {min(len(rows), limit_per)}', flush=True)
    return out


def probe(px, tmo=10):
    """Return latency in ms if the proxy reaches klio, else None."""
    import requests
    t0 = time.time()
    try:
        r = requests.get(PROBE, timeout=tmo, headers={'User-Agent': UA},
                         proxies={'http': px, 'https': px}, allow_redirects=True)
        body = r.text[:4000]
        if r.status_code == 200 and ('klio' in body.lower()):
            return int((time.time() - t0) * 1000)
    except Exception:
        pass
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description='Find free proxies that reach klio.tech')
    ap.add_argument('--limit', type=int, default=200, help='proxies per source (default 200)')
    ap.add_argument('--workers', type=int, default=150)
    ap.add_argument('--timeout', type=float, default=10.0)
    ap.add_argument('--out', default='egress.txt', help='output file (default egress.txt)')
    ap.add_argument('--keep', type=int, default=25, help='keep best N by latency (default 25)')
    ap.add_argument('--check-only', action='store_true', help='re-test proxies already in --out')
    a = ap.parse_args(argv)

    if a.check_only:
        if not os.path.exists(a.out):
            print('no file:', a.out, flush=True)
            return 1
        pool = [l.strip() for l in open(a.out, encoding='utf-8') if l.strip()]
    else:
        pool = load(a.limit)
    if not pool:
        print('no proxies to test', flush=True)
        return 1

    print(f'testing {len(pool)} proxies against {PROBE} …', flush=True)
    good = []
    with cf.ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = {ex.submit(probe, px, a.timeout): px for px in pool}
        for i, f in enumerate(cf.as_completed(futs), 1):
            px = futs[f]
            ms = f.result()
            if ms is not None:
                good.append((ms, px))
                print(f'  + {px:34} {ms}ms', flush=True)
            if i % 50 == 0:
                print(f'  … {i}/{len(pool)} tested, {len(good)} good', flush=True)

    good.sort()
    keep = good[:a.keep]
    with open(a.out, 'w', encoding='utf-8') as f:
        for _, px in keep:
            f.write(px + '\n')
    print(f'\n{len(good)} reach klio, saved best {len(keep)} -> {a.out}', flush=True)
    return 0 if keep else 2


if __name__ == '__main__':
    sys.exit(main())
