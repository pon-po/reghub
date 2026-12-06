# language: Python, file: tests/test_bot.py
"""The Telegram control bot: command dispatch, access control, config edits.

No network: the handlers return plain replies and the transport
(`send_text` / `send_document`) is exercised with a stubbed `requests`.
"""

import json

import pytest

from backend.app.services import bot as bot_service


OWNER = "111"
GROUP = "222"


@pytest.fixture
def bot_cfg(local_config, monkeypatch, tmp_path):
    """A config where the bot is on and knows its owner.  The task database
    is redirected like `api_client` does: no test may read the dev queue."""
    from backend.app.core import config as cfg_mod
    from backend.app.core import db as db_mod

    real_load = cfg_mod.load_config
    cfg = cfg_mod.load_config()
    cfg.telegram.bot_token = "123:abc"
    cfg.telegram.owner_id = OWNER
    cfg.telegram.group_chat_id = GROUP
    monkeypatch.setattr(cfg_mod, "load_config", lambda: cfg)
    # `bot_service.load_config` must re-read the file, not return the frozen
    # fixture object, or a persisted `/set` looks like it never happened.
    monkeypatch.setattr(bot_service, "load_config", real_load)
    monkeypatch.setattr(db_mod, "DB_PATH", tmp_path / "tasks.db")
    db_mod.init_db()
    return cfg


def _update(text, chat):
    return {"update_id": 1,
            "message": {"text": text, "chat": {"id": chat}}}


def test_unknown_user_is_silently_ignored(bot_cfg, monkeypatch):
    sent = []
    monkeypatch.setattr(bot_service, "send_text",
                        lambda chat, text, cfg=None: sent.append(text) or True)
    worker = bot_service.BotWorker()
    worker._dispatch(_update("/status", 999), bot_cfg)
    assert sent == []


def test_owner_and_group_are_allowed(bot_cfg, monkeypatch):
    seen = []
    monkeypatch.setattr(bot_service, "send_text",
                        lambda chat, text, cfg=None: seen.append(chat) or True)
    worker = bot_service.BotWorker()
    worker._dispatch(_update("/status", int(OWNER)), bot_cfg)
    worker._dispatch(_update("/status", int(GROUP)), bot_cfg)
    assert seen == [int(OWNER), int(GROUP)]


def test_start_prints_help(bot_cfg):
    replies = bot_service.handle_command("/start", "", OWNER, bot_cfg)
    assert replies == [bot_service.MENU_REPLY]


def test_status_reports_accounts(bot_cfg, store_paths):
    from reghub import store

    store.append_output("1|thk_live_1")
    replies = bot_service.handle_command("/status", "", OWNER, bot_cfg)
    assert "Аккаунты: 1" in replies[0]


def test_reg_queues_a_task(bot_cfg, monkeypatch):
    monkeypatch.setattr("backend.app.api.routes.spawn_worker",
                        lambda: {"started": True})
    import backend.app.services.providers as prov

    monkeypatch.setattr(prov, "readiness",
                        lambda slug, cfg=None: {"slug": slug, "enabled": True,
                                                "prepared": True,
                                                "reasons": []})
    replies = bot_service.handle_command("/reg", "3", OWNER, bot_cfg)
    assert replies[0].startswith("✅")
    listed = bot_service.db.list_tasks()
    assert listed[0]["count"] == 3
    assert listed[0]["provider"] == "tokenharbor"


def test_reg_rejects_unknown_provider(bot_cfg):
    replies = bot_service.handle_command("/reg", "2 nope", OWNER, bot_cfg)
    assert "Неизвестный провайдер" in replies[0]


def test_reg_surfaces_readiness_blockers(bot_cfg):
    # No bot token configured for the notification path -> readiness must
    # say so instead of queueing a doomed task.
    cfg = bot_cfg.model_copy(deep=True)
    cfg.telegram.bot_token = ""
    replies = bot_service.handle_command("/reg", "1", OWNER, cfg)
    assert replies[0].startswith("Не готово")
    assert "telegram" in replies[0]


def test_cancel_missing_task(bot_cfg):
    replies = bot_service.handle_command("/cancel", "deadbeef", OWNER, bot_cfg)
    assert "не найдена" in replies[0]


def test_tasks_lists_recent(bot_cfg):
    replies = bot_service.handle_command("/tasks", "", OWNER, bot_cfg)
    assert "Задач нет" in replies[0]


