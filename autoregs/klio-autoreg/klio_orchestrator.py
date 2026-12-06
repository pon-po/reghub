"""Full klio.tech farm orchestrator — auth/signup + links with per-account egress.

Server-action ids are discovered from the live bundle (klio_actions) and
re-discovered automatically when klio answers `404 Server action not found.`
Mailboxes come from mail_provider with a provider fallback chain.

    python klio_orchestrator.py 30 pending.jsonl egress.txt
    python klio_orchestrator.py 30 pending.jsonl --providers mailtm,neighbours
    python klio_orchestrator.py --mint sessions.jsonl --bank bank.jsonl
"""
import json, urllib.request, urllib.error, urllib.parse, time, random, string, re, os

import klio_actions as ka
import mail_provider as mp

try:
    import socks  # PySocks for SOCKS proxies via urllib
    HAVE_SOCKS = True
except Exception:
    HAVE_SOCKS = False
try:
    import requests
    HAVE_REQ = True
except Exception:
    HAVE_REQ = False

BASE = 'https://klio.tech'
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/131.0.0.0'
DEFAULT_PROVIDERS = ('mailtm', 'neighbours')
PROXIES = []


def _action_path(name):
    return '/signup' if name == 'signup' else '/auth'


def _req_via(px, path, args, aid):
    """Replay a server action through a socks proxy (requests+socks)."""
    sess = requests.Session(); sess.trust_env = False
    sess.proxies = {'http': px, 'https': px}
    hdr = {'Accept': 'text/x-component', 'Content-Type': 'text/plain;charset=UTF-8',
           'Next-Action': aid, 'Origin': BASE, 'Referer': BASE + path, 'User-Agent': UA}
    return sess.post(BASE + path, data=json.dumps(args), headers=hdr, timeout=30).text


def _req_direct(path, args, aid):
    req = urllib.request.Request(BASE + path, data=json.dumps(args).encode(), method='POST', headers={
        'Accept': 'text/x-component', 'Content-Type': 'text/plain;charset=UTF-8',
        'Next-Action': aid, 'Origin': BASE, 'Referer': BASE + path, 'User-Agent': UA})
    try:
        return urllib.request.urlopen(req, timeout=30).read().decode('utf-8', 'replace')
    except urllib.error.HTTPError as e:
        return e.read().decode('utf-8', 'replace')


def action(name, args, px=None):
    """POST a server action. On a rotated id (404 text) re-discover and retry once."""
    path = _action_path(name)
    out = ''
    for force in (False, True):
        aid = ka.aid('signup' if name == 'signup' else 'auth', force=force)
        try:
            out = _req_via(px, path, args, aid) if (px and HAVE_REQ) else _req_direct(path, args, aid)
        except Exception as e:
            out = str(e)
        if 'Server action not found' not in out:
            return out
    return out


def post(u, d, h=None):
    r = urllib.request.Request(u, data=json.dumps(d).encode(), method='POST',
                               headers={'Content-Type': 'application/json',
                                        'Accept': 'application/json', **(h or {})})
    return json.load(urllib.request.urlopen(r, timeout=30))


def rnd(n=6):
    return ''.join(random.choice(string.ascii_lowercase) for _ in range(n))


def mkkey(sess, name, tries=15, delay=3):
    """Create an API key. After a fresh workspace, klio answers 409
    workspace_not_ready until compute provisioning finishes — poll it out."""
    waiting = False
    for i in range(tries):
        req = urllib.request.Request(BASE + '/api/compute/keys', data=json.dumps({'name': name}).encode(), method='POST', headers={
            'Content-Type': 'application/json', 'Accept': 'application/json',
            'Cookie': '__Secure-better-auth.session_token=' + sess,
            'Origin': BASE, 'Referer': BASE + '/dashboard/keys', 'User-Agent': UA})
        try:
            r = urllib.request.urlopen(req, timeout=20); d = json.load(r)
            return d.get('data', {}).get('secret')
        except urllib.error.HTTPError as e:
            body = e.read().decode('utf-8', 'replace')
            if e.code == 409 and 'workspace_not_ready' in body:
                if not waiting:
                    print('  key: workspace provisioning…', flush=True); waiting = True
                time.sleep(delay); continue
            return None
        except Exception:
            if i < tries - 1:
                time.sleep(delay); continue
            return None
    return None


def mkws(sess, name):
    req = urllib.request.Request(BASE + '/api/workspaces', data=json.dumps({'name': name}).encode(), method='POST', headers={
        'Content-Type': 'application/json', 'Accept': 'application/json',
        'Cookie': '__Secure-better-auth.session_token=' + sess,
        'Origin': BASE, 'Referer': BASE + '/workspaces', 'User-Agent': UA})
    try:
        r = urllib.request.urlopen(req, timeout=20); return r.status, json.load(r)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'replace')
    except Exception as e:
        return 0, str(e)


def make_mailbox(providers):
    last = None
    for prov in providers:
        try:
            return mp.create(prov)
        except Exception as e:
            last = e
            print(f'  mail {prov} ERR {e}', flush=True)
    if last:
        raise last
    raise RuntimeError('no mail providers configured')


def _send_link(email, org, px, lane='auto'):
    """signup grants free credit, auth only logs in. auto = signup then auth.

    While klio's signup mailer is down (usually answers `Unable to send a signup
    link`), the auth fallback still delivers links — but those accounts start at $0.
    """
    order = ('signup', 'auth') if lane == 'auto' else (lane,)
    out = ''
    for name in order:
        args = ([{'email': email, 'name': 'N R', 'organizationName': org, 'returnTo': None}]
                if name == 'signup' else [email, None])
        out = action(name, args, px)
        if '"success":true' in out:
            return True, name, out
    return False, order[-1], out


