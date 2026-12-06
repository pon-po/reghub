# language: Python, file: tests/test_auth.py
"""Owner auth: login contract, session revocation and the guarded API."""


def test_login_returns_a_token_for_the_configured_owner(api_client):
    response = api_client.post("/api/auth/login", json={
        "username": "tester", "password": "secret-pass"})
    assert response.status_code == 200
    body = response.json()
    assert body["user"] == {"username": "tester"}
    assert body["token"]


def test_wrong_password_and_unknown_user_are_the_same_401(api_client):
    for payload in (
        {"username": "tester", "password": "nope"},
        {"username": "nobody", "password": "secret-pass"},
    ):
        response = api_client.post("/api/auth/login", json=payload)
        assert response.status_code == 401
        assert "detail" not in response.text or "nobody" not in response.text


def test_me_reads_the_bearer_token(api_client):
    assert api_client.get("/api/auth/me").json() == {"username": "tester"}


def test_guarded_routes_reject_a_missing_token(api_client):
    headers = dict(api_client.headers)
    api_client.headers.pop("Authorization", None)
    # EventSource and download links fall back to the cookie; drop both.
    api_client.cookies.clear()
    try:
        for path in ("/api/tasks", "/api/settings", "/api/accounts"):
            assert api_client.get(path).status_code == 401
    finally:
        api_client.headers.update(headers)
    assert api_client.get("/api/health").status_code == 200


def test_logout_revokes_the_session(api_client):
    response = api_client.post("/api/auth/logout")
    assert response.status_code == 200
    assert api_client.get("/api/auth/me").status_code == 401
    # The old bearer string cannot be replayed either.
    assert api_client.get("/api/tasks").status_code == 401


def test_sql_injection_in_the_username_is_just_a_string(api_client):
    response = api_client.post("/api/auth/login", json={
        "username": "' OR 1=1 --", "password": "anything"})
    assert response.status_code == 401


def test_saving_settings_keeps_the_owner_block(api_client, local_config):
    config = api_client.get("/api/settings").json()["config"]
    assert api_client.put("/api/settings", json={"config": config}).status_code == 200
    text = local_config.read_text(encoding="utf-8")
    assert text.count("[auth]") == 1
    # The password still works after the round-trip.
    assert api_client.post("/api/auth/login", json={
        "username": "tester", "password": "secret-pass"}).status_code == 200


def test_reset_keeps_the_owner_block(api_client, local_config):
    assert api_client.post("/api/settings/reset").status_code == 200
    text = local_config.read_text(encoding="utf-8")
    assert text.count("[auth]") == 1
    assert "secret-pass" in text
    assert api_client.post("/api/auth/login", json={
        "username": "tester", "password": "secret-pass"}).status_code == 200
    # A save after the reset must not append a second copy.
    config = api_client.get("/api/settings").json()["config"]
    assert api_client.put("/api/settings", json={"config": config}).status_code == 200
    assert local_config.read_text(encoding="utf-8").count("[auth]") == 1


def test_repeated_failures_are_throttled(api_client):
    from backend.app.api import auth

    try:
        codes = [api_client.post("/api/auth/login", json={
            "username": "guess-only", "password": "x"}).status_code
                 for _ in range(auth.MAX_FAILURES + 1)]
    finally:
        auth._ATTEMPTS.clear()
    assert codes[:auth.MAX_FAILURES] == [401] * auth.MAX_FAILURES
    assert codes[-1] == 429


def test_download_link_works_with_the_cookie_only(api_client, store_paths):
    from reghub import store

    store.append_output("1|thk_cookie")
    headers = dict(api_client.headers)
    api_client.headers.pop("Authorization", None)
    try:
        # The browser's `<a download>` cannot set a header; EventSource is the
        # same shape, so the cookie carries these two GETs.
        assert api_client.get("/api/accounts/export.csv").status_code == 200
    finally:
        api_client.headers.update(headers)


def _auth_env(monkeypatch, secret="", username="", password=""):
    from pydantic import SecretStr

    from backend.app.api import auth

    monkeypatch.setattr(auth, "AuthEnv", lambda: type("Env", (), {
        "jwt_secret": SecretStr(secret),
        "username": username,
        "password": SecretStr(password),
    })())


def test_generated_signing_key_is_written_once_and_survives_a_restart(
        tmp_path, monkeypatch):
    from backend.app.core import config as cfg_mod
    from backend.app.core import db
    from backend.app.api import auth

    local = tmp_path / "config.local.toml"
    monkeypatch.setattr(cfg_mod, "CONFIG_LOCAL", local)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "tasks.db")
    _auth_env(monkeypatch)
    db.init_db()

    first = auth.initialize()
    second = auth.initialize()
    assert first == second and len(first) >= 32
    text = local.read_text(encoding="utf-8")
    assert text.count("[auth]") == 1
    assert first in text


def test_short_signing_key_is_rejected(tmp_path, monkeypatch):
    import pytest

    from backend.app.core import config as cfg_mod
    from backend.app.core import db
    from backend.app.api import auth

    local = tmp_path / "config.local.toml"
    local.write_text('[auth]\njwt_secret = "too-short"\n', encoding="utf-8")
    monkeypatch.setattr(cfg_mod, "CONFIG_LOCAL", local)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "tasks.db")
    _auth_env(monkeypatch)
    db.init_db()
    with pytest.raises(ValueError):
        auth.initialize()


def test_bootstrap_password_beyond_bcrypt_limit_is_rejected(tmp_path, monkeypatch):
    import pytest

    from backend.app.core import config as cfg_mod
    from backend.app.core import db
    from backend.app.api import auth

    local = tmp_path / "config.local.toml"
    monkeypatch.setattr(cfg_mod, "CONFIG_LOCAL", local)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "tasks.db")
    _auth_env(monkeypatch, username="owner", password="x" * 73)
    db.init_db()
    with pytest.raises(ValueError):
        auth.initialize()


def test_openapi_and_docs_are_closed_by_default(monkeypatch):
    """The schema lists every route; it must not be public unless opted in."""
    from fastapi.testclient import TestClient

    from backend.app import main as main_mod
    from backend.app.core import config as cfg_mod

    cfg = cfg_mod.load_config()
    cfg.security.expose_docs = False
    monkeypatch.setattr(main_mod, "load_config", lambda: cfg)

    # No context manager: this test only needs route registration, not the
    # lifespan (which would touch the operator's database).
    client = TestClient(main_mod.create_app())
    assert client.get("/openapi.json").status_code == 404
    assert client.get("/docs").status_code == 404


def test_session_ttl_is_configurable(tmp_path, monkeypatch):
    from backend.app.api import auth
    from backend.app.core import config as cfg_mod

    local = tmp_path / "config.local.toml"
    local.write_text("[auth]" + chr(10) + "ttl_hours = 5" + chr(10),
                     encoding="utf-8")
    monkeypatch.setattr(cfg_mod, "CONFIG_LOCAL", local)

    monkeypatch.setattr(auth, "AuthEnv", lambda: type(
        "E", (), {"ttl_hours": 2})())
    assert auth._ttl_seconds() == 2 * 3600  # env wins

    monkeypatch.setattr(auth, "AuthEnv", lambda: type(
        "E", (), {"ttl_hours": 0})())
    assert auth._ttl_seconds() == 5 * 3600  # then [auth].ttl_hours

    local.write_text("[auth]" + chr(10), encoding="utf-8")
    assert auth._ttl_seconds() == auth.DEFAULT_TTL_HOURS * 3600
