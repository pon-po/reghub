# language: Python, file: reghub/store.py
"""Output file access: one lock, one append, one monotonic counter.

`output.txt` is UTF-8, LF, append-only, and rows are written in account-number
order by `CommitBuffer`.  Its shape is `n|api_key` by default; `[output]
row_format` in the panel config changes it, and the readers here follow the same
template, so a custom file still parses.

Numbering used to be `line_count + 1`, which reused a number after a stranded
account left a gap and minted `key_api_N` twice.  The counter file now records
the highest number ever assigned, gaps included.
"""

import os
import threading
import time
from contextlib import contextmanager

try:  # POSIX flock; Windows falls back to msvcrt byte-range locking
    import fcntl
except ImportError:  # pragma: no cover - platform split
    fcntl = None

try:
    import msvcrt
except ImportError:  # pragma: no cover - platform split
    msvcrt = None

from . import config, rowfmt

_LINE_LOCK = threading.Lock()


def _lines(target: str):
    """Non-empty rows of a file, newline stripped, missing file = no rows."""
    if not os.path.exists(target):
        return
    with open(target, encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.rstrip("\r\n")
            if line.strip():
                yield line


def _secret(creds: dict, scope: str, n: int) -> dict:
    return creds.get((scope, n)) or {}


# ============================== RUN LOCK ==============================

def _lock_path(output_file: str | None = None) -> str:
    return (output_file or config.OUTPUT_FILE) + ".lock"


def _acquire_file_lock(fh) -> None:
    if fcntl is not None:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        return
    while True:
        try:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
            return
        except OSError:  # held by another process; wait it out
            time.sleep(0.5)


def _release_file_lock(fh) -> None:
    try:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        else:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    except OSError:
        pass


@contextmanager
def run_lock(output_file: str | None = None):
    """Serialise whole runs across processes.

    A run computes its first account number once, from the counter file.  Two
    runs starting together therefore mint the same numbers, and `output.txt`
    ends up with two rows per number.  The counter is a single shared resource;
    holding an exclusive cross-process lock for the whole run is what keeps the
    numbering monotonic without rewriting the in-order commit buffer.
    """
    target = _lock_path(output_file)
    directory = os.path.dirname(target)
    if directory:
        os.makedirs(directory, exist_ok=True)
    fh = open(target, "a+b")
    try:
        if os.path.getsize(target) == 0:
            fh.write(b"\0")
            fh.flush()
        _acquire_file_lock(fh)
        yield
    finally:
        try:
            _release_file_lock(fh)
        finally:
            fh.close()


# ============================== READING ==============================

def parse_output_rows(path: str | None = None,
                      creds_path: str | None = None) -> list[dict]:
    """Parse output.txt, one account per line.

    The default shape is `n|api_key`; `[output] row_format` changes it and this
    reader follows the same template, so a custom file is read back without
    guessing.  Email and password are taken from the row when the template asks
    for them and from the credentials file otherwise.  A legacy
    `key|email|password` row still parses -- an old file must not stop the panel
    or an export from working.
    """
    target = path or config.OUTPUT_FILE
    creds = parse_credential_rows(creds_path)
    template = config.OUTPUT_ROW_FORMAT
    rows: list[dict] = []
    for line in _lines(target):
        values = rowfmt.parse(template, line) if template else None
        if values is not None:
            n = rowfmt.row_number(values, len(rows))
            api_key = values.get("api_key", "")
            email = values.get("email", "")
            password = values.get("password", "")
            if not email or not password:
                secret = _secret(creds, "tokenharbor", n)
                email = email or secret.get("email", "")
                password = password or secret.get("password", "")
        else:
            parts = line.split("|")
            if len(parts) >= 3:
                api_key, email, password = parts[0], parts[1], parts[2]
                n = len(rows) + 1
            elif len(parts) == 2:
                number, api_key = parts
                try:
                    n = int(number)
                except ValueError:
                    continue
                secret = _secret(creds, "tokenharbor", n)
                email = secret.get("email", "")
                password = secret.get("password", "")
            else:
                continue
        rows.append({
            "index": len(rows),
            "n": n,
            "api_key": api_key,
            "email": email,
            "password": password,
            "line": line,
        })
    return rows


def parse_credential_rows(path: str | None = None) -> dict:
    """Parse `credentials.txt`: `scope|n|email|password` -> {(scope, n): {...}}.

    The scope is `tokenharbor` or a provider slug.  `[output]
    credentials_format` may reshape the line, but it must keep `{provider}` and
    `{n}`: those two are the join key back to a rows file.  A malformed line is
    skipped: this file is a sidecar, and guessing a half-row would attach the
    wrong password to an account.
    """
    target = path or config.CREDENTIALS_FILE
    template = config.CREDENTIALS_ROW_FORMAT
    out: dict = {}
    for line in _lines(target):
        values = rowfmt.parse(template, line) if template else None
        if values is not None and "n" in values:
            n = rowfmt.row_number(values, len(out))
            scope = values.get("provider") or "tokenharbor"
        else:
            parts = line.split("|")
            if len(parts) != 4:
                continue
            scope, number, email, password = parts
            try:
                n = int(number)
            except ValueError:
                continue
            values = {"email": email, "password": password}
        out[(scope, n)] = {
            "email": values.get("email", ""),
            "password": values.get("password", ""),
        }
    return out


def parse_provider_rows(path: str | None = None,
                        creds_path: str | None = None) -> list[dict]:
    """Parse `output_providers.txt`: `provider|n|api_key` by default.

    `[output] provider_row_format` reshapes the line and this reader follows it.
    A legacy four-field `provider|key|email|password` row is still read, so an
    operator's existing file keeps working.  Anything else is skipped rather
    than guessed at.
    """
    target = path or config.PROVIDERS_OUTPUT_FILE
    creds = parse_credential_rows(creds_path)
    # The plugin default, not the TokenHarbor one: this file is shared by every
    # plugin and the slug column is what keeps their numberings apart.
    template = config.PROVIDER_ROW_FORMAT or "{provider}|{n}|{api_key}"
    rows: list[dict] = []
    for line in _lines(target):
        values = rowfmt.parse(template, line)
        # A legacy row has a key where the template expects a number; that is
        # the only unambiguous signal that the file predates the template.
        if values is not None and str(values.get("n", "")).strip().isdigit():
            n = rowfmt.row_number(values, len(rows))
            provider = values.get("provider") or ""
            api_key = values.get("api_key", "")
            email = values.get("email", "")
            password = values.get("password", "")
            if not email or not password:
                secret = _secret(creds, provider, n)
                email = email or secret.get("email", "")
                password = password or secret.get("password", "")
        else:
            parts = line.split("|")
            if len(parts) == 4:
                provider, api_key, email, password = parts
                n = len(rows) + 1
            elif len(parts) == 3:
                provider, number, api_key = parts
                try:
                    n = int(number)
                except ValueError:
                    continue
                secret = _secret(creds, provider, n)
                email = secret.get("email", "")
                password = secret.get("password", "")
            else:
                continue
        rows.append({
            "index": len(rows),
            "n": n,
            "provider": provider,
            "api_key": api_key,
            "email": email,
            "password": password,
            "line": line,
        })
    return rows


def _read_counter(path: str | None = None) -> int:
    target = path or config.OUTPUT_COUNTER_FILE
    try:
        with open(target, encoding="utf-8") as f:
            return max(0, int((f.read() or "0").strip() or 0))
    except (OSError, ValueError):
        return 0


def _write_counter(value: int, path: str | None = None) -> None:
    target = path or config.OUTPUT_COUNTER_FILE
    tmp = f"{target}.tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(f"{value}\n")
    os.replace(tmp, target)


def output_line_count(path: str | None = None) -> int:
    target = path or config.OUTPUT_FILE
    if not os.path.exists(target):
        return 0
    with open(target, encoding="utf-8", errors="replace") as f:
        return sum(1 for line in f if line.strip())


def max_assigned_index(output_file: str | None = None,
                       counter_file: str | None = None) -> int:
    """Highest number ever handed out, gaps included."""
    counter = _read_counter(counter_file)
    lines = output_line_count(output_file)
    return max(counter, lines)


def next_output_index(output_file: str | None = None,
                      counter_file: str | None = None) -> int:
    """The next account number.  Never reuses a gap."""
    return max_assigned_index(output_file, counter_file) + 1


def commit_index(n: int, output_file: str | None = None,
                 counter_file: str | None = None) -> None:
    """Record that number `n` has been assigned, even if no row follows."""
    with _LINE_LOCK:
        current = max(_read_counter(counter_file),
                      output_line_count(output_file))
        if n > current:
            _write_counter(n, counter_file)


# ============================== WRITING ==============================

def append_output(text: str, path: str | None = None) -> None:
    """The only append path in the project.

    `newline=""` is load-bearing: text mode would translate "\\n" to "\\r\\n"
    on Windows and silently break the frozen LF format.
    """
    target = path or config.OUTPUT_FILE
    with _LINE_LOCK:
        with open(target, "a", encoding="utf-8", newline="") as f:
            f.write(text + "\n")


def append_credential(text: str, path: str | None = None) -> None:
    """Append one `scope|n|email|password` line to the credentials sidecar."""
    append_output(text, path or config.CREDENTIALS_FILE)


# Backward-compatible private name used by old imports.
_append_output = append_output


def _next_output_index() -> int:
    """Deprecated alias; kept so old imports keep working."""
    return next_output_index()


def _pending_rows() -> list:
    """Parked accounts from pending.txt, deduplicated by email."""
    if not os.path.exists(config.PENDING_FILE):
        return []
    rows, seen = [], set()
    with open(config.PENDING_FILE, encoding="utf-8") as f:
        for line in f:
            line = line.strip().lstrip("\ufeff")
            if not line or "|" not in line:
                continue
            email, _, password = line.partition("|")
            if email in seen:
                continue
            seen.add(email)
            rows.append((email, password))
    return rows