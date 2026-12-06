# language: Python, file: backend/app/api/auth.py
"""Owner login: one local user, bcrypt password, revocable JWT sessions.

The panel is local, but it hands out real API keys, so the API is closed by
default.  `main.py` mounts every existing router behind `get_current_user`;
only `/api/auth/login` and `/api/health` stay public.

A native EventSource (the SSE console) and a plain `<a download>` cannot set
an `Authorization` header, so the login response also sets an httpOnly cookie
for same-origin GETs.  The token itself still goes to localStorage, which is
the contract the frontend was built around.
"""

import logging
import secrets
import time
from collections import deque
from threading import Lock

import bcrypt
import json
import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from ..core import config, db
from .deps import COOKIE, get_current_user, unauthorized  # noqa: F401 (re-export)

router = APIRouter(prefix="/api/auth")

DEFAULT_TTL_HOURS = 24
BCRYPT_ROUNDS = 12

# A local panel still deserves a brake on password guessing.  Ten misses per
# five minutes is generous for a human and useless for a script.
MAX_FAILURES = 10
FAILURE_WINDOW = 300
_ATTEMPTS: dict[str, deque] = {}
_ATTEMPTS_LOCK = Lock()


class AuthEnv(BaseSettings):
    """`REGHUB_AUTH_*` in `.env` wins over the `[auth]` TOML block."""

    model_config = SettingsConfigDict(
        env_file=config.ROOT / ".env", extra="ignore",
        env_prefix="REGHUB_AUTH_",
    )
    username: str = ""
    password: SecretStr = SecretStr("")
    jwt_secret: SecretStr = SecretStr("")
    ttl_hours: int = DEFAULT_TTL_HOURS


def _ttl_seconds() -> int:
    """Session lifetime: `.env` (`REGHUB_AUTH_TTL_HOURS`) > `[auth].ttl_hours`
    > 24 h.  Read per login so an operator can change it without a restart;
    sessions already issued keep the expiry they were created with."""
    hours = getattr(AuthEnv(), "ttl_hours", 0) or 0
    if not hours:
        hours = config._read_toml(config.CONFIG_LOCAL).get(
            "auth", {}).get("ttl_hours", 0)
    try:
        hours = int(hours)
    except (TypeError, ValueError):
        hours = 0
    return (hours if hours > 0 else DEFAULT_TTL_HOURS) * 3600


def _throttled(key: str) -> bool:
    now = time.time()
    with _ATTEMPTS_LOCK:
        tries = _ATTEMPTS.setdefault(key, deque())
        while tries and now - tries[0] > FAILURE_WINDOW:
            tries.popleft()
        return len(tries) >= MAX_FAILURES


def _record_failure(key: str) -> None:
    with _ATTEMPTS_LOCK:
        _ATTEMPTS.setdefault(key, deque()).append(time.time())


def _store_secret(secret: str) -> None:
    """Keep a generated signing key next to the owner block.

    `config.local.toml` is the file the operator already edits, so the key
    stays visible and survives a restart.  The database copy below is the
    fallback when that file cannot be written.
    """
    try:
        current = config.CONFIG_LOCAL.read_text(encoding="utf-8")
    except OSError:
        current = ""
    if "[auth]" not in current:
        current = current.rstrip() + (
            "\n\n[auth]\n"
            f'jwt_secret = "{secret}"\n'
        )
        config.CONFIG_LOCAL.write_text(current, encoding="utf-8")


def initialize() -> str:
    """Return the signing key and seed the first owner if the table is empty."""
    local = config._read_toml(config.CONFIG_LOCAL).get("auth", {})
    env = AuthEnv()
    key = env.jwt_secret.get_secret_value() or local.get("jwt_secret")
    if key and len(key.encode()) < 32:
        raise ValueError("auth.jwt_secret requires at least 32 bytes")

    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if not key:
            row = conn.execute(
                "SELECT signing_key FROM auth_settings WHERE id = 1"
            ).fetchone()
            if row:
                # Never rotate on restart: every live token would stop working.
                key = row["signing_key"]
            else:
                key = secrets.token_urlsafe(48)
                try:
                    _store_secret(key)
                except OSError:
                    logging.getLogger(__name__).warning(
                        "Could not persist the auth secret; using the database")
                conn.execute(
                    "INSERT OR REPLACE INTO auth_settings VALUES (1, ?)",
                    (key,))

        if conn.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return key

        username = env.username or local.get("username")
        password = env.password.get_secret_value() or local.get("password")
        if not username or not password:
            logging.getLogger(__name__).warning(
                "No owner configured; protected routes stay locked. "
                "Set [auth] username/password in backend/config.local.toml")
            return key
        if len(password.encode()) > 72:
            raise ValueError("auth.password must be at most 72 bytes (bcrypt)")
        conn.execute(
            "INSERT INTO users (username, password_hash, created_at) "
            "VALUES (?, ?, ?)",
            (username,
             bcrypt.hashpw(password.encode(),
                           bcrypt.gensalt(rounds=BCRYPT_ROUNDS)),
             time.time()),
        )
        logging.getLogger(__name__).info(
            "Created the first owner from config: %s", username)
    return key


class Login(BaseModel):
    username: str
    password: SecretStr


