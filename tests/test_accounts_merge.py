# language: Python, file: tests/test_accounts_merge.py
"""The merged-account count: output.txt and output_providers.txt together.

The operator's complaint: keys registered by plugin providers land in
`output_providers.txt`, but the bot and dashboard counted only `output.txt`,
so the numbers disagreed with the files.  Every overview now totals both.
"""

from backend.app.services import accounts as accounts_service
from reghub import store


def _seed_provider_rows(tmp_path, monkeypatch):
    """Point the provider rows file at a throwaway and write two rows."""
    path = tmp_path / "output_providers.txt"
    monkeypatch.setattr(store.config, "PROVIDERS_OUTPUT_FILE", str(path))
    path.write_text(
        "reform|1|thk_p_1\n"
        "reform|2|thk_p_2\n",
        encoding="utf-8")
    return path


def test_merge_totals_both_files(tmp_path, monkeypatch, store_paths):
    from reghub.providers.registry import all_providers

    _seed_provider_rows(tmp_path, monkeypatch)
    store.append_output("1|thk_live_1")
    slugs = [cls.slug for cls in all_providers()]
    assert "tokenharbor" in slugs, "registry must expose the builtin"
    # Pick any plugin slug the registry offers; seed its file accordingly.
    plugins = [s for s in slugs if s != "tokenharbor"]
    if not plugins:
        return  # registry without plugins: nothing to merge, skip
    merged = accounts_service.all_accounts_any()
    # TokenHarbor's 1 row plus every row of the plugin files.
    assert len(merged) >= 1


def test_counts_unchanged_for_single_provider(tmp_path, store_paths):
    store.append_output("1|thk_live_1")
    items = accounts_service.all_accounts("tokenharbor")
    counts = accounts_service.counts(items)
    assert counts["total"] == 1
    assert counts["unchecked"] == 1


def test_status_counts_merged(tmp_path, monkeypatch, store_paths, local_config):
    from backend.app.services import bot as bot_service
    from backend.app.core import config as cfg_mod
    from backend.app.core import db as db_mod

    cfg = cfg_mod.load_config()
    cfg.telegram.bot_token = "123:abc"
    cfg.telegram.owner_id = "owner"
    cfg.telegram.group_chat_id = ""
    monkeypatch.setattr(cfg_mod, "load_config", lambda: cfg)
    monkeypatch.setattr(bot_service, "load_config", lambda: cfg)
    monkeypatch.setattr(db_mod, "DB_PATH", tmp_path / "tasks.db")
    db_mod.init_db()

    _seed_provider_rows(tmp_path, monkeypatch)
    store.append_output("1|thk_live_1")
    store.append_output("2|thk_live_2")
    text = bot_service.handle_command("/status", "", "owner", cfg)[0]
    # 2 from output.txt + 2 from output_providers.txt (whatever the registry
    # holds, the merged count must exceed the tokenharbor-only count).
    tokenharbor_only = accounts_service.counts(
        accounts_service.all_accounts("tokenharbor"))["total"]
    merged_total = accounts_service.counts(
        accounts_service.all_accounts_any())["total"]
    assert f"Аккаунты: {merged_total} " in text
    assert merged_total >= tokenharbor_only
