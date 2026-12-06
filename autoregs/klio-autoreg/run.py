"""run.py — single entrypoint for the whole klio pipeline.

  python run.py batch -n 20            # parallel waves: 20 accounts -> 20 keys
  python run.py collect -n 30          # magic links    -> pending.jsonl
  python run.py redeem                 # browser redeem -> sessions.jsonl
  python run.py mint                   # workspace+key  -> bank.jsonl
  python run.py check                  # verify bank keys against the API
  python run.py status                 # counters for the three jsonl files
  python run.py proxies                # free proxies that reach klio -> egress.txt
  python run.py all -n 30              # collect -> redeem -> mint -> check

Every *.jsonl lives in --dir (default: current dir), passed to the sub-scripts,
so nothing depends on hardcoded C:/Users paths anymore.
"""
import argparse, json, os, sys, urllib.error, urllib.request

DEFAULT_MODEL = 'deepseek/deepseek-v4.1-flash-1017'
API = 'https://api.klio.tech/v1/chat/completions'


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding='utf-8') as f:
        return [json.loads(l) for l in f if l.strip()]


def paths(base):
    names = {
        'pending': 'pending.jsonl',
        'sessions': 'sessions.jsonl',
        'bank': 'bank.jsonl',
        'egress': 'egress.txt',
        'queued': 'queued.jsonl',
    }
    return {k: os.path.join(base, v) for k, v in names.items()}


def resolve(base, p):
    """Path relative to cwd if it exists there, otherwise relative to --dir."""
    if os.path.isabs(p) or os.path.exists(p):
        return p
    q = os.path.join(base, p)
    return q if os.path.exists(q) else p


def cmd_collect(a, P):
    import klio_orchestrator as orch
    pxs = None
    if a.proxies:
        pxf = resolve(a.dir, a.proxies)
        if os.path.exists(pxf):
            pxs = [l.strip() for l in open(pxf, encoding='utf-8') if l.strip()]
        elif a.proxies != 'egress.txt':
            print('proxies file not found:', pxf, '— running without proxies', flush=True)
    providers = tuple(p.strip() for p in a.providers.split(',') if p.strip())
    print(f'collect: {a.count} accounts -> {P["pending"]} '
          f'(proxies: {len(pxs) if pxs else 0}, mail: {",".join(providers)}, lane: {a.lane})', flush=True)
    orch.phase1(a.count, P['pending'], pxs, providers, a.lane, a.pause, a.max_fail)


def cmd_redeem(a, P):
    import klio_redeem_pw as rd
    px = None
    if a.proxies:
        pxf = resolve(a.dir, a.proxies)
        px = rd.load_proxies(pxf) or None
    n = rd.run(P['pending'], P['sessions'], chrome=a.chrome, headless=a.headless,
               timeout=a.timeout, proxies=px)
    print('redeem: sessions written', n, flush=True)


def cmd_mint(a, P):
    import klio_orchestrator as orch
    done = {r.get('email') for r in read_jsonl(P['bank'])}
    recs = read_jsonl(P['sessions'])
    n = 0
    for r in recs:
        if not r.get('session') or r.get('email') in done:
            continue
        if orch.phase2(r['session'], r, P['bank']):
            done.add(r.get('email'))
            n += 1
    print(f'mint: {n} keys from {len(recs)} sessions -> {P["bank"]}', flush=True)


def check_key(key, model, timeout=40):
    body = json.dumps({'model': model,
                       'messages': [{'role': 'user', 'content': 'say ok'}]}).encode()
    req = urllib.request.Request(API, data=body, method='POST', headers={
        'Authorization': 'Bearer ' + key,
        'Content-Type': 'application/json',
        'Accept': 'application/json',
    })
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.headers.get('X-Klio-Cost-Micros')
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get('X-Klio-Cost-Micros')
    except Exception as e:
        return 0, str(e)


