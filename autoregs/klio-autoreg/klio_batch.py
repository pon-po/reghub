"""klio_batch — N accounts at once, waved in stages instead of one serial loop.

    python klio_batch.py -n 20
    python klio_batch.py -n 20 --providers neighbours --send-workers 6
    python klio_batch.py -n 20 --resume          # skip emails already in bank

Stages:
  1. mailboxes        N handles from the provider chain
  2. send wave        signup POST, one proxy per account, retried on a dead lane
  3. link wave        poll every mailbox in parallel (mail is the slow part)
  4. redeem           one browser per egress lane, contexts per link
  5. mint             workspace + api key, parallel
  6. check            every key against the chat API -> counted live

Outputs land in --dir: pending.jsonl, sessions.jsonl, bank.jsonl, batch_report.json
"""
import argparse, concurrent.futures as cf, json, os, random, sys, time

import klio_actions as ka
import klio_orchestrator as ko
import klio_redeem_pw as rd
import mail_provider as mp


def send_one(job):
    """One signup send; walk up to 3 egress lanes before giving up."""
    i, h, org, proxies = job
    pool = proxies[:]
    random.shuffle(pool)
    out, lane = '', 'signup'
    for px in (pool[:3] if pool else [None]):
        try:
            ok, lane, out = ko._send_link(h['addr'], org, px, 'signup')
        except Exception as e:
            out, ok = repr(e), False
            continue
        if ok:
            return i, True, px, lane, out
        if 'Unable to send' in out:
            continue          # this lane is throttled — try the next proxy
    return i, False, None, lane, out


def wait_one(job):
    i, h = job
    try:
        return i, mp.wait_link(h, tmo=150)
    except Exception:
        return i, None


def mint_one(rec):
    try:
        return rec['email'], ko.phase2(rec['session'], rec)
    except Exception as e:
        return rec['email'], None


API = 'https://api.klio.tech/v1/chat/completions'


def check_key(key, model, timeout=45):
    import urllib.error, urllib.request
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


