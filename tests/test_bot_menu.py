# language: Python, file: backend/tests/test_bot_menu.py
"""The inline menu: keyboard shape, callback dispatch and the /providers view.

All Telegram I/O is stubbed at the `_send` boundary, so the suite stays
offline and only asserts on the payloads the bot would post.
"""

from unittest.mock import patch

from backend.app.services import bot


def _cfg():
    return bot.load_config()


def test_menu_keyboard_is_two_per_row_and_webapp_last():
    kb = bot.menu_keyboard("")
    flat = [b for row in kb for b in row]
    assert len(flat) == len(bot.MENU)
    assert all("callback_data" in b for b in flat)
    assert all(len(b["callback_data"]) <= 64 for b in flat)
    # No webapp URL configured: no extra row.
    assert not any("web_app" in b for b in flat)
    kb2 = bot.menu_keyboard("https://example.com/miniapp")
    last = kb2[-1]
    assert last[0]["web_app"]["url"] == "https://example.com/miniapp"


def test_answer_keyboard_has_the_back_button():
    kb = bot.answer_keyboard()
    assert kb == [[{"text": "⬅️ Назад", "callback_data": "cb:back"}]]


def test_start_returns_menu_reply():
    replies = bot.handle_command("/start", "", "123", _cfg())
    assert replies == [bot.MENU_REPLY]


def test_help_returns_menu_reply():
    replies = bot.handle_command("/help", "", "123", _cfg())
    assert replies == [bot.MENU_REPLY]


def test_unknown_command_lists_help():
    replies = bot.handle_command("/nope", "", "123", _cfg())
    assert len(replies) == 1 and "Неизвестная команда" in replies[0]


def test_owner_command_reports_missing():
    cfg = _cfg()
    replies = bot.handle_command("/owner", "", "123", cfg)
    text = replies[0]
    if cfg.telegram.owner_id:
        assert "не задан" not in text
    else:
        assert "не задан" in text


def test_providers_lists_every_registered_provider():
    text = bot.handle_command("/providers", "", "123", _cfg())[0]
    assert "Провайдеры:" in text


def test_callback_edits_the_menu_message_in_place():
    """A button press rewrites the menu bubble instead of posting a new one."""
    worker = bot.BotWorker()
    query = {"id": "Q1", "data": "cb:status",
             "message": {"chat": {"id": 555}, "message_id": 42}}
    cfg = _cfg()
    cfg.telegram.owner_id = "555"
    with (patch.object(bot, "_send", return_value=True) as send,
          patch.object(bot, "load_config", return_value=cfg)):
        worker._handle_callback({"callback_query": query}, "555",
                                "cb:status", cfg)
    methods = [(call.args[1] if len(call.args) > 1 else call.kwargs.get("method"))
               for call in send.call_args_list]
    assert "editMessageText" in methods
    assert "sendMessage" not in methods
    assert "answerCallbackQuery" in methods


def test_edited_answer_keeps_the_back_button():
    worker = bot.BotWorker()
    query = {"id": "Q2", "data": "cb:status",
             "message": {"chat": {"id": 555}, "message_id": 42}}
    cfg = _cfg()
    cfg.telegram.owner_id = "555"
    with (patch.object(bot, "_send", return_value=True) as send,
          patch.object(bot, "load_config", return_value=cfg)):
        worker._handle_callback({"callback_query": query}, "555",
                                "cb:status", cfg)
    edits = [call.kwargs for call in send.call_args_list
             if len(call.args) > 1 and call.args[1] == "editMessageText"]
    assert edits and "Статус" in edits[0]["text"]
    assert edits[0]["reply_markup"]["inline_keyboard"] == bot.answer_keyboard()


def test_back_button_re_renders_the_menu_in_place():
    worker = bot.BotWorker()
    query = {"id": "Q3", "data": "cb:back",
             "message": {"chat": {"id": 555}, "message_id": 42}}
    cfg = _cfg()
    cfg.telegram.owner_id = "555"
    with (patch.object(bot, "_send", return_value=True) as send,
          patch.object(bot, "load_config", return_value=cfg)):
        worker._handle_callback({"callback_query": query}, "555",
                                "cb:back", cfg)
    edits = [call.kwargs for call in send.call_args_list
             if len(call.args) > 1 and call.args[1] == "editMessageText"]
    assert len(edits) == 1
    assert bot.MENU_HEADER in edits[0]["text"]
    # The menu keyboard comes back, including no stray back row.
    flat = [b for row in edits[0]["reply_markup"]["inline_keyboard"]
            for b in row]
    assert not any(b.get("callback_data") == "cb:back" for b in flat)


def test_document_reply_notes_the_file_and_keeps_the_menu_editable():
    """Export can't edit a file into a bubble; the menu shows a note instead."""
    from pathlib import Path as PathLib

    worker = bot.BotWorker()
    query = {"id": "Q4", "data": "cb:export_csv",
             "message": {"chat": {"id": 555}, "message_id": 42}}
    cfg = _cfg()
    cfg.telegram.owner_id = "555"
    fake_file = PathLib("stub.csv")
    with (patch.object(bot, "_send", return_value=True) as send,
          patch.object(bot, "load_config", return_value=cfg),
          patch.object(bot, "send_document", return_value=True) as doc,
          patch.object(bot.accounts_service, "export_csv",
                       return_value="n,key\n1,thk_x")):
        worker._emit(555, fake_file, cfg, message_id=42)
    note_edits = [call.kwargs for call in send.call_args_list
                  if len(call.args) > 1 and call.args[1] == "editMessageText"]
    assert note_edits and "отдельным сообщением" in note_edits[0]["text"]
    assert doc.called


def test_update_kind_separates_message_and_callback():
    message_update = {"message": {"text": "/status",
                                  "chat": {"id": 1}}}
    callback_update = {"callback_query": {"data": "cb:status",
                                          "message": {"chat": {"id": 1}}}}
    assert bot.BotWorker._update_kind(message_update) == (1, "/status", False)
    assert bot.BotWorker._update_kind(callback_update) == (1, "cb:status", True)
    assert bot.BotWorker._update_kind({"message": {}}) == (None, None, False)