def phase1(n, qf, proxies=None, providers=None, lane='auto', pause=5, max_fail=3):
    """Collect magic links -> qf lines {email,pw,link,ws,px,lane}.

    Circuit breaker: klio starts answering `Unable to send` under IP send limits.
    After max_fail consecutive send failures the wave aborts instead of burning
    the egress with doomed attempts.
    """
    providers = providers or DEFAULT_PROVIDERS
    if qf:
        os.makedirs(os.path.dirname(os.path.abspath(qf)), exist_ok=True)
    q = open(qf, 'a', encoding='utf-8')
    collected = fails = 0
    for i in range(n):
        px = proxies[i % len(proxies)] if proxies else None
        org = 'L' + rnd(4)
        try:
            h = make_mailbox(providers)
            email = h['addr']
            ok, used_lane, out = _send_link(email, org, px, lane)
            print(f'[{i}] {email} {used_lane} ok={ok} px={px}', flush=True)
            if not ok:
                print('   ', out[:160], flush=True)
                fails = fails + 1 if 'Unable to send' in out else 0
                if fails >= max_fail:
                    print(f'   {fails}x send failure — klio mailer or IP send-limit; '
                          f'wave aborted, retry in 20-30 min', flush=True)
                    break
                time.sleep(max(pause, 10)); continue
            fails = 0
            link = mp.wait_link(h, tmo=150)
            if link:
                q.write(json.dumps({'email': email, 'pw': h.get('pw'), 'link': link,
                                    'ws': org, 'px': px, 'lane': used_lane}) + '\n'); q.flush()
                collected += 1
                print('   link ok', flush=True)
            else:
                print('   link TIMEOUT', flush=True)
            time.sleep(pause)
        except Exception as e:
            print(f'[{i}] ERR {e}', flush=True); time.sleep(8)
    q.close()
    print(f'phase1: collected {collected}/{n}', flush=True)
    return collected


def cur_org(sess):
    """The organization a signup-lane account already owns (no need to make another)."""
    req = urllib.request.Request(BASE + '/api/organizations', headers={
        'Accept': 'application/json',
        'Cookie': '__Secure-better-auth.session_token=' + sess,
        'Origin': BASE, 'Referer': BASE + '/workspaces', 'User-Agent': UA})
    try:
        d = json.load(urllib.request.urlopen(req, timeout=20))
        return (d.get('data') or {}).get('name') or None
    except Exception:
        return None


def phase2(sess, rec, bankf=None):
    """Redeem session (already extracted) -> workspace -> key -> bank.

    bankf=None returns the key without writing, for concurrent callers.
    """
    org = rec.get('ws') or 'L' + rnd(4)
    if cur_org(sess):
        print(f'  {rec.get("email", "?")}: reuse signup org', flush=True)
    else:
        st, out = mkws(sess, org)
        print(f'  {rec.get("email", "?")}: ws {st}', flush=True)
    key = mkkey(sess, 'eni')
    if key:
        print(f'  {rec.get("email", "?")}: key ok', flush=True)
    else:
        print(f'  {rec.get("email", "?")}: key FAILED', flush=True)
    if key and bankf:
        with open(bankf, 'a', encoding='utf-8') as f:
            f.write(json.dumps({'email': rec['email'], 'ws': org, 'session': sess,
                                'key': key, 'ts': time.time()}) + '\n')
    return key


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8') as f:
        return [json.loads(l) for l in f if l.strip()]


def mint(sessions_file, bank_file):
    """phase2 over sessions.jsonl, skipping emails already in the bank."""
    done = {r.get('email') for r in read_jsonl(bank_file)}
    n = 0
    for r in read_jsonl(sessions_file):
        if not r.get('session') or r.get('email') in done:
            continue
        if phase2(r['session'], r, bank_file):
            done.add(r.get('email')); n += 1
    return n


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='klio signup/auth + magic-link collector, and key minting.')
    ap.add_argument('count', nargs='?', type=int, default=5, help='accounts to attempt (default 5)')
    ap.add_argument('queue', nargs='?', default='pending.jsonl', help='output queue (default pending.jsonl)')
    ap.add_argument('proxies', nargs='?', default=None, help='file of socks5h:// lines (optional)')
    ap.add_argument('--proxies-file', dest='proxies_file', default=None, help='proxies file (alt to positional)')
    ap.add_argument('--providers', default=','.join(DEFAULT_PROVIDERS),
                    help='mail providers, comma list (default mailtm,neighbours)')
    ap.add_argument('--lane', default='auto', choices=('auto', 'signup', 'auth'),
                    help='signup grants free credit; auto tries signup then auth (default auto)')
    ap.add_argument('--pause', type=float, default=5, help='seconds between accounts (default 5)')
    ap.add_argument('--max-fail', dest='max_fail', type=int, default=3,
                    help='abort after N consecutive send failures (default 3)')
    ap.add_argument('--mint', metavar='SESSIONS', default=None, help='mint keys from sessions.jsonl into --bank and exit')
    ap.add_argument('--bank', default='bank.jsonl', help='bank file for --mint (default bank.jsonl)')
    a = ap.parse_args()
    if a.mint:
        print('minted:', mint(a.mint, a.bank), flush=True)
    else:
        pxf = a.proxies_file or a.proxies
        pxs = [l.strip() for l in open(pxf, encoding='utf-8') if l.strip()] if pxf else None
        phase1(a.count, a.queue, pxs,
               tuple(p.strip() for p in a.providers.split(',') if p.strip()),
               a.lane, a.pause, a.max_fail)
