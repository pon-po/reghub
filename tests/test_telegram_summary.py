# language: Python, file: tests/test_telegram_summary.py
"""One message per run: provider and base URL first, models named, file attached."""

import reghub.telegram as telegram
from reghub.providers.cheapllm import CheapLLMProvider


def test_caption_names_the_provider_and_the_base_url_first():
    text = telegram.summary_text(
        "cheapllm.shop", "https://cheapllm.shop/v1",
        ["deepseek-v4.1-flash-1017"], saved=1, target=1, written=1)

    lines = text.splitlines()
    assert lines[0].startswith("✅")
    assert lines[1] == "Provider: cheapllm.shop"
    assert lines[2] == "Base URL: https://cheapllm.shop/v1"
    assert "deepseek-v4.1-flash-1017" in lines[3]


def test_caption_says_so_when_the_catalog_is_unreachable():
    text = telegram.summary_text("cheapllm.shop", "https://x/v1", [], 0, 1, 0)

    assert "Models: not published" in text
    assert "Accounts: 0 of 1" in text


def test_caption_is_marked_when_the_run_was_stopped():
    assert telegram.summary_text("x", "u", [], 0, 1, 0,
                                 cancelled=True).startswith("⏹")


def test_caption_stays_under_the_telegram_limit():
    text = telegram.summary_text("p", "u", ["m"] * 400, 1, 1, 1)

    assert len(telegram._caption(text)) <= telegram.CAPTION_LIMIT


def test_a_run_without_rows_sends_text_not_an_empty_document(
        monkeypatch, store_paths):
    sent = {"documents": 0, "messages": 0}
    monkeypatch.setattr(telegram, "tg_send_document",
                        lambda *a, **k: sent.__setitem__("documents", 1) or True)
    monkeypatch.setattr(telegram, "tg_send",
                        lambda *a, **k: sent.__setitem__("messages", 1) or True)

    telegram.notify_summary(CheapLLMProvider, str(store_paths.output),
                            saved=0, target=1, written=0)

    assert sent == {"documents": 0, "messages": 1}


def test_a_run_with_rows_uploads_the_rows_file(monkeypatch, store_paths):
    store_paths.output.write_text("1|sk-cheap-1\n", encoding="utf-8")
    uploaded = []
    monkeypatch.setattr(telegram, "tg_send_document",
                        lambda chat, path, cap: uploaded.append((chat, path, cap)) or True)
    monkeypatch.setattr(CheapLLMProvider, "list_models",
                        lambda self, key, proxy=None: ["deepseek-v4.1-flash-1017"])

    telegram.notify_summary(CheapLLMProvider, str(store_paths.output),
                            saved=1, target=1, written=1)

    assert uploaded, "no document was uploaded"
    chat, path, caption = uploaded[0]
    assert path.endswith("output.txt")
    assert "Provider: cheapllm.shop" in caption
    assert "https://cheapllm.shop/v1" in caption
    assert "deepseek-v4.1-flash-1017" in caption


def test_summary_thread_is_returned_so_the_run_can_wait_for_it():
    thread = telegram.notify_summary_async(
        telegram_less_provider(), "nope.txt", saved=0, target=0, written=0)

    assert thread is not None
    thread.join(timeout=5)
    assert not thread.is_alive()


def telegram_less_provider():
    """A provider stub whose summary goes nowhere: both chats are empty."""
    class _P:
        slug = "stub"
        display_name = "Stub"
        base_url = ""
        model = ""
    return _P


def test_first_key_reads_every_row_shape(store_paths):
    store_paths.providers_output.write_text(
        "cheapllm|2|sk-cheap-2\n", encoding="utf-8")
    store_paths.output.write_text("4|sk-th-4\n", encoding="utf-8")

    assert telegram._first_key(str(store_paths.providers_output)) == "sk-cheap-2"
    assert telegram._first_key(str(store_paths.output)) == "sk-th-4"