def cmd_check(a, P):
    recs = [r for r in read_jsonl(P['bank']) if r.get('key')]
    if not recs:
        print('check: no keys in', P['bank'], flush=True)
        return
    seen, ok, rows = set(), 0, []
    for r in recs:
        if r['key'] in seen:
            continue
        seen.add(r['key'])
        st, cost = check_key(r['key'], a.model)
        live = st == 200
        ok += live
        rows.append((st, cost, r.get('email', '?'), r['key']))
        print(f'{"OK " if live else "BAD"} {r.get("email", "?"):42} {st} '
              f'cost={cost} {r["key"][:12]}…', flush=True)
    print(f'check: {ok}/{len(rows)} keys live', flush=True)
    with open(os.path.join(a.dir, 'keys_all.txt'), 'w', encoding='utf-8') as f:
        for st, cost, em, k in rows:
            f.write(f'{k}\t{em}\t{st}\t{cost}\n')
    with open(os.path.join(a.dir, 'keys_live.txt'), 'w', encoding='utf-8') as f:
        for st, cost, em, k in rows:
            if st == 200:
                f.write(f'{k}\t{em}\n')
    print(f'wrote keys_live.txt ({sum(1 for r in rows if r[0] == 200)}) and keys_all.txt', flush=True)


def cmd_actions(a, P):
    import klio_actions as ka
    acts = ka.discover(force=a.refresh, verbose=True)
    for k in sorted(acts):
        print(f'{k:16} {acts[k]}')


def cmd_proxies(a, P):
    import proxy_finder as pf
    argv = ['--limit', str(a.limit), '--keep', str(a.keep), '--out', P['egress']]
    if a.check_only:
        argv.append('--check-only')
    return pf.main(argv)


def cmd_batch(a, P):
    if a.live:
        rows = [r for r in ko.read_jsonl(P['bank']) if r.get('key')]
        live = sorted({r['key'] for r in rows})
        print(f'{len(live)} keys in bank, {len(rows)} rows', flush=True)
        return 0
    import klio_batch as kb
    argv = ['-n', str(a.count), '--dir', a.dir, '--providers', a.providers,
            '--send-workers', str(a.send_workers), '--link-workers', str(a.link_workers),
            '--mint-workers', str(a.mint_workers), '--redeem-lanes', str(a.redeem_lanes),
            '--model', a.model]
    if a.proxies:
        argv += ['--proxies', resolve(a.dir, a.proxies)]
    if a.resume:
        argv.append('--resume')
    return kb.main(argv)


def cmd_status(a, P):
    for name in ('pending', 'sessions', 'bank'):
        print(f'{name:9} {len(read_jsonl(P[name])):5}  {P[name]}')


def cmd_all(a, P):
    print('== collect ==', flush=True)
    cmd_collect(a, P)
    print('== redeem ==', flush=True)
    cmd_redeem(a, P)
    print('== mint ==', flush=True)
    cmd_mint(a, P)
    if not a.skip_check:
        print('== check ==', flush=True)
        cmd_check(a, P)


