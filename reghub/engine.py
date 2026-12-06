# language: Python, file: reghub/engine.py
"""Registration engine.

The engine owns shared policy only: proxy pool, mailbox client, numbering,
in-order output commits, Telegram and stop conditions.  Everything that is
specific to a target lives behind `BaseProvider`.
"""

import concurrent.futures as futures_mod
import threading
import time
from typing import Callable, List, Optional

from .config import (
    MAIL_ROUTE_HOPS, OUTPUT_FILE, PENDING_FILE, TG_SUMMARY_WAIT,
)
from .errors import (
    AccountStranded, AttemptFailed, CaptchaRequired, MailRouteBlocked,
    NetworkBlocked, ProxyDead, ProxyPoolExhausted, RegistrationBlocked,
    SelectorMiss, SignupsPaused, TaskCancelled, TempMailError,
    _RetryOnNewProxy,
)
from .log import log, log_raw, step_name, step_no
from .mail import TempMailClient
from .providers.base import Account, BaseProvider, RegistrationContext
from .providers.registry import get_provider
from .proxy import DirectPool, Proxy, ProxyPool
from .store import (
    append_credential, append_output, commit_index, next_output_index,
)
from .telegram import notify_summary_async

Observer = Optional[Callable[[str, dict], None]]


def _output_paths(provider) -> tuple:
    """`(rows_file, counter_file)` for a provider class or instance.

    A duck-typed test double may not declare the hook; it then falls back to
    the TokenHarbor files, which is exactly what an unmodified provider means.
    """
    hook = getattr(provider, "output_paths", None)
    if callable(hook):
        return hook()
    return None, None


def _make_provider(provider_cls, proxy: Proxy) -> BaseProvider:
    try:
        return provider_cls(proxy=proxy)
    except TypeError:
        return provider_cls()


def _account_row(provider, n: int, account: Account) -> str:
    """Render the rows line, passing the account when the provider accepts it.

    The third argument is what makes `{email}`, `{password}` and `{proxy}`
    available to a template.  A provider (or a test double) written against the
    old two-argument hook keeps working.
    """
    try:
        return provider.account_row(n, account.api_key, account)
    except TypeError:
        return provider.account_row(n, account.api_key)


def _credential_row(provider, n: int, account: Account) -> str:
    try:
        return provider.credential_row(n, account.email, account.password, account)
    except TypeError:
        return provider.credential_row(n, account.email, account.password)


def _dump(provider: BaseProvider, tag: str) -> None:
    dumper = getattr(provider, "dump", None)
    if callable(dumper):
        dumper(tag)


class CommitBuffer:
    """Writes output rows in account-number order even though workers finish
    out of order, so line 5 in the file is always account 5.

    Numbering is monotonic and never reused: a failed attempt leaves a gap
    instead of a duplicate, and the gap is recorded in the counter file.

    The account row and its credential row are written together, in the same
    order, so the sidecar never lags the record it describes.
    """

    def __init__(self, next_n: int, output_file: Optional[str] = None,
                 counter_file: Optional[str] = None,
                 creds_file: Optional[str] = None):
        self._next = next_n
        self._pending = {}
        self._dead = set()
        self._lock = threading.Lock()
        self.written = 0
        self.gaps = 0
        self.output_file = output_file
        self.counter_file = counter_file
        self.creds_file = creds_file

    def kill(self, n: int) -> None:
        with self._lock:
            self._dead.add(n)
            commit_index(n, self.output_file, self.counter_file)
            self._flush()

    def add(self, n: int, line: str, cred_line: Optional[str] = None) -> None:
        with self._lock:
            self._pending[n] = (line, cred_line)
            commit_index(n, self.output_file, self.counter_file)
            self._flush()

    def _write(self, n: int) -> None:
        line, cred_line = self._pending.pop(n)
        append_output(line, self.output_file)
        if cred_line is not None:
            append_credential(cred_line, self.creds_file)
        self.written += 1
        commit_index(n, self.output_file, self.counter_file)

    def _flush(self) -> None:
        while True:
            if self._next in self._pending:
                self._write(self._next)
                self._next += 1
            elif self._next in self._dead:
                self._dead.discard(self._next)
                self.gaps += 1
                commit_index(self._next, self.output_file, self.counter_file)
                self._next += 1
            else:
                break

    def drain(self) -> None:
        with self._lock:
            for n in sorted(self._pending):
                self._write(n)


