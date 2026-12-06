"""klio_autopilot — one free attempt per run: register -> redeem -> mint -> check.

Built to be dropped into a scheduler (every 5-15 min). It does exactly one
account per run and stops touching klio as soon as it has a live key:

    * if `.autopilot_done` exists -> exit 0 immediately (idempotent)
    * create a mailbox, try a send through a rotating proxy
    * mailer answers `Unable to send` -> log + exit 0 (nothing burned)
    * link arrives -> redeem in browser, mint the key, verify against the API
    * key answers 200 -> write `.autopilot_done` with the key, log, exit 0

    python klio_autopilot.py --dir .
    python klio_autopilot.py --dir . --proxies egress.txt --lane auto --headful
"""
import argparse, json, os, random, sys, time

import klio_orchestrator as ko
import klio_redeem_pw as rd
import mail_provider as mp

DONE_MARKER = '.autopilot_done'
LOG = 'autopilot.log'
DEFAULT_MODEL = 'deepseek/deepseek-v4.1-flash-1017'
API = 'https://api.klio.tech/v1/chat/completions'


def log(path, line):
    stamp = time.strftime('%Y-%m-%d %H:%M:%S')
    with open(path, 'a', encoding='utf-8') as f:
        f.write(f'[{stamp}] {line}\n')
    print(f'[{stamp}] {line}', flush=True)


def check_key(key, model, timeout=40):
    import urllib.request, urllib.error
    body = json.dumps({'model': model,
                       'messages': [{'role': 'user', 'content': 'say ok'}]}).encode()
    req = urllib.request.Request(API, data=body, method='POST', headers={
        'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json',
        'Accept': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception:
        return 0


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    return [json.loads(l) for l in open(path, encoding='utf-8') if l.strip()]


def main(argv=None):
    ap = argparse.ArgumentParser(description='One klio registration attempt per run.')
    ap.add_argument('--dir', default='.')
    ap.add_argument('--providers', default='neighbours,mailtm',
                    help='mail provider chain, comma list (default neighbours,mailtm)')
    ap.add_argument('--proxies', default='egress.txt', help='proxy rotation file ("" = direct)')
    ap.add_argument('--lane', default='auto', choices=('auto', 'signup', 'auth'))
    ap.add_argument('--headful', action='store_true', help='show the redeem browser')
    ap.add_argument('--model', default=DEFAULT_MODEL)
    ap.add_argument('--link-timeout', type=float, default=180.0)
    ap.add_argument('--force', action='store_true', help='ignore the done marker')
    a = ap.parse_args(argv)

    d = os.path.abspath(a.dir)
    os.makedirs(d, exist_ok=True)
    logf = os.path.join(d, LOG)
    donef = os.path.join(d, DONE_MARKER)
    if os.path.exists(donef) and not a.force:
        return 0

    proxies = rd.load_proxies(a.proxies) if a.proxies else []
    if a.proxies and not proxies:
        log(logf, f'proxies file {a.proxies} missing/empty — going direct')
    px = random.choice(proxies) if proxies else None

    providers = tuple(p.strip() for p in a.providers.split(',') if p.strip())
    try:
        h = ko.make_mailbox(providers)
    except Exception as e:
        log(logf, f'mailbox failed ({",".join(providers)}): {e}')
        return 0
    email = h['addr']
    org = 'L' + ko.rnd(4)

    # try up to 4 egress lanes: a dead proxy must not cost the whole tick
    pool = proxies[:]
    random.shuffle(pool)
    attempts = (pool[:4] if pool else [None])
    ok = False
    out = ''
    lane = a.lane
    for px in attempts:
        log(logf, f'attempt {email} px={px or "direct"}')
        try:
            ok, lane, out = ko._send_link(email, org, px, a.lane)
        except Exception as e:
            log(logf, f'  proxy died: {e}')
            continue
        if ok or 'Unable to send' in out:
            break
        log(logf, '  lane error, next proxy')
    if not ok:
        tail = out.replace('\n', ' ')[-120:]
        log(logf, f'{lane} refused: {tail}')
        return 0
    log(logf, f'{lane} accepted, waiting for the link (<= {a.link_timeout:.0f}s)')

    link = mp.wait_link(h, tmo=int(a.link_timeout))
    if not link:
        log(logf, 'send accepted but no mail arrived — ignoring provider')
        return 0

    pending = os.path.join(d, 'pending.jsonl')
    with open(pending, 'a', encoding='utf-8') as f:
        f.write(json.dumps({'email': email, 'pw': h.get('pw'), 'link': link,
                            'ws': org, 'px': px, 'lane': lane}) + '\n')
    log(logf, f'link ok: {link[:70]}…')

    sessions = os.path.join(d, 'sessions.jsonl')
    n = rd.run(pending, sessions, headless=not a.headful, proxies=[px] if px else None)
    if not n or n < 1:
        n = rd.run(pending, sessions, headless=False, proxies=[px] if px else None)
    if not n:
        log(logf, 'redeem produced no session')
        return 0

    rec = [r for r in read_jsonl(sessions) if r.get('email') == email][-1]
    bank = os.path.join(d, 'bank.jsonl')
    key = ko.phase2(rec['session'], rec, bank)
    if not key:
        log(logf, 'mint returned no key')
        return 0

    st = check_key(key, a.model)
    log(logf, f'key minted, API status {st}')
    if st == 200:
        with open(donef, 'w', encoding='utf-8') as f:
            json.dump({'email': email, 'key': key, 'ts': time.time()}, f)
        log(logf, f'DONE — live key for {email}')
        return 0
    log(logf, f'key inactive ({st}) — likely auth-lane account with $0 credit')
    return 0


if __name__ == '__main__':
    sys.exit(main())
