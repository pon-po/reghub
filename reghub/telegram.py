# language: Python, file: reghub/telegram.py
"""TokenHarbor registrar: telegram layer.

One message per run, not one per account.  The rows travel as a file
attachment; the caption is the only place the provider's identity lives, so a
saved file can be traced back to the host and the model that produced it.
"""

import os
import re
import threading
from typing import Optional

import requests
from requests.exceptions import RequestException

from .config import TG_BOT_TOKEN, TG_GROUP_CHAT_ID, TG_OWNER_ID
from .log import log_raw, wait_backoff

CAPTION_LIMIT = 1024


# ============================== TELEGRAM ==============================

def tg_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def tg_send(chat_id: str, text: str) -> bool:
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    payload = {"chat_id": chat_id, "text": tg_escape(text), "parse_mode": "HTML"}
    delays = [2, 4, 8]
    for attempt in range(4):
        try:
            r = requests.post(url, json=payload, timeout=10)
            if r.status_code == 200:
                return True
            try:
                desc = r.json().get("description", "")
            except ValueError:
                desc = r.text[:200]
            log_raw(f"TG_RETRY: chat={chat_id} http={r.status_code} {desc}")
        except RequestException as e:
            log_raw(f"TG_RETRY: chat={chat_id} {e}")
        if attempt < 3:
            wait_backoff(delays[attempt])
    log_raw(f"TG_FAIL: {chat_id} retries exhausted")
    return False


def _caption(text: str) -> str:
    return text if len(text) <= CAPTION_LIMIT else text[:CAPTION_LIMIT - 1] + "…"


def tg_send_document(chat_id: str, file_path: str, caption: str,
                     filename: Optional[str] = None) -> bool:
    """Upload the rows file.  Text is escaped, the document is verbatim."""
    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendDocument"
    name = filename or os.path.basename(file_path)
    delays = [2, 4, 8]
    for attempt in range(4):
        try:
            with open(file_path, "rb") as handle:
                r = requests.post(
                    url,
                    data={"chat_id": chat_id,
                          "caption": _caption(tg_escape(caption)),
                          "parse_mode": "HTML"},
                    files={"document": (name, handle,
                                        "text/plain; charset=utf-8")},
                    timeout=30,
                )
            if r.status_code == 200:
                return True
            try:
                desc = r.json().get("description", "")
            except ValueError:
                desc = r.text[:200]
            log_raw(f"TG_RETRY: document chat={chat_id} http={r.status_code} {desc}")
        except (RequestException, OSError) as e:
            log_raw(f"TG_RETRY: document chat={chat_id} {e}")
        if attempt < 3:
            wait_backoff(delays[attempt])
    log_raw(f"TG_FAIL: document {chat_id} retries exhausted")
    return False


def summary_text(provider_name: str, base_url: str, models: list, saved: int,
                 target: int, written: int, cancelled: bool = False) -> str:
    """Caption: provider and base URL first, then what the key is good for."""
    head = "⏹ run stopped" if cancelled else "✅ run finished"
    lines = [
        f"{head}",
        f"Provider: {provider_name}",
        f"Base URL: {base_url or '-'}",
        f"Models: {', '.join(models) if models else 'not published'}",
        f"Accounts: {saved} of {target} (this run: {written} new rows)",
    ]
    return "\n".join(lines)


def notify_summary(provider_cls, rows_file: str, saved: int, target: int,
                   written: int, cancelled: bool = False) -> None:
    """Send the rows file to both chats with the provider's identity."""
    models: list = []
    worker = None
    first_key = _first_key(rows_file)
    if first_key:
        try:
            worker = provider_cls()
            models = worker.list_models(first_key) or []
        except Exception as e:
            log_raw(f"TG_MODELS: {type(e).__name__}: {str(e)[:120]}")

    caption = summary_text(
        provider_cls.display_name or provider_cls.slug,
        getattr(provider_cls, "base_url", "") or "",
        models, saved, target, written, cancelled,
    )

    if saved and os.path.exists(rows_file):
        for chat_id in (TG_GROUP_CHAT_ID, TG_OWNER_ID):
            if chat_id:
                tg_send_document(chat_id, rows_file, caption)
    else:
        # No rows: a document would be an empty attachment pretending to be a
        # result.  The caption alone says why the run ended.
        for chat_id in (TG_GROUP_CHAT_ID, TG_OWNER_ID):
            if chat_id:
                tg_send(chat_id, caption)


def notify_summary_async(provider_cls, rows_file: str, saved: int, target: int,
                         written: int, cancelled: bool = False):
    """Send the summary off the run's critical path, and hand back the thread.

    The caller joins it with a deadline.  A daemon thread alone would be
    killed the instant `main` returns, and the one message the operator is
    waiting for would never leave the machine.
    """

    def _run():
        try:
            notify_summary(provider_cls, rows_file, saved, target, written,
                           cancelled)
            log_raw(f"TG_SUMMARY: {provider_cls.slug} saved={saved} "
                    f"written={written} file={os.path.basename(rows_file)}")
        except Exception as e:
            log_raw(f"TG_FAIL: summary {type(e).__name__}: {str(e)[:120]}")

    thread = threading.Thread(target=_run, name="tg-summary", daemon=True)
    thread.start()
    return thread


def notify_cancelled(task_id: str, saved: int) -> None:
    """One line to both chats when a run is stopped on purpose.

    Accounts already written stay written; this only reports the tally so the
    operator does not have to reconcile Telegram against output.txt.
    """
    text = (f"⏹ TokenHarbor #{task_id} отменена. "
            f"Успело: {saved} аккаунтов.")
    tg_send(TG_GROUP_CHAT_ID, text)
    tg_send(TG_OWNER_ID, text)


def notify_cancelled_async(task_id: str, saved: int) -> None:
    """Same off-critical-path rule as `notify_summary_async`."""

    def _run():
        try:
            notify_cancelled(task_id, saved)
            log_raw(f"TG_CANCEL: task {task_id} saved={saved}")
        except Exception as e:
            log_raw(f"TG_FAIL: cancel {task_id} {type(e).__name__}: "
                    f"{str(e)[:120]}")

    threading.Thread(target=_run, name="tg-cancel", daemon=True).start()


def _first_key(rows_file: str) -> Optional[str]:
    """The first usable key in a rows file, for the `/models` call.

    Two shapes are possible: `id|key` and `provider|id|key`.  A legacy
    three-field `key|email|password` row is read as well, so an old file still
    yields a model list.
    """
    try:
        with open(rows_file, encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.strip()
                if not line:
                    continue
                parts = line.split("|")
                if len(parts) == 2:
                    return parts[1]
                if len(parts) == 4:
                    return parts[1]
                if len(parts) == 3 and re.fullmatch(r"\d+", parts[1]):
                    return parts[2]
                if len(parts) == 3:
                    return parts[0]
    except OSError:
        return None
    return None