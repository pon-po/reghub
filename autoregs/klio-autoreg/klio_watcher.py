"""klio_watcher — cron wrapper around the auth wave.

Delegates to klio_orchestrator.phase1 so the action ids, mail providers and
proxy rotation all stay in one place.

    python klio_watcher.py 12
    python klio_watcher.py 12 --lanes 1088,1089 --queue queued.jsonl
    python klio_watcher.py --lanes socks5h://10.0.0.1:1080
"""
import argparse, sys

import klio_orchestrator as ko

DEFAULT_LANES = '1088,1089,1090'


def parse_lanes(spec):
    out = []
    for raw in (spec or '').split(','):
        raw = raw.strip()
        if not raw:
            continue
        out.append(f'socks5h://127.0.0.1:{raw}' if raw.isdigit() else raw)
    return out or [f'socks5h://127.0.0.1:{p}' for p in (1088, 1089, 1090)]


def main(argv=None):
    ap = argparse.ArgumentParser(description='Run a klio auth wave through the given egress lanes.')
    ap.add_argument('count', nargs='?', type=int, default=12, help='wave size (default 12)')
    ap.add_argument('--lanes', default=DEFAULT_LANES,
                    help='comma list of ports or socks5h:// urls (default 1088,1089,1090)')
    ap.add_argument('--queue', default='queued.jsonl', help='output queue (default queued.jsonl)')
    ap.add_argument('--providers', default=','.join(ko.DEFAULT_PROVIDERS),
                    help='mail providers, comma list (default mailtm,neighbours)')
    ap.add_argument('--lane', default='auto', choices=('auto', 'signup', 'auth'))
    ap.add_argument('--pause', type=float, default=5)
    ap.add_argument('--max-fail', dest='max_fail', type=int, default=3)
    a = ap.parse_args(argv)

    providers = tuple(p.strip() for p in a.providers.split(',') if p.strip())
    lanes = parse_lanes(a.lanes)
    ko.phase1(a.count, a.queue, lanes, providers, a.lane, a.pause, a.max_fail)
    return 0


if __name__ == '__main__':
    sys.exit(main())
