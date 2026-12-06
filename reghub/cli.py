# language: Python, file: reghub/cli.py
"""CLI entry point.

`python register.py <count> [workers] [--provider=slug]` keeps the old
behaviour; the provider is an explicit choice now instead of an import baked
into the engine.
"""

import os
import sys
import time
from datetime import datetime
from typing import List

from . import config
from .config import (
    DEFAULT_WORKERS, LOG_DIR, PENDING_FILE, PROXY_BATCH, PROXY_BATCH_RANKED,
    PROXY_CACHE_FILE, PROXY_FILE,
)
from .engine import run_parallel
from .errors import AttemptFailed, ProxyDead, SelectorMiss
from .log import log_raw
from .mail import TempMailClient
from .provider_const import SIGNUP_URL
from .providers.registry import all_providers, get_provider
from .providers.base import Account
from .proxy import DirectPool, ProxyPool, load_used, parse_proxy_line
from .store import (
    _pending_rows, append_credential, append_output, commit_index,
    max_assigned_index, next_output_index, output_line_count, run_lock,
)
from . import sources


def _resolve_provider(slug: str):
    try:
        return get_provider(slug)
    except KeyError as e:
        print(str(e), file=sys.stderr)
        return None


def console_observer(kind: str, payload: dict) -> None:
    """Print the plugin's own narration.

    Verification is part of the account, not a detail: if the confirmation link
    was never opened, the operator needs to see that on the console instead of
    inferring it from a shorter run.  Lifecycle emits (`proxy`,
    `account_success`) are already printed by `log()`, so only carries a
    message reach this line.
    """
    msg = payload.get("msg")
    if not msg:
        return
    step = payload.get("step") or kind
    who = payload.get("email") or ""
    log_raw(f"{step}: {who} {msg}".replace("  ", " ").strip())


def recover_command(args: List[str], provider_slug: str = "tokenharbor") -> int:
    """python register.py recover [socks5://host:port] [--provider=slug]"""
    proxy = None
    if args:
        proxy = parse_proxy_line(args[0])
        if proxy is None:
            print(f"bad proxy line: {args[0]}", file=sys.stderr)
            return 2
    provider_cls = _resolve_provider(provider_slug)
    if provider_cls is None:
        return 2

    rows = _pending_rows()
    if not rows:
        log_raw("RECOVER: no rows in pending.txt")
        return 0
    log_raw(f"RECOVER: {len(rows)} parked account(s) via {provider_slug}")

    output_file, counter_file = provider_cls.output_paths()
    # Read at call time: a moved bench or a test redirect must be honoured.
    creds_file = config.CREDENTIALS_FILE

    done, failed = [], []
    for email, password in rows:
        n = next_output_index(output_file, counter_file)
        try:
            provider = provider_cls(proxy) if provider_cls.needs_proxy \
                else provider_cls()
            api_key = provider.recover(email, password,
                                       provider.key_label(n), proxy)
            recovered = Account(
                provider=provider.slug, email=email, password=password,
                api_key=api_key, created_at=datetime.now(), proxy=None)
            append_output(
                provider.account_row(n, api_key, recovered), output_file)
            append_credential(
                provider.credential_row(n, email, password, recovered), creds_file)
            commit_index(n, output_file, counter_file)
            log_raw(f"RECOVER: wrote line {n} for {email}")
            done.append(email)
        except (AttemptFailed, SelectorMiss, ProxyDead) as e:
            log_raw(f"RECOVER: FAIL {email}: {type(e).__name__}: {str(e)[:160]}")
            failed.append((email, password))

    with open(PENDING_FILE, "w", encoding="utf-8") as f:
        for email, password in failed:
            f.write(f"{email}|{password}\n")
    log_raw(f"RECOVER_DONE: {len(done)} ok, {len(failed)} still pending")
    return 0 if done or not failed else 1


# ============================== MAIN ==============================