def main(argv=None):
    ap = argparse.ArgumentParser(description='Wave N klio accounts into live API keys.')
    ap.add_argument('-n', '--count', type=int, default=20)
    ap.add_argument('--dir', default='.')
    ap.add_argument('--providers', default='neighbours,mailtm')
    ap.add_argument('--proxies', default='egress.txt')
    ap.add_argument('--send-workers', type=int, default=6)
    ap.add_argument('--link-workers', type=int, default=10)
    ap.add_argument('--mint-workers', type=int, default=4)
    ap.add_argument('--redeem-lanes', type=int, default=0,
                    help='proxy lanes for redeem (0 = direct, the send lane is what klio limits)')
    ap.add_argument('--model', default='deepseek/deepseek-v4.1-flash-1017')
    ap.add_argument('--resume', action='store_true', help='skip emails already in bank.jsonl')
    a = ap.parse_args(argv)

    d = os.path.abspath(a.dir)
    os.makedirs(d, exist_ok=True)
    P = {k: os.path.join(d, k) for k in
         ('pending.jsonl', 'sessions.jsonl', 'bank.jsonl', 'batch_report.json')}
    providers = tuple(p.strip() for p in a.providers.split(',') if p.strip())
    proxies = rd.load_proxies(a.proxies) if a.proxies else []
    n = a.count

    have = set()
    if os.path.exists(P['bank.jsonl']):
        have = {r.get('email') for r in ko.read_jsonl(P['bank.jsonl']) if r.get('key')}
    print(f'batch {n} accounts | mail={",".join(providers)} | egress={len(proxies)}'
          f' | already banked={len(have)}', flush=True)
    print('action ids:', ka.discover(), flush=True)

    t_start = time.time()
    report = {'n': n, 'started': t_start}

    # ---- 1. mailboxes -------------------------------------------------
    handles = []
    for i in range(n):
        try:
            handles.append((i, ko.make_mailbox(providers)))
            time.sleep(0.4)
        except Exception as e:
            print(f'  mailbox {i} ERR {e}', flush=True)
    print(f'stage1 mailboxes: {len(handles)}', flush=True)
    if not handles:
        report['error'] = 'no mailboxes'
        json.dump(report, open(P['batch_report.json'], 'w'), indent=1)
        return 1

    # ---- 2. send wave -------------------------------------------------
    jobs = [(i, h, 'L' + ko.rnd(4), proxies) for i, h in handles]
    orgs = {i: j[2] for j in jobs for i in [j[0]]}
    sent = {}
    with cf.ThreadPoolExecutor(max_workers=a.send_workers) as ex:
        for i, ok, px, lane, out in ex.map(send_one, jobs):
            sent[i] = (ok, px, lane, out)
            tail = '' if ok else ' | ' + out.replace('\n', ' ')[-95:]
            print(f'  send {i:2} {handles[i][1]["addr"]:38} ok={ok} px={px or "-"}{tail}', flush=True)
    got = sum(1 for v in sent.values() if v[0])
    print(f'stage2 accepted: {got}/{len(handles)}', flush=True)
    report['accepted'] = got

    # ---- 3. link wave -------------------------------------------------
    todo = [(i, h) for i, h in handles if sent[i][0]]
    links = {}
    with cf.ThreadPoolExecutor(max_workers=a.link_workers) as ex:
        for i, link in ex.map(wait_one, todo):
            links[i] = link
            print(f'  link {i:2} {handles[i][1]["addr"]:38} {"ok" if link else "TIMEOUT"}', flush=True)
    have_link = [i for i, l in links.items() if l]
    print(f'stage3 links: {len(have_link)}/{got}', flush=True)
    report['links'] = len(have_link)

    rpx = proxies[:max(1, a.redeem_lanes)]
    with open(P['pending.jsonl'], 'a', encoding='utf-8') as f:
        for k, i in enumerate(have_link):
            h = handles[i][1]
            f.write(json.dumps({'email': h['addr'], 'pw': h.get('pw'), 'link': links[i],
                                'ws': orgs[i], 'px': rpx[k % len(rpx)] if rpx else None,
                                'lane': 'signup'}) + '\n')
    print(f'  pending -> {P["pending.jsonl"]}', flush=True)
    if not have_link:
        json.dump(report, open(P['batch_report.json'], 'w'), indent=1)
        print('nothing to redeem', flush=True)
        return 2

    # ---- 4. redeem ----------------------------------------------------
    wrote = rd.run(P['pending.jsonl'], P['sessions.jsonl'], headless=True, proxies=rpx)
    print(f'stage4 sessions written: {wrote}', flush=True)
    report['sessions'] = wrote

    # ---- 5. mint ------------------------------------------------------
    recs = [r for r in ko.read_jsonl(P['sessions.jsonl']) if r.get('session')]
    if a.resume:
        recs = [r for r in recs if r.get('email') not in have]
    minted = []
    with cf.ThreadPoolExecutor(max_workers=a.mint_workers) as ex:
        for email, key in ex.map(mint_one, recs):
            if key:
                minted.append({'email': email, 'key': key, 'ts': time.time()})
    with open(P['bank.jsonl'], 'a', encoding='utf-8') as f:
        for m in minted:
            f.write(json.dumps(m) + '\n')
    print(f'stage5 keys minted: {len(minted)}', flush=True)
    report['keys'] = len(minted)

    # ---- 6. check -----------------------------------------------------
    live = []
    for m in minted:
        st = check_key(m['key'], a.model)
        m['status'] = st
        live.append(st == 200)
        print(f'  check {m["email"]:38} {st}', flush=True)
    report['live'] = sum(live)
    report['seconds'] = round(time.time() - t_start, 1)
    json.dump(report, open(P['batch_report.json'], 'w'), indent=1)
    # flat list of keys that actually answer 200 — paste-ready for a provider config
    with open(os.path.join(d, 'keys_live.txt'), 'w', encoding='utf-8') as f:
        for m in minted:
            if m['status'] == 200:
                f.write(f"{m['key']}\t{m['email']}\n")
    print(f'\nbatch done: {report["live"]}/{n} live keys in {report["seconds"]}s', flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