class RunState:
    def __init__(self, target: int, done: int, observer: Observer = None,
                 should_stop: Optional[Callable[[], bool]] = None,
                 output_file: Optional[str] = None,
                 counter_file: Optional[str] = None,
                 creds_file: Optional[str] = None):
        self.target = target
        self.done = done
        self.slot = done
        self.freed: List[int] = []
        self.output_file = output_file
        self.creds_file = creds_file
        self.buffer = CommitBuffer(
            next_output_index(output_file, counter_file),
            output_file, counter_file, creds_file)
        self.lock = threading.Lock()
        self.fatal = 0
        self.started = time.monotonic()
        self.last_ok = self.started
        self.attempts = 0
        self.mail_streak = 0
        self.inflight = 0
        self.cancelled = False
        self.observer = observer
        self.should_stop = should_stop

    def _emit(self, kind: str, **payload) -> None:
        if self.observer is None:
            return
        try:
            self.observer(kind, payload)
        except Exception:
            pass

    def reserve(self) -> int:
        with self.lock:
            self.attempts += 1
            self.inflight += 1
            if self.freed:
                return self.freed.pop()
            self.slot += 1
            return self.slot

    def finished(self) -> None:
        with self.lock:
            self.inflight = max(0, self.inflight - 1)

    def release(self, n: int) -> None:
        with self.lock:
            if n not in self.freed:
                self.freed.append(n)

    def want_more(self) -> bool:
        with self.lock:
            if self.fatal:
                return False
            if self.done + self.inflight >= self.target:
                return False
        if self.is_cancelled():
            return False
        return True

    def is_cancelled(self) -> bool:
        """One predicate shared by the loop and every provider checkpoint.

        Latched: once the operator asks to stop, later checks stay true even if
        the source of truth (the DB row) is unavailable for a moment.
        """
        with self.lock:
            if self.cancelled:
                return True
        if self.should_stop is None:
            return False
        try:
            if not self.should_stop():
                return False
        except Exception:
            return False
        with self.lock:
            self.cancelled = True
        return True

    def note_success(self, n: int, account: Account,
                     provider: BaseProvider) -> None:
        self.buffer.add(
            n,
            _account_row(provider, n, account),
            _credential_row(provider, n, account),
        )
        with self.lock:
            self.done += 1
            self.last_ok = time.monotonic()
            self.mail_streak = 0
        self._emit("account_success", n=n, email=account.email,
                   proxy=account.proxy, provider=account.provider)

    def note_failure(self, n: int, reusable: bool = True,
                     reason: str = "") -> None:
        if reusable:
            self.release(n)
        else:
            self.buffer.kill(n)
        self._emit("account_failure", n=n, reusable=reusable,
                   step=step_name(), reason=reason[:300])

    def note_mail_blocked(self) -> None:
        with self.lock:
            self.mail_streak += 1

    def stop(self, code: int, why: str) -> None:
        with self.lock:
            if not self.fatal:
                self.fatal = code
                log_raw(f"STOP: {why} (exit {code})")


def attempt_account(state: RunState, pool: ProxyPool, mail: TempMailClient,
                    provider_cls, n: int, options: Optional[dict] = None) -> None:
    """One account number, as many exits as it takes (capped)."""
    t0 = time.monotonic()
    try:
        for hop in range(1, MAIL_ROUTE_HOPS + 1):
            try:
                _attempt_on_proxy(state, pool, mail, provider_cls, n, t0, hop,
                                  options or {})
                return
            except _RetryOnNewProxy as e:
                log(n, "mail-route", None, None, "FAIL",
                    f"hop {hop}/{MAIL_ROUTE_HOPS}: {e}")
                if hop == MAIL_ROUTE_HOPS:
                    break
        state.note_failure(n, reason="mail route exhausted")
    finally:
        state.finished()


