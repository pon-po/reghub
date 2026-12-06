# language: Python, file: backend/app/services/mail.py
"""Temp-mail smoke test: allocate one address and read its inbox.

The test uses the same backend the worker will use, so "test" means "this is
the chain a run will get": the panel's `temp_mail.provider` and its token, not
whatever the module default happened to be at import.
"""

import time

from reghub.mail import TempMailClient
from reghub.proxy import parse_proxy_line

from ..core.config import load_config
from . import runtime


def smoke_test(proxy_line: str = "") -> dict:
    proxy = parse_proxy_line(proxy_line) if proxy_line.strip() else None
    started = time.monotonic()
    cfg = load_config()
    runtime.apply(cfg)
    order = runtime.mail_order(cfg)
    client = TempMailClient(order=order)
    try:
        address = client.create_address(proxy)
        messages = client.get_messages(address, proxy)
        return {
            "ok": True,
            "address": address,
            "messages": len(messages),
            "elapsed": round(time.monotonic() - started, 2),
            "error": "",
        }
    except Exception as exc:
        return {
            "ok": False,
            "address": "",
            "messages": 0,
            "elapsed": round(time.monotonic() - started, 2),
            "error": f"{type(exc).__name__}: {str(exc)[:200]}",
        }