def build_parser():
    ap = argparse.ArgumentParser(
        description='klio pipeline runner',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__)
    # --dir accepted both before and after the subcommand (SUPPRESS so the
    # later occurrence wins instead of being overwritten by a default).
    ap.add_argument('--dir', default=argparse.SUPPRESS, help='working dir for *.jsonl (default: .)')
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--dir', default=argparse.SUPPRESS, help='working dir for *.jsonl (default: .)')
    sub = ap.add_subparsers(dest='cmd', required=True)

    c = sub.add_parser('collect', parents=[common], help='collect magic links into pending.jsonl')
    c.add_argument('-n', '--count', type=int, default=5, help='accounts (default 5)')
    c.add_argument('--proxies', default='egress.txt',
                   help='socks5h list file (default egress.txt if present)')
    c.add_argument('--providers', default='mailtm,neighbours', help='mail providers, comma list')
    c.add_argument('--lane', default='auto', choices=('auto', 'signup', 'auth'),
                   help='signup grants free credit; auto tries signup then auth')
    c.add_argument('--pause', type=float, default=5, help='seconds between accounts')
    c.add_argument('--max-fail', dest='max_fail', type=int, default=3,
                   help='abort after N consecutive send failures')
    c.set_defaults(fn=cmd_collect)

    r = sub.add_parser('redeem', parents=[common], help='redeem pending links in browser')
    r.add_argument('--chrome', default=None, help='chrome.exe path (default: auto-detect)')
    r.add_argument('--headless', action='store_true')
    r.add_argument('--timeout', type=float, default=30.0)
    r.add_argument('--proxies', default=None,
                   help='proxy file, rotated per link (e.g. egress.txt)')
    r.set_defaults(fn=cmd_redeem)

    m = sub.add_parser('mint', parents=[common], help='mint workspace + api key into bank.jsonl')
    m.set_defaults(fn=cmd_mint)

    k = sub.add_parser('check', parents=[common], help='verify bank keys against the API')
    k.add_argument('--model', default=DEFAULT_MODEL)
    k.set_defaults(fn=cmd_check)

    s = sub.add_parser('status', parents=[common], help='counters for pending/sessions/bank')
    s.set_defaults(fn=cmd_status)

    ac = sub.add_parser('actions', parents=[common], help='show live server-action ids')
    ac.add_argument('--refresh', action='store_true', help='ignore the 30-min cache')
    ac.set_defaults(fn=cmd_actions)

    px = sub.add_parser('proxies', parents=[common],
                        help='find free proxies that reach klio -> egress.txt')
    px.add_argument('--limit', type=int, default=200, help='proxies per source')
    px.add_argument('--keep', type=int, default=25, help='keep best N by latency')
    px.add_argument('--check-only', dest='check_only', action='store_true',
                    help='re-test the existing egress.txt')
    px.set_defaults(fn=cmd_proxies)

    b = sub.add_parser('batch', parents=[common],
                       help='N accounts in parallel waves -> bank.jsonl')
    b.add_argument('-n', '--count', type=int, default=20)
    b.add_argument('--providers', default='neighbours,mailtm')
    b.add_argument('--proxies', default='egress.txt')
    b.add_argument('--send-workers', dest='send_workers', type=int, default=6)
    b.add_argument('--link-workers', dest='link_workers', type=int, default=10)
    b.add_argument('--mint-workers', dest='mint_workers', type=int, default=4)
    b.add_argument('--redeem-lanes', dest='redeem_lanes', type=int, default=0,
                   help='proxy lanes for redeem (0 = direct)')
    b.add_argument('--model', default=DEFAULT_MODEL)
    b.add_argument('--resume', action='store_true', help='skip emails already banked')
    b.set_defaults(fn=cmd_batch)

    al = sub.add_parser('all', parents=[common], help='collect -> redeem -> mint -> check')
    al.add_argument('-n', '--count', type=int, default=5)
    al.add_argument('--proxies', default='egress.txt')
    al.add_argument('--providers', default='mailtm,neighbours')
    al.add_argument('--lane', default='auto', choices=('auto', 'signup', 'auth'))
    al.add_argument('--pause', type=float, default=5)
    al.add_argument('--max-fail', dest='max_fail', type=int, default=3)
    al.add_argument('--chrome', default=None)
    al.add_argument('--headless', action='store_true')
    al.add_argument('--timeout', type=float, default=30.0)
    al.add_argument('--model', default=DEFAULT_MODEL)
    al.add_argument('--skip-check', action='store_true')
    al.set_defaults(fn=cmd_all)

    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    a.dir = os.path.abspath(getattr(a, 'dir', '.'))
    os.makedirs(a.dir, exist_ok=True)
    return a.fn(a, paths(a.dir))


if __name__ == '__main__':
    sys.exit(main())
