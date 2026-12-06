# language: Python, file: tools/provider_keys.py, target: Windows 11 / CPython 3.11+
"""Operator path for a provider key that the registrar could not mint.

Every free-tier target in `docs/providers.md` puts a gate in front of its signup:
a Turnstile widget, a Cloudflare managed challenge, a Clerk widget, or a
disposable-domain blocklist.  This project does not bypass any of them, so the
honest way to fill `output_providers.txt` is: the operator registers in a
browser, pastes the key here, and the tool proves the key works before it
touches the file.

    python tools/provider_keys.py list
    python tools/provider_keys.py add --provider=cheapllm --key=sk-... \\
        --email=me@example.com --password=...
    python tools/provider_keys.py recover --provider=iteracompute \\
        --email=me@example.com --password=...
    python tools/provider_keys.py probe
    python tools/provider_keys.py probe --provider=iteracompute

`add` never writes on a failed check.  `recover` signs in with the account the
operator made in a browser and pulls the key the site already holds -- only the
providers whose login is not captcha-gated offer it, and the key is proved
against the chat endpoint before it is written.  `probe` re-verifies every
stored row and reports the ones that stopped answering, so a dead key is
visible instead of sitting in the file looking alive.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from reghub import config, store                      # noqa: E402
from reghub.errors import (                           # noqa: E402
    AttemptFailed, ProxyDead, SelectorMiss,
)
from reghub.providers.base import BaseProvider        # noqa: E402
from reghub.providers.registry import (               # noqa: E402
    all_providers, get_provider,
)


# ============================== HELPERS ==============================

def _flags(argv: list[str]) -> dict:
    out = {}
    for arg in argv:
        if not arg.startswith("--"):
            continue
        if "=" in arg:
            name, value = arg.split("=", 1)
        else:
            name, value = arg, "1"
        out[name[2:]] = value
    return out


def _instance(slug: str):
    provider_cls = get_provider(slug)
    try:
        return provider_cls()
    except TypeError:
        return provider_cls(None)


def _rows() -> list[dict]:
    return store.parse_provider_rows()


def _format_result(status: int, kind: str, detail: str) -> str:
    head = f"http {status}" if status else "no response"
    return f"{kind:<15} {head:<10} {detail[:120]}"


# ============================== COMMANDS ==============================

def cmd_list() -> int:
    rows = _rows()
    per_slug = {}
    for row in rows:
        per_slug[row["provider"]] = per_slug.get(row["provider"], 0) + 1

    print(f"{'slug':<12} {'model':<34} {'rows':>4}  gate / note")
    print("-" * 100)
    for cls in all_providers():
        gate = (getattr(cls, "registration_gate", "")
                or "registrar can create accounts")
        print(f"{cls.slug:<12} "
              f"{(getattr(cls, 'model', '') or '-'): <34} "
              f"{per_slug.get(cls.slug, 0):>4}  {gate[:44]}")
    print()
    print(f"rows in {config.PROVIDERS_OUTPUT_FILE}: {len(rows)}")
    unknown = sorted(set(per_slug) - {cls.slug for cls in all_providers()})
    if unknown:
        print(f"rows with an unknown provider: {', '.join(unknown)}")
        return 1
    return 0


def cmd_add(flags: dict) -> int:
    slug = (flags.get("provider") or "").strip()
    key = (flags.get("key") or "").strip()
    if not slug or not key:
        print("add needs --provider=<slug> and --key=<api key>", file=sys.stderr)
        return 2
    if "|" in key:
        print("the key contains '|', which would break the row format",
              file=sys.stderr)
        return 2

    try:
        provider = _instance(slug)
    except KeyError as e:
        print(str(e), file=sys.stderr)
        return 2

    existing = {row["api_key"]: row for row in _rows()}
    if key in existing:
        print(f"already recorded as line {existing[key]['n']}; nothing written")
        return 0

    print(f"checking {slug} key against {provider.base_url}/chat/completions "
          f"(model {provider.model})")
    result = provider.smoke_test(key)
    print(" ", _format_result(result["status"], result["kind"], result["detail"]))

    if result["kind"] != "valid":
        print("refusing to write: the key did not answer with 200 "
              "(no row, no counter bump)", file=sys.stderr)
        return 1

    email = (flags.get("email") or "").strip() or "-"
    password = (flags.get("password") or "").strip() or "-"

    output_file, counter_file = provider.output_paths()
    n = store.next_output_index(output_file, counter_file)
    store.append_output(provider.account_row(n, key), output_file)
    if email != "-" or password != "-":
        store.append_credential(
            provider.credential_row(n, email, password), config.CREDENTIALS_FILE)
    store.commit_index(n, output_file, counter_file)
    print(f"line {n} -> {output_file}")
    return 0


def cmd_recover(flags: dict) -> int:
    """Sign in with a browser-made account and pull the key the site holds."""
    slug = (flags.get("provider") or "").strip()
    email = (flags.get("email") or "").strip()
    password = (flags.get("password") or "").strip()
    if not slug or not email or not password:
        print("recover needs --provider=<slug> --email=<e> --password=<p>",
              file=sys.stderr)
        return 2

    try:
        provider = _instance(slug)
    except KeyError as e:
        print(str(e), file=sys.stderr)
        return 2

    if type(provider).recover is BaseProvider.recover:
        print(f"{slug} has no recover path: its login is gated the same way as "
              f"its signup. Use `add --provider={slug} --key=...` instead.",
              file=sys.stderr)
        return 1

    output_file, counter_file = provider.output_paths()
    n = store.next_output_index(output_file, counter_file)
    print(f"signing in as {email} via {slug} (line {n})")
    try:
        key = provider.recover(email, password, provider.key_label(n))
    except (AttemptFailed, SelectorMiss, ProxyDead) as e:
        print(f"no key: {type(e).__name__}: {str(e)[:200]}", file=sys.stderr)
        return 1

    # The console proved the key already; this second call is the write gate,
    # so a key that stopped answering between the two is never recorded.
    result = provider.smoke_test(key)
    print(" ", _format_result(result["status"], result["kind"], result["detail"]))
    if result["kind"] != "valid":
        print("refusing to write: recovery produced a key that does not answer",
              file=sys.stderr)
        return 1

    store.append_output(provider.account_row(n, key), output_file)
    store.append_credential(provider.credential_row(n, email, password),
                            config.CREDENTIALS_FILE)
    store.commit_index(n, output_file, counter_file)
    print(f"line {n} -> {output_file}")
    return 0


def cmd_probe(flags: dict) -> int:
    wanted = (flags.get("provider") or "").strip()
    rows = [r for r in _rows() if not wanted or r["provider"] == wanted]
    if not rows:
        print("no rows to probe", file=sys.stderr)
        return 2

    invalid = transport = 0
    for row in rows:
        slug = row["provider"]
        try:
            provider = _instance(slug)
        except KeyError:
            print(f"[{row['n']}] {slug:<12} unknown provider")
            invalid += 1
            continue
        result = provider.smoke_test(row["api_key"])
        if result["kind"] == "valid":
            print(f"[{row['n']}] {slug:<12} " +
                  _format_result(result["status"], result["kind"],
                                 result["detail"]))
        elif result["kind"] == "invalid":
            invalid += 1
            print(f"[{row['n']}] {slug:<12} " +
                  _format_result(result["status"], result["kind"],
                                 result["detail"]))
        else:
            transport += 1
            print(f"[{row['n']}] {slug:<12} " +
                  _format_result(result["status"], result["kind"],
                                 result["detail"]))

    print()
    print(f"{len(rows) - invalid - transport} valid, {invalid} invalid, "
          f"{transport} unreachable")
    return 0 if not invalid and not transport else 1


def _usage() -> str:
    return (
        "usage: python tools/provider_keys.py <command> [options]\n"
        "\n"
        "commands:\n"
        "  list                          plugins, models, row counts, gates\n"
        "  add --provider=<slug> --key=<k> [--email=<e>] [--password=<p>]\n"
        "                                verify the key, then append the row\n"
        "  recover --provider=<slug> --email=<e> --password=<p>\n"
        "                                sign in and pull the site's own key\n"
        "  probe [--provider=<slug>]     re-check every stored key\n"
    )


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass

    argv = sys.argv[1:]
    if not argv or argv[0] in ("-h", "--help", "help"):
        print(_usage())
        return 0

    command, flags = argv[0].lower(), _flags(argv[1:])
    if command == "list":
        return cmd_list()
    if command == "add":
        return cmd_add(flags)
    if command == "recover":
        return cmd_recover(flags)
    if command == "probe":
        return cmd_probe(flags)
    print(f"unknown command: {command}\n\n{_usage()}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())