def dump_command(args: List[str], provider_slug: str = "tokenharbor") -> int:
    """python register.py dump [socks5://host:port] — save the signup page."""
    proxy = None
    if args:
        proxy = parse_proxy_line(args[0])
        if proxy is None:
            print(f"bad proxy line: {args[0]}", file=sys.stderr)
            return 2
    provider_cls = _resolve_provider(provider_slug)
    if provider_cls is None:
        return 2

    where = proxy.display() if proxy else "direct"
    log_raw(f"PAGE_DUMP target={SIGNUP_URL} proxy={where}")
    client = provider_cls(proxy) if provider_cls.needs_proxy else provider_cls()
    try:
        fields = client.open()
    except (SelectorMiss, AttemptFailed, ProxyDead) as e:
        log_raw(f"PAGE_DUMP_FAILED: {type(e).__name__}: {e}")
        if hasattr(client, "dump"):
            client.dump("dump_command")
        return 4 if isinstance(e, (SelectorMiss, AttemptFailed)) else 0

    stamp = time.strftime("%Y%m%d_%H%M%S")
    os.makedirs(LOG_DIR, exist_ok=True)
    path = os.path.join(LOG_DIR, f"page_signup_{stamp}.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(client.last_body)
    log_raw(f"PAGE_SAVED signup: {path} ({len(client.last_body)} chars) "
            f"url={client.last_url}")
    log_raw("PAGE_FIELDS " + " ".join(sorted(fields.keys())))
    log_raw("PAGE_DUMP_DONE")
    return 0


def _usage() -> str:
    slugs = ", ".join(cls.slug for cls in all_providers()) or "tokenharbor"
    return (
        "usage: python register.py <count> [workers] [options]\n"
        "       python register.py recover [socks5://host:port]\n"
        "       python register.py dump [socks5://host:port]\n"
        "\n"
        "options:\n"
        "  --provider=<slug>      provider plugin "
        f"(available: {slugs})\n"
        "  --source=proxyscrape   live SOCKS5 feed, ranked by uptime (default)\n"
        "  --source=harvest       every public list at once, deduped (widest)\n"
        "  --source=file          valid_socks5.txt, one host:port per line\n"
        "  --source=<path|url>    any proxy file or any feed in the same shape\n"
        "  --workers=N            parallel accounts (default 24)\n"
        "  --all                  ignore used_proxies.txt"
    )


def main() -> int:
    # P2: stdio reconfigure belongs to the entry point, not to config import.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    argv = sys.argv[1:]
    provider_slug = "tokenharbor"
    for arg in argv:
        if arg.startswith("--provider="):
            provider_slug = arg.split("=", 1)[1] or "tokenharbor"

    if len(argv) >= 1 and argv[0].lower() == "dump":
        return dump_command(argv[1:], provider_slug)
    if len(argv) >= 1 and argv[0].lower() == "recover":
        return recover_command(argv[1:], provider_slug)

    args = [a for a in argv if not a.startswith("--")]
    flags = {a.split("=", 1)[0]: (a.split("=", 1)[1] if "=" in a else "1")
             for a in argv if a.startswith("--")}

    if len(args) not in (1, 2):
        print(_usage(), file=sys.stderr)
        return 2
    try:
        target = int(args[0])
        if target <= 0:
            raise ValueError
    except ValueError:
        print("count must be a positive integer", file=sys.stderr)
        return 2

    provider_cls = _resolve_provider(provider_slug)
    if provider_cls is None:
        return 2

    try:
        workers = int(flags.get("--workers") or (args[1] if len(args) > 1 else 0))
    except (TypeError, ValueError):
        workers = 0
    if workers <= 0:
        workers = DEFAULT_WORKERS

    output_file, counter_file = provider_cls.output_paths()

    if provider_cls.needs_proxy:
        try:
            proxies, ranked = sources.resolve(
                flags.get("--source") or flags.get("--pool") or "proxyscrape",
                PROXY_FILE, PROXY_CACHE_FILE,
            )
        except SystemExit as e:
            print(str(e), file=sys.stderr)
            return 2

        if "--all" not in flags:
            used = load_used()
            fresh = [p for p in proxies if p.host_port not in used]
            log_raw(f"proxy pool: {len(proxies)} from source, "
                    f"{len(proxies) - len(fresh)} already spent, "
                    f"{len(fresh)} fresh")
            proxies = fresh
        if not proxies:
            print(f"no SOCKS5 proxies left in {PROXY_FILE} / {PROXY_CACHE_FILE}",
                  file=sys.stderr)
            return 2

        mail = (TempMailClient(order=provider_cls.mail_backends)
                if provider_cls.needs_email else None)
        provider_for_probe = provider_cls() if provider_cls.needs_proxy else None
        pool = ProxyPool(proxies,
                         batch=PROXY_BATCH_RANKED if ranked else PROXY_BATCH,
                         provider=provider_for_probe)
        log_raw(f"proxy probe: {pool.batch} candidates per round "
                f"({'ranked' if ranked else 'unranked'} source)")
    else:
        # A direct provider (its own API host, no exit in front) must not pay
        # for a SOCKS5 pool it will never use, and must not fail when the pool
        # file is empty.
        pool = DirectPool()
        mail = (TempMailClient(order=provider_cls.mail_backends)
                if provider_cls.needs_email else None)
        log_raw(f"provider={provider_slug} talks direct; no proxy pool needed")

    # The counter keeps numbers unique and never reuses a gap, so it also counts
    # attempts that produced nothing.  A target is a count of *accounts*, so the
    # progress it resumes from has to be the rows on disk -- resuming from the
    # counter made a `--target 100` stop at 100 assigned slots with 60 keys to
    # show for it, and the DONE line called the counter "rows" while doing so.
    assigned = max_assigned_index(output_file, counter_file)
    rows = output_line_count(output_file)
    if assigned:
        target_name = output_file or "output.txt"
        log_raw(f"resume: highest assigned account number is {assigned} "
                f"({target_name} rows: {rows})")
    if rows >= target:
        log_raw(f"DONE: target {target} already met ({rows} rows)")
        return 0

    with run_lock(output_file):
        return run_parallel(target, pool, mail, rows, workers,
                            provider_slug=provider_slug,
                            observer=console_observer)