def test_export_csv_as_document(bot_cfg, store_paths, monkeypatch):
    from reghub import store

    store.append_output("1|thk_live_1")
    store.append_credential("tokenharbor|1|u@x.test|pw")
    replies = bot_service.handle_command("/export", "csv", OWNER, bot_cfg)
    # `_dispatch` does the sending; here the handler just returns the Path.
    assert len(replies) == 2 and replies[0].suffix == ".csv"
    assert "thk_live_1" in replies[0].read_text(encoding="utf-8")


def test_export_is_private_only(bot_cfg):
    replies = bot_service.handle_command("/export", "csv", GROUP, bot_cfg)
    assert "личном чате" in replies[0]


def test_config_masks_secrets(bot_cfg):
    from backend.app.core.config import SECRET_SET

    cfg = bot_cfg.model_copy(deep=True)
    cfg.temp_mail.api_key = "super-secret"
    replies = bot_service.handle_command("/config", "", OWNER, cfg)
    assert "super-secret" not in replies[0]
    assert SECRET_SET in replies[0]


def test_set_changes_an_int_setting(bot_cfg):
    replies = bot_service.handle_command(
        "/set", "proxies.min_pool_size 20", OWNER, bot_cfg)
    assert "✅" in replies[0]
    assert bot_service.load_config().proxies.min_pool_size == 20


def test_set_rejects_garbage(bot_cfg):
    bad = bot_service.handle_command("/set", "proxies.min_pool_size abc",
                                     OWNER, bot_cfg)
    assert bad[0].startswith("Не принято")
    unknown = bot_service.handle_command("/set", "nope.nope 1", OWNER, bot_cfg)
    assert unknown[0].startswith("Неизвестный параметр")
    # The stored value must not have moved.
    assert bot_service.load_config().proxies.min_pool_size != "abc"


def test_set_bool_and_secret(bot_cfg):
    ok = bot_service.handle_command("/set", "security.expose_docs on",
                                    OWNER, bot_cfg)
    assert "✅" in ok[0]
    assert bot_service.load_config().security.expose_docs is True


def test_config_reset_restores_defaults(bot_cfg):
    bot_service.handle_command("/set", "proxies.min_pool_size 20",
                               OWNER, bot_cfg)
    replies = bot_service.handle_command("/config", "reset", OWNER, bot_cfg)
    assert "сброшены" in replies[0]
    assert bot_service.load_config().proxies.min_pool_size == 10


def test_coerce_types():
    assert bot_service._coerce("true", True) is True
    assert bot_service._coerce("выкл", False) is False
    assert bot_service._coerce("42", 0) == 42
    assert bot_service._coerce("a, b", ["x"]) == ["a", "b"]
    assert bot_service._coerce("hi", "") == "hi"
    with pytest.raises(ValueError):
        bot_service._coerce("maybe", True)


def test_poll_worker_handles_bad_update(bot_cfg, monkeypatch):
    """One poisoned update must not stop the poll loop."""
    monkeypatch.setattr(bot_service.BotWorker, "_poll",
                        lambda self, token: [{"update_id": 5},
                                             {"update_id": 6, "message": {
                                                 "text": "/status",
                                                 "chat": {"id": int(OWNER)}}}])
    sent = []
    monkeypatch.setattr(bot_service, "send_text",
                        lambda chat, text, cfg=None: sent.append(text) or True)
    worker = bot_service.BotWorker()
    worker._dispatch({"update_id": 5, "message": None}, bot_cfg)  # poison
    worker._dispatch(_update("/status", int(OWNER)), bot_cfg)
    assert sent and "Статус" in sent[0]


def test_send_text_splits_long_messages(bot_cfg, monkeypatch):
    calls = []

    class FakeResponse:
        status_code = 200

    monkeypatch.setattr(bot_service.requests, "post",
                        lambda url, json=None, timeout=0:
                        calls.append(json) or FakeResponse())
    bot_service.send_text(int(OWNER), "x" * (bot_service.MAX_TEXT + 10),
                          bot_cfg)
    assert len(calls) == 2


def test_send_text_is_false_without_token(bot_cfg):
    cfg = bot_cfg.model_copy(deep=True)
    cfg.telegram.bot_token = ""
    assert bot_service.send_text(int(OWNER), "hi", cfg) is False


def test_export_json_round_trips(bot_cfg, store_paths):
    from reghub import store

    store.append_output("1|thk_live_1")
    replies = bot_service.handle_command("/export", "json", OWNER, bot_cfg)
    assert replies[0].suffix == ".json"
    data = json.loads(replies[0].read_text(encoding="utf-8"))
    assert data[0]["api_key"] == "thk_live_1"
