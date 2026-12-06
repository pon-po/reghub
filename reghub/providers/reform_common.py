# language: Python, file: reghub/providers/reform_common.py
"""Shared plumbing for the reform autoreg adapters.

The adapters in `reform_*.py` wrap third-party registration scripts vendored
under `autoregs/` (see `autoregs/SOURCE.md`).  The rule is the same for all of
them: the external script is never rewritten in-tree -- it is copied to a
scratch directory, run as a subprocess, and its output file is parsed back
into a reghub `Account`.

Scratch isolation is not cosmetic.  `auto_register.py` appends to `keys.txt`
next to itself, the klio orchestrator appends `pending.jsonl`, and the engine
runs many workers in parallel: two registrations sharing one vendored copy
would race on the same file and credit the wrong key to the wrong slot.
A per-attempt copy makes every run self-contained and keeps the vendored tree
credential-free.
"""

import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
from abc import ABCMeta

# repo root: reghub/providers/reform_common.py -> parents[2]
REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]


class ReformScriptMeta(ABCMeta):
    """Class-level `registration_gate` evaluated live, not at import.

    `readiness()` and the run summary read `getattr(cls, "registration_gate")`,
    and the reform scripts' external dependencies (IMAP mailbox, 2captcha key,
    an acknowledged browser) come from the environment.  A class attribute
    frozen at import would let the panel claim "ready" to an operator who
    removed the credentials, and vice versa; the gate function is cheap, so it
    is resolved on every access instead.
    """

    @property
    def registration_gate(cls) -> str:
        fn = cls.__dict__.get("_gate")
        return fn()[0] if fn is not None else ""

    @property
    def registration_remedy(cls) -> str:
        fn = cls.__dict__.get("_gate")
        return fn()[1] if fn is not None else ""


def autoregs_dir() -> pathlib.Path:
    """Where the vendored scripts live (env-overridable for an external pool)."""
    override = os.environ.get("REFORM_AUTOREGS_DIR", "").strip()
    return pathlib.Path(override) if override else REPO_ROOT / "autoregs"


def script_dir(repo: str) -> pathlib.Path:
    """The vendored script directory, or raise the operator-readable block."""
    d = autoregs_dir() / repo
    if not d.is_dir():
        from ..errors import RegistrationBlocked

        raise RegistrationBlocked(
            repo,
            f"autoreg script directory missing: {d}",
            "clone the reform repo into autoregs/ (see autoregs/SOURCE.md) "
            "or point REFORM_AUTOREGS_DIR at an existing checkout")
    return d


def scratch_copy(repo: str, files, tag: str) -> pathlib.Path:
    """Copy the named vendored files into a fresh temp dir.

    Returns the directory; the caller deletes it when the attempt is done.
    """
    src = script_dir(repo)
    dst = pathlib.Path(tempfile.mkdtemp(prefix=f"reghub-{tag}-"))
    for name in files:
        path = src / name
        if not path.exists():
            from ..errors import RegistrationBlocked

            raise RegistrationBlocked(
                repo, f"vendored script missing: {name}",
                f"re-clone https://git.reformboss.com/reform/{repo} into "
                f"autoregs/ and copy {name} in")
        shutil.copy2(path, dst / name)
    return dst


def run_script(scratch: pathlib.Path, script: str, args, env: dict = None,
               timeout: int = 600, cwd: pathlib.Path = None):
    """Run a vendored script; (returncode, stdout, stderr) without ever raising
    on a non-zero exit -- the caller parses the script's own result format.

    `TimeoutExpired` surfaces as `AttemptFailed`: a hung mail wait is a lost
    account number, not a reason to keep the worker occupied forever.
    """
    from ..errors import AttemptFailed

    full_env = dict(os.environ)
    # A piped child on Windows writes cp1252 and dies on the scripts' `—`/`…`;
    # the output is decoded as UTF-8 below.
    full_env.setdefault("PYTHONIOENCODING", "utf-8")
    if env:
        full_env.update(env)
    try:
        proc = subprocess.run(
            [sys.executable, str(scratch / script), *[str(a) for a in args]],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=timeout, env=full_env, cwd=str(cwd or scratch))
    except subprocess.TimeoutExpired:
        raise AttemptFailed(f"{script}: timeout after {timeout}s")
    except OSError as e:
        raise AttemptFailed(f"cannot run {script}: {e}")
    return proc.returncode, proc.stdout or "", proc.stderr or ""


def proxy_url(proxy) -> str:
    """The requests-style proxy URL (`scheme://[user:pass@]host:port`)."""
    if proxy is None:
        return ""
    url = getattr(proxy, "requests_url", None)
    if callable(url):
        return url()
    return str(getattr(proxy, "display", lambda: str(proxy))())


def tail(text: str, limit: int = 200) -> str:
    return " ".join((text or "").split())[-limit:]