def _attempt_on_proxy(state: RunState, pool: ProxyPool, mail: TempMailClient,
                      provider_cls, n: int, t0: float, hop: int,
                      options: dict) -> None:
    """One full attempt on one proxy. Never raises except `_RetryOnNewProxy`."""
    try:
        proxy = pool.take()
    except ProxyPoolExhausted:
        # The reason is the whole point of the row: without it the console
        # showed six `attempt #N failed:` lines with nothing after the colon.
        state.note_failure(n, reason="no proxy left (pool exhausted)")
        state.stop(3, "PROXY_POOL_EXHAUSTED: no proxy left")
        return

    log(n, "proxy", None, proxy.display(), "OK", f"slot={n}")
    state._emit("proxy", n=n, proxy=proxy.display())

    provider = _make_provider(provider_cls, proxy)
    reuse = False
    try:
        ctx = RegistrationContext(
            email=options.get("email", ""),
            password=options.get("password") or provider.account_password,
            proxy=proxy,
            log=state.observer,
            n=n,
            mail=mail,
            options=options,
            is_cancelled=state.is_cancelled,
        )
        account = provider.register(ctx)

        state.note_success(n, account, provider)
        reuse = True
        target_file = _output_paths(provider)[0] or OUTPUT_FILE
        log(n, "output", account.email, proxy.display(), "OK",
            f"{target_file} line={n}")
        log(n, "account", account.email, proxy.display(), "OK",
            f"progress={state.done}/{state.target} "
            f"in {time.monotonic() - t0:.0f}s")

    except TaskCancelled as e:
        # Not a failure of the account, the exit or the site: the operator
        # asked to stop.  Nothing is written, the number is not burned and the
        # proxy goes back into the pool.
        log(n, "cancel", None, proxy.display(), "STOP",
            f"cancelled during {e or 'step'}")
        with state.lock:
            state.cancelled = True
        reuse = True
        state._emit("cancelled", n=n, step=step_name())

    except NetworkBlocked as e:
        log(n, "account", None, proxy.display(), "FAIL",
            f"network blocked ({str(e)[:120]}) -> rest this network for an hour")
        _dump(provider, "network_blocked")
        # The site counts sign-ups per network and says "an hour": record the
        # exit and its /24 so neither this run nor the next one spends a
        # mailbox learning the same thing.
        blocker = getattr(pool, "block", None)
        if blocker is not None:
            blocker(proxy, str(e))
        state.note_failure(n, reason=f"network blocked: {e}")

    except AccountStranded as e:
        with state.lock:
            with open(PENDING_FILE, "a", encoding="utf-8") as f:
                f.write(f"{e.email}|{provider.account_password}\n")
        log(n, "stranded", e.email, proxy.display(), "FAIL", str(e))
        log_raw(f"PENDING: {e.email} -> {PENDING_FILE} "
                "(run `python register.py recover` to pull its key)")
        state.note_failure(n, reusable=False, reason=f"stranded: {e}")
        reuse = True

    except SelectorMiss as e:
        log(n, "selector", None, proxy.display(), "FAIL",
            f"SELECTOR_MISS step={step_no()} ({step_name()}): {e}")
        _dump(provider, f"selector_{step_name()}")
        state.note_failure(n, reusable=step_no() <= 6,
                           reason=f"selector miss: {e}")
        if step_no() <= 6:
            state.stop(4, "the SSR signup form no longer carries its action "
                          "fields; the wire contract changed")
        else:
            log_raw("SELECTOR_MISS after signup: continuing with the next proxy")

    except MailRouteBlocked as e:
        state.note_mail_blocked()
        raise _RetryOnNewProxy(str(e)[:160])

    except TempMailError as e:
        log_raw(f"TEMPMAIL_FATAL: {e}")
        _dump(provider, "tempmail")
        state.note_failure(n, reason=f"mail: {e}")
        with state.lock:
            state.mail_streak += 1
            streak = state.mail_streak
        if streak >= 3:
            state.stop(5, f"mail backends down {streak}x in a row")

    except ProxyDead as e:
        log(n, "proxy-drop", None, proxy.display(), "FAIL", str(e))
        _dump(provider, "proxy_drop")
        bury = getattr(pool, "bury", None)
        if bury is not None:
            bury(proxy, str(e))
        state.note_failure(n, reason=f"proxy dead: {e}")

    except CaptchaRequired as e:
        log(n, "captcha", None, proxy.display(), "FAIL", str(e))
        _dump(provider, "captcha_required")
        state.note_failure(n, reason=f"captcha: {e}")

    except SignupsPaused as e:
        log(n, "paused", None, proxy.display(), "FAIL", str(e))
        _dump(provider, "signups_paused")
        state.note_failure(n, reason=f"paused: {e}")
        state.stop(7, "site reports signups are paused")

    except RegistrationBlocked as e:
        # A gate is about the site, not this exit: no other proxy will produce
        # a Turnstile token or unblock a disposable-domain list.  Stop once,
        # with the reason, instead of spinning through the pool.
        log(n, "gate", None, proxy.display(), "STOP", str(e))
        _dump(provider, "registration_blocked")
        state.note_failure(n, reason=f"gated: {e}")
        state.stop(6, f"registration gated for {e.provider}: {e.gate}")

    except AttemptFailed as e:
        log(n, "account", None, proxy.display(), "FAIL", str(e))
        _dump(provider, f"attempt_failed_{step_name()}")
        state.note_failure(n, reason=f"attempt failed: {e}")

    except Exception as e:  # a worker must never take the run down silently
        log(n, "worker", None, proxy.display(), "FAIL",
            f"{type(e).__name__}: {str(e)[:200]}")
        _dump(provider, "worker_exception")
        state.note_failure(n, reason=f"{type(e).__name__}: {e}")

    finally:
        if reuse:
            pool.give_back(proxy)
        else:
            pool.discard(proxy)


