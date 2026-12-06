"""klio_actions — discover Next.js server-action IDs from the live klio.tech bundles.

Action IDs rotate on every deploy; a stale id answers `404 Server action not
found.` Discovery reads the client chunks served by /signup and /auth, pulls
`createServerReference("<id>",...,"<name>")` pairs, and caches the map for 30 min.

    import klio_actions as ka
    ka.aid('signup')         # 42-hex id, re-discovered if cache is stale
    ka.aid('auth')           # alias for 'sendMagicLink'
    ka.discover(force=True)  # ignore cache

Fallback ids are kept so the script still runs when discovery fails.
"""
import json, os, re, tempfile, time, urllib.request

BASE = 'https://klio.tech'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0'
CACHE = os.path.join(tempfile.gettempdir(), 'klio_actions.json')
TTL = 1800

FALLBACK = {
    'signup': '402677ed7669c924a60c5d31015bf5292c8a0c9b04',
    'sendMagicLink': '60b8a121bee5d58ed7375c5f824b751f15fcaaef19',
}
ALIAS = {'auth': 'sendMagicLink', 'magic': 'sendMagicLink'}

# createServerReference)("40-42 hex",<mod>.callServer,void 0,<mod>.findSourceMapURL,"name")
_REF_RE = re.compile(
    r'createServerReference\)\("([0-9a-f]{40,42})",'
    r'[A-Za-z_$][\w$]*\.callServer,void 0,'
    r'[A-Za-z_$][\w$]*\.findSourceMapURL,"([^"]+)"\)')
_SRC_RE = re.compile(r'<script[^>]+src="([^"]+)"')


def _get(url, tmo=25):
    req = urllib.request.Request(url, headers={'User-Agent': UA})
    with urllib.request.urlopen(req, timeout=tmo) as r:
        return r.read().decode('utf-8', 'replace')


def _scan(verbose=False):
    found = {}
    for page in ('/signup', '/auth'):
        try:
            html = _get(BASE + page)
        except Exception as e:
            if verbose:
                print('actions: page', page, 'ERR', e, flush=True)
            continue
        for src in _SRC_RE.findall(html):
            url = src if src.startswith('http') else BASE + src
            try:
                js = _get(url)
            except Exception:
                continue
            for m in _REF_RE.finditer(js):
                found[m.group(2)] = m.group(1)
    return found


def _cached():
    try:
        with open(CACHE, encoding='utf-8') as f:
            d = json.load(f)
        if time.time() - d.get('ts', 0) < TTL and d.get('actions'):
            return d['actions']
    except Exception:
        pass
    return None


def discover(force=False, verbose=False):
    """Return {action_name: id}. Cache-first unless force=True."""
    if not force:
        c = _cached()
        if c:
            return {**FALLBACK, **c}
    acts = _scan(verbose)
    if acts:
        try:
            with open(CACHE, 'w', encoding='utf-8') as f:
                json.dump({'ts': time.time(), 'actions': acts}, f)
        except Exception:
            pass
        return {**FALLBACK, **acts}
    return _cached() or dict(FALLBACK)


def aid(name, **kw):
    """Action id by name ('signup', 'auth'/'sendMagicLink')."""
    name = ALIAS.get(name, name)
    return discover(**kw).get(name) or FALLBACK.get(name)


if __name__ == '__main__':
    import sys
    acts = discover(force='--refresh' in sys.argv, verbose=True)
    for k in sorted(acts):
        print(f'{k:16} {acts[k]}')