@router.post("/login")
def login(payload: Login, request: Request, response: Response) -> dict:
    # Throttle on the pair: a shared address must not lock the owner out.
    where = request.client.host if request.client else ""
    key = f"{where}:{payload.username}"
    if _throttled(key):
        raise HTTPException(429, "Too many attempts, try again later")

    password = payload.password.get_secret_value().encode()
    with db.connect() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ?", (payload.username,)
        ).fetchone()
        ok = (row is not None and 0 < len(password) <= 72
              and bcrypt.checkpw(password, row["password_hash"]))
        if not ok:
            _record_failure(key)
            raise unauthorized()

        ttl = _ttl_seconds()
        expires = int(time.time()) + ttl
        session = secrets.token_urlsafe(24)
        conn.execute("DELETE FROM auth_sessions WHERE expires <= ?",
                     (int(time.time()),))
        conn.execute(
            "INSERT INTO auth_sessions (jti, user_id, expires) VALUES (?, ?, ?)",
            (session, row["id"], expires))
        token = jwt.encode(
            {"sub": str(row["id"]), "jti": session, "exp": expires},
            request.app.state.signing_key, algorithm="HS256")

    response.set_cookie(
        COOKIE, token, httponly=True, samesite="strict", max_age=ttl,
        path="/api", secure=request.url.scheme == "https",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"token": token, "user": {"username": row["username"]}}


@router.get("/me")
def me(user: tuple[str, str] = Depends(get_current_user)) -> dict:
    return {"username": user[0]}


@router.post("/logout")
def logout(response: Response,
           user: tuple[str, str] = Depends(get_current_user)) -> dict:
    with db.connect() as conn:
        conn.execute("DELETE FROM auth_sessions WHERE jti = ?", (user[1],))
    response.delete_cookie(COOKIE, path="/api")
    return {"ok": True}


# -- Telegram Mini App --------------------------------------------------------

class TelegramLogin(BaseModel):
    """Raw `Telegram.WebApp.initData` query string, verbatim from the client."""

    init_data: str


def _verify_init_data(init_data: str, bot_token: str) -> dict:
    """Validate the Mini App handshake and return the `user` payload.

    Telegram signs the sorted field list exactly as it arrives (still
    url-encoded); the check is the official recipe from the Mini Apps docs.
    Only the `user` field is decoded afterwards.  A replay window keeps a
    captured string from living forever.
    """
    import hmac
    import hashlib
    import urllib.parse

    raw: list[tuple[str, str]] = []
    for part in init_data.split("&"):
        if "=" in part:
            key, _, value = part.partition("=")
            raw.append((key, value))
    received_hash = dict(raw).pop("hash", "")
    if not received_hash:
        raise HTTPException(401, "initData is not signed")
    check_string = "\n".join(f"{k}={v}" for k, v in sorted(raw)
                             if k != "hash")
    secret = hmac.new(b"WebAppData", bot_token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check_string.encode(),
                        hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received_hash):
        raise HTTPException(401, "initData signature mismatch")
    # Signed bytes verified; now the payload may be decoded.  This is a
    # form-urlencoded string: `+` means a space (a literal plus arrives as
    # %2B), so unquote_plus is the faithful decoder.
    values = {k: urllib.parse.unquote_plus(v) for k, v in raw if k != "hash"}
    try:
        auth_date = int(values.get("auth_date", "0"))
    except ValueError:
        raise HTTPException(401, "initData auth_date is broken") from None
    if not auth_date or time.time() - auth_date > 300:
        raise HTTPException(401, "initData is stale")
    try:
        return json.loads(values.get("user", ""))
    except ValueError:
        raise HTTPException(401, "initData user is broken") from None


@router.post("/telegram")
def telegram_login(payload: TelegramLogin, request: Request,
                   response: Response) -> dict:
    """Exchange Mini App `initData` for the owner's regular JWT session.

    Only the configured `telegram.owner_id` gets a session; everyone else
    meets the same closed doors as an anonymous browser.
    """
    from ..core.config import load_config

    cfg = load_config()
    token_value = cfg.telegram.bot_token
    owner = str(cfg.telegram.owner_id or "")
    if not token_value or not owner:
        raise HTTPException(503, "Telegram login is not configured")
    user = _verify_init_data(payload.init_data, token_value)
    if str(user.get("id")) != owner:
        raise unauthorized()

    ttl = _ttl_seconds()
    expires = int(time.time()) + ttl
    session = secrets.token_urlsafe(24)
    with db.connect() as conn:
        row = conn.execute(
            "SELECT id, username FROM users ORDER BY id LIMIT 1").fetchone()
        if row is None:
            # No local owner seeded: nothing to hand a session to.
            raise HTTPException(503, "No owner account exists yet")
        conn.execute("DELETE FROM auth_sessions WHERE expires <= ?",
                     (int(time.time()),))
        conn.execute(
            "INSERT INTO auth_sessions (jti, user_id, expires) VALUES (?, ?, ?)",
            (session, row["id"], expires))
    token = jwt.encode(
        {"sub": str(row["id"]), "jti": session, "exp": expires},
        request.app.state.signing_key, algorithm="HS256")
    response.set_cookie(
        COOKIE, token, httponly=True, samesite="strict", max_age=ttl,
        path="/api", secure=request.url.scheme == "https",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"token": token, "user": {"username": row["username"]}}
