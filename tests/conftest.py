# language: Python, file: tests/conftest.py
"""Shared fixtures.

Every test redirects the store paths into `tmp_path`.  `output.txt` is the
production record and its numbering contract is append-only, so a test that
wrote to it would corrupt real account numbers.  The backend config and the
task database are redirected the same way.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(autouse=True)
def store_paths(tmp_path, monkeypatch):
    """Point every file the registrar writes at a throwaway directory."""
    from reghub import config

    paths = SimpleNamespace(
        output=tmp_path / "output.txt",
        counter=tmp_path / "output_counter.txt",
        credentials=tmp_path / "credentials.txt",
        providers_output=tmp_path / "output_providers.txt",
        providers_counter=tmp_path / "output_providers.counter",
        pending=tmp_path / "pending.txt",
        used=tmp_path / "used_proxies.txt",
    )
    monkeypatch.setattr(config, "OUTPUT_FILE", str(paths.output))
    monkeypatch.setattr(config, "OUTPUT_COUNTER_FILE", str(paths.counter))
    monkeypatch.setattr(config, "CREDENTIALS_FILE", str(paths.credentials))
    monkeypatch.setattr(config, "PROVIDERS_OUTPUT_FILE",
                        str(paths.providers_output))
    monkeypatch.setattr(config, "PROVIDERS_COUNTER_FILE",
                        str(paths.providers_counter))
    monkeypatch.setattr(config, "PENDING_FILE", str(paths.pending))
    monkeypatch.setattr(config, "USED_PROXY_FILE", str(paths.used))
    return paths


@pytest.fixture
def empty_env(monkeypatch):
    """Tests must not depend on the operator's real `.env`."""
    from backend.app.core import config as cfg_mod

    def _stub():
        return SimpleNamespace(
            tg_bot_token="", tg_owner_id="", tg_group_chat_id="",
            tg_webapp_url="",
            temp_mail_api_key="", dropmail_token="", tokenharbor_password="",
        )

    monkeypatch.setattr(cfg_mod, "EnvSecrets", _stub)
    return _stub


@pytest.fixture
def local_config(tmp_path, monkeypatch, empty_env):
    """`config.local.toml` is the Settings UI's write target."""
    from backend.app.core import config as cfg_mod

    local = tmp_path / "config.local.toml"
    monkeypatch.setattr(cfg_mod, "CONFIG_LOCAL", local)
    return local


@pytest.fixture(autouse=True)
def no_network_telegram(monkeypatch):
    """No test may open a socket to Telegram.

    The run summary is a real upload with retries; in a test it must be a
    recorded no-op, not a thread that outlives the assertion.
    """
    import reghub.engine as engine
    import reghub.telegram as telegram

    monkeypatch.setattr(engine, "notify_summary_async", lambda *a, **k: None)
    monkeypatch.setattr(telegram, "tg_send", lambda *a, **k: True)
    monkeypatch.setattr(telegram, "tg_send_document", lambda *a, **k: True)


@pytest.fixture
def api_client(tmp_path, monkeypatch, store_paths, local_config):
    """A live FastAPI app on a private DB, private config, private output.txt."""
    from backend.app.core import db
    from backend.app.api import auth, routes
    from backend.app.services import accounts as accounts_service

    monkeypatch.setattr(routes, "spawn_worker", lambda: {"started": True})
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "tasks.db")
    # Tests hash twice per fixture; keep the cost out of the runtime.
    monkeypatch.setattr(auth, "BCRYPT_ROUNDS", 4)
    # The operator's real REGHUB_AUTH_* must not leak into the fixture.
    monkeypatch.setattr(auth, "AuthEnv", lambda: SimpleNamespace(
        username="", password=SimpleNamespace(get_secret_value=lambda: ""),
        jwt_secret=SimpleNamespace(get_secret_value=lambda: "")))
    monkeypatch.setattr(accounts_service, "_CACHE_PATH",
                        tmp_path / "account_state.json")
    # Most API tests predate auth: give the throwaway app an owner and log in.
    local_config.parent.mkdir(parents=True, exist_ok=True)
    local_config.write_text(
        '[auth]\nusername = "tester"\npassword = "secret-pass"\n',
        encoding="utf-8")

    from fastapi.testclient import TestClient

    from backend.app.core import config as cfg_mod
    from backend.app import main as main_mod

    # The schema itself is tested here; in production it is off by default
    # (`security.expose_docs`).  See test_auth for the closed-by-default check.
    cfg = cfg_mod.load_config()
    cfg.security.expose_docs = True
    monkeypatch.setattr(main_mod, "load_config", lambda: cfg)

    # The background proxy scheduler must not open a socket inside a test.
    async def _no_scheduler(app):
        return None

    monkeypatch.setattr(main_mod, "start_proxy_scheduler", _no_scheduler)
    # The Telegram bot polls api.telegram.org; a test must never touch it.
    monkeypatch.setattr(main_mod.bot_service, "start_bot", lambda: None)

    from backend.app.main import create_app

    with TestClient(create_app()) as client:
        login = client.post("/api/auth/login", json={
            "username": "tester", "password": "secret-pass"})
        assert login.status_code == 200, login.text
        client.headers["Authorization"] = f"Bearer {login.json()['token']}"
        yield client
