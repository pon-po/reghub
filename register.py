# language: Python, file: register.py, target: Windows 11 / CPython 3.11+
"""Entry point: `python register.py <count> [workers]`.

The implementation lives in the `reghub` package:

    config       constants, timeouts, paths, env loading
    errors       exception types (each one maps to a policy in the engine)
    log          stdout format, step tracking, failure page dumps
    proxy        proxy parsing, liveness probe, rotating pool
    sources      proxy list sources (proxyscrape / cache / file / harvest)
    health       proxy_health.db: alive/dead/blocked clocks
    mail         disposable-mail backends and the routing rules around them
    httpflow     shared HTTP helpers for the provider chains
    site         site constants/validation helpers
    consent      consent/dialog handling primitives
    turnstile    client for the external Turnstile solver service
    store        output.txt / credentials.txt / pending.txt access
    telegram     two-message notification, fire-and-forget
    engine       parallel worker pool, numbering, commit buffer
    cli          argument parsing and the recover/dump subcommands
    providers/   BaseProvider + one adapter per target site
"""

import sys

from reghub.cli import main

if __name__ == "__main__":
    sys.exit(main())