def run_parallel(target: int, pool: ProxyPool, mail: TempMailClient,
                 done: int, workers: int, provider_slug: str = "tokenharbor",
                 observer: Observer = None,
                 should_stop: Optional[Callable[[], bool]] = None,
                 options: Optional[dict] = None) -> int:
    provider_cls = get_provider(provider_slug)
    output_file, counter_file = _output_paths(provider_cls)
    # Read at call time, not at import: a test or a moved bench redirects the
    # sidecar path and the engine must follow.
    from . import config as _config

    creds_file = _config.CREDENTIALS_FILE
    state = RunState(target, done, observer=observer,
                     should_stop=should_stop, output_file=output_file,
                     counter_file=counter_file, creds_file=creds_file)
    need = target - done
    asked = workers
    keep_going = bool(getattr(pool, "keep_going", False))
    if keep_going:
        workers = max(1, min(workers, need + 4))
    else:
        workers = max(1, min(workers, need + 4, max(1, pool.remaining())))
    pool_note = ("direct (no proxy)" if isinstance(pool, DirectPool)
                 else f"{pool.remaining()} proxies in pool")
    # The run line is the one operators read, so it states what actually runs;
    # the caller's request is a footnote, not a second truth.
    clamp = f" (asked {asked})" if asked != workers else ""
    log_raw(f"run: need {need} more, {workers} parallel workers{clamp}, "
            f"{pool_note}, provider={provider_slug}")

    futures = {}
    with futures_mod.ThreadPoolExecutor(max_workers=workers) as ex:
        while True:
            while state.want_more() and len(futures) < workers:
                if pool.remaining() == 0 and not keep_going:
                    break
                n = state.reserve()
                fut = ex.submit(attempt_account, state, pool, mail,
                                provider_cls, n, options)
                futures[fut] = time.monotonic()
            if not futures:
                break
            finished, _ = futures_mod.wait(
                list(futures), return_when=futures_mod.FIRST_COMPLETED)
            for fut in finished:
                futures.pop(fut, None)
                exc = fut.exception()
                if exc is not None:
                    log_raw(f"WORKER_CRASH: {type(exc).__name__}: {str(exc)[:200]}")
            if not state.want_more():
                if not state.fatal and not state.cancelled:
                    log_raw(f"target reached: {state.done}/{target}; "
                            f"waiting for {len(futures)} in-flight account(s)")
                futures_mod.wait(list(futures))
                break
            if pool.remaining() == 0 and not futures and not keep_going:
                break
            if state.fatal:
                futures_mod.wait(list(futures))
                break

    state.buffer.drain()
    secs = time.monotonic() - state.started
    made = state.done - done
    rate = secs / max(1, made)
    ok_pct = 100.0 * made / max(1, state.attempts)
    log_raw(f"DONE: {state.done}/{target} accounts in "
            f"{state.output_file or OUTPUT_FILE} "
            f"({state.buffer.written} written this run, "
            f"{state.buffer.gaps} gap(s), {secs:.0f}s, "
            f"{rate:.1f}s per account, "
            f"{made}/{state.attempts} attempts succeeded ({ok_pct:.0f}%), "
            f"{state.attempts / max(1, secs) * 60:.1f} attempts/min)")

    # One message per run, not one per account: the operator asked for the
    # result as a file at the end, with the provider's own identity attached.
    # The join is bounded: a dead Telegram must not hold a finished run open.
    thread = notify_summary_async(
        provider_cls,
        output_file or OUTPUT_FILE,
        saved=state.done,
        target=target,
        written=state.buffer.written,
        cancelled=state.cancelled,
    )
    if thread is not None:
        thread.join(timeout=TG_SUMMARY_WAIT)

    if state.cancelled:
        return 130
    if state.fatal:
        return state.fatal
    return 0 if state.done >= target else 3