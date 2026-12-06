# language: Python, file: cycle.py, target: Windows 11 / CPython 3.11+
# Discovery and registration run at the same time, on separate files, so the
# engine never idles behind a full scan and never works from a cold list.
#
#   python tools/cycle.py 30           # fill output.txt up to 30 accounts
#   python tools/cycle.py 30 --workers=16
#
# Why this exists: a free SOCKS5 that passes every gate is frequently dead
# twenty minutes later. A scan that writes only at the end therefore ships a
# stale list, and a registration run started from that list spends its whole
# budget on ERR_PROXY_CONNECTION_FAILED. build_pool.py appends each success as
# it is found; this supervisor keeps handing the freshest slice of that file to
# the engine, minus every exit that has already been spent.
#
# Files:
#   good_proxies.txt  written by build_pool.py, append-as-found
#   pool_run.txt      snapshot for one engine run; never written by the scan
#   used_proxies.txt  every exit ever handed to the engine, one host:port a line

import os
import re
import subprocess
import sys
import threading
import time

PROXY_RE = re.compile(r"socks5://(\d{1,3}(?:\.\d{1,3}){3}:\d{1,5})")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIVE = os.path.join(ROOT, "good_proxies.txt")
SNAPSHOT = os.path.join(ROOT, "pool_run.txt")
USED = os.path.join(ROOT, "used_proxies.txt")
OUTPUT = os.path.join(ROOT, "output.txt")
REGISTER = os.path.join(ROOT, "register.py")
BUILD_POOL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "build_pool.py")
SCAN_LIMIT = "30000"
MIN_BATCH = 4          # below this, a run spends more time dying than trying
IDLE_WAIT = 20.0


def sleep(seconds: float) -> None:
    threading.Event().wait(seconds)


def read_lines(path: str) -> list:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8", errors="replace") as f:
        return [l.strip() for l in f if l.strip()]


def accounts() -> int:
    return len(read_lines(OUTPUT))


def snapshot(used: set) -> list:
    """Fresh slice of the live list, without exits already spent."""
    out, seen = [], set()
    for line in read_lines(LIVE):
        if not re.match(r"^\d{1,3}(?:\.\d{1,3}){3}:\d{1,5}$", line):
            continue
        if line in used or line in seen:
            continue
        seen.add(line)
        out.append(line)
    with open(SNAPSHOT, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + ("\n" if out else ""))
    return out


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    flags = {a.split("=", 1)[0]: a.split("=", 1)[1]
             for a in sys.argv[1:] if a.startswith("--") and "=" in a}
    if len(args) != 1:
        print("usage: python cycle.py <target> [--workers=N]", file=sys.stderr)
        return 2
    target = int(args[0])
    workers = flags.get("--workers", "16")

    used = set(read_lines(USED))
    print(f"[cycle] target={target} already={accounts()} used={len(used)}",
          flush=True)

    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    scan_log = open(os.path.join(ROOT, "logs", "pool_live.log"), "w",
                    encoding="utf-8")
    scan = subprocess.Popen(
        [sys.executable, "-u", BUILD_POOL, SCAN_LIMIT],
        stdout=scan_log, stderr=subprocess.STDOUT)

    rounds = 0
    try:
        while accounts() < target:
            if scan.poll() is not None:
                print("[cycle] scan finished; draining what is left", flush=True)
            batch = snapshot(used)
            if len(batch) < MIN_BATCH:
                if scan.poll() is not None:
                    print("[cycle] scan done and no fresh exits left; stop",
                          flush=True)
                    break
                sleep(IDLE_WAIT)
                continue

            rounds += 1
            log = os.path.join(ROOT, "logs", f"cycle_run_{rounds}.log")
            print(f"[cycle] round {rounds}: {len(batch)} fresh exits, "
                  f"have {accounts()}/{target}", flush=True)
            with open(log, "w", encoding="utf-8") as fh:
                rc = subprocess.call(
                    [sys.executable, "-u", REGISTER, str(target),
                     str(workers), f"--pool={SNAPSHOT}"],
                    stdout=fh, stderr=subprocess.STDOUT)
            spent = set(PROXY_RE.findall("\n".join(read_lines(log))))
            new = spent - used
            if new:
                with open(USED, "a", encoding="utf-8") as f:
                    for hp in sorted(new):
                        f.write(hp + "\n")
                used |= new
            for line in read_lines(log):
                if line.startswith("DONE:") or line.startswith("STOP:"):
                    print(f"[cycle] {line}", flush=True)
            print(f"[cycle] round {rounds} exit={rc} spent={len(new)} "
                  f"have {accounts()}/{target}", flush=True)
            if rc == 0 or accounts() >= target:
                break
            if rc == 2:
                break
    finally:
        if scan.poll() is None:
            scan.terminate()
            try:
                scan.wait(timeout=5)
            except subprocess.TimeoutExpired:
                scan.kill()
        scan_log.close()
        if os.path.exists(SNAPSHOT):
            os.remove(SNAPSHOT)

    got = accounts()
    print(f"[cycle] done: {got}/{target} accounts in {OUTPUT} "
          f"after {rounds} round(s)", flush=True)
    return 0 if got >= target else 3


if __name__ == "__main__":
    sys.exit(main())