# language: Python, file: backend/app/api/deps.py
"""Request dependencies shared by every router.

`get_current_user` lives here so routers import it without importing the
login router (which would create a cycle: auth.py needs the dependency too).
"""

import time

import jwt
from fastapi import HTTPException, Request

from ..core import db

COOKIE = "reghub_session"


def unauthorized() -> HTTPException:
    return HTTPException(401, "Unauthorized",
                         headers={"WWW-Authenticate": "Bearer"})


def get_current_user(request: Request) -> tuple[str, str]:
    """Resolve the caller from the header, or the cookie on a GET."""
    header = request.headers.get("authorization", "")
    token = header[7:] if header.lower().startswith("bearer ") else ""
    if not header and request.method == "GET":
        token = request.cookies.get(COOKIE, "")
    try:
        claims = jwt.decode(
            token, request.app.state.signing_key, algorithms=["HS256"],
            options={"require": ["exp", "sub", "jti"]},
        )
    except jwt.InvalidTokenError:
        raise unauthorized() from None

    with db.connect() as conn:
        row = conn.execute(
            "SELECT u.username FROM users u "
            "JOIN auth_sessions s ON s.user_id = u.id "
            "WHERE u.id = ? AND s.jti = ? AND s.expires > ?",
            (claims["sub"], claims["jti"], time.time()),
        ).fetchone()
    if not row:
        raise unauthorized()
    return row["username"], claims["jti"]
