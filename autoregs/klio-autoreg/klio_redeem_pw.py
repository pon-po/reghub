"""Redeem klio magic links via Playwright (real Chrome, headful).

Input:  pending.jsonl  lines {email, link, ws}
Output: sessions.jsonl {email, ws, session}

Each link is redeemed in an isolated browser context; the page URL is captured
before the context closes (page.url is not readable after close).

Egress: pass --proxies FILE (or --proxy URL) and each link is redeemed through
the next proxy in rotation — one browser per proxy, one context per link.
Playwright wants `socks5://`, so `socks5h://` is normalised automatically.

Run:
  python klio_redeem_pw.py pending.jsonl sessions.jsonl
  python klio_redeem_pw.py --chrome "D:/Chrome/chrome.exe" --headless
  python klio_redeem_pw.py --proxies egress.txt
"""
import argparse, json, os, time
from playwright.sync_api import sync_playwright

CHROME_CANDIDATES = [
    os.environ.get('CHROME_PATH'),
    r'C:/Program Files/Google/Chrome/Application/chrome.exe',
    r'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
    os.path.expanduser('~/AppData/Local/Google/Chrome/Application/chrome.exe'),
    '/usr/bin/google-chrome',
    '/usr/bin/chromium',
    '/usr/bin/chromium-browser',
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
]


def find_chrome(explicit=None):
    """explicit path > CHROME_PATH > known install locations > None (bundled chromium)."""
    for p in [explicit] + CHROME_CANDIDATES:
        if p and os.path.exists(p):
            return p
    return None


def redeem(browser, link, timeout=30.0, wait=2.5):
    """Redeem one magic link in a fresh context. Returns (session, url) or (None, None)."""
    ctx = browser.new_context()
    try:
        pg = ctx.new_page()
        pg.goto(link, wait_until='domcontentloaded', timeout=int(timeout * 1000))
        time.sleep(wait)
        url = pg.url
        for c in ctx.cookies('https://klio.tech'):
            if c['name'] == '__Secure-better-auth.session_token':
                return c['value'], url
    except Exception as e:
        print('  redeem ERR', e, flush=True)
    finally:
        try:
            ctx.close()
        except Exception:
            pass
    return None, None


def _pw_proxy(px):
    """Playwright accepts http:// and socks5:// (remote DNS). socks5h -> socks5."""
    if not px:
        return None
    p = px.strip()
    if p.startswith('socks5h://'):
        p = 'socks5://' + p[len('socks5h://'):]
    elif '://' not in p:
        p = 'http://' + p
    return {'server': p}


def load_proxies(spec, base='.'):
    """--proxy URL, or --proxies FILE (one per line). Returns [] when absent."""
    if not spec:
        return []
    if '://' in spec or ',' in spec:
        return [s.strip() for s in spec.split(',') if s.strip()]
    path = spec if os.path.exists(spec) else os.path.join(base, spec)
    if os.path.exists(path):
        return [l.strip() for l in open(path, encoding='utf-8')
                if l.strip() and not l.startswith('#')]
    return []


def run(pending='pending.jsonl', outf='sessions.jsonl', chrome=None,
        headless=False, timeout=30.0, wait=2.5, proxies=None):
    if not os.path.exists(pending):
        print('no pending file:', pending, flush=True)
        return 0
    recs = [json.loads(l) for l in open(pending, encoding='utf-8') if l.strip()]
    done = set()
    if os.path.exists(outf):
        done = {json.loads(l)['email'] for l in open(outf, encoding='utf-8') if l.strip()}

    exe = find_chrome(chrome)
    print('chrome:', exe or 'playwright bundled (python -m playwright install chromium)', flush=True)
    proxies = proxies or []
    if proxies:
        print(f'proxies: {len(proxies)} in rotation', flush=True)

    written = 0
    boxes = {}          # proxy string -> launched browser
    with sync_playwright() as pw:
        def box_for(px):
            if px not in boxes:
                boxes[px] = pw.chromium.launch(
                    headless=headless, executable_path=exe,
                    args=['--window-size=500,320'],
                    proxy=_pw_proxy(px))
            return boxes[px]

        try:
            todo = [r for r in recs if r['email'] not in done]
            for i, r in enumerate(todo):
                px = r.get('px') or (proxies[i % len(proxies)] if proxies else None)
                tried = []
                for use in ([px, None] if px else [None]):   # dead proxy -> retry direct
                    try:
                        sess, url = redeem(box_for(use), r['link'], timeout, wait)
                    except Exception as e:
                        print('  launch ERR', use, e, flush=True)
                        sess, url = None, None
                    if sess:
                        px = use
                        break
                    tried.append(use or 'direct')
                print(r['email'], 'sess=', bool(sess), url, f'px={" / ".join(map(str, tried))}', flush=True)
                if sess:
                    with open(outf, 'a', encoding='utf-8') as f:
                        f.write(json.dumps({'email': r['email'], 'ws': r.get('ws'),
                                            'session': sess, 'px': px}) + '\n')
                    done.add(r['email'])
                    written += 1
                time.sleep(1)
        finally:
            for b in boxes.values():
                try:
                    b.close()
                except Exception:
                    pass
    return written


def main(argv=None):
    ap = argparse.ArgumentParser(description='Redeem klio magic links in a real browser.')
    ap.add_argument('pending', nargs='?', default='pending.jsonl')
    ap.add_argument('sessions', nargs='?', default='sessions.jsonl')
    ap.add_argument('--chrome', default=None, help='chrome.exe path (default: auto-detect / CHROME_PATH)')
    ap.add_argument('--headless', action='store_true', help='headless (session capture may fail)')
    ap.add_argument('--timeout', type=float, default=30.0, help='goto timeout, seconds (default 30)')
    ap.add_argument('--wait', type=float, default=2.5, help='settle time after load, seconds (default 2.5)')
    ap.add_argument('--proxy', default=None, help='single proxy for all links (http:// or socks5h://)')
    ap.add_argument('--proxies', default=None, help='file of proxies, rotated per link')
    a = ap.parse_args(argv)
    proxies = load_proxies(a.proxies) or load_proxies(a.proxy)
    n = run(a.pending, a.sessions, a.chrome, a.headless, a.timeout, a.wait, proxies)
    print('redeemed:', n, flush=True)


if __name__ == '__main__':
    main()
