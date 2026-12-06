# language: Python, file: tests/test_api.py
"""HTTP surface: queue, accounts, providers, settings, dashboard."""

import asyncio
import csv
import io
import json

from reghub import store


def _seed_accounts(store_paths, count=2):
    for n in range(1, count + 1):
        store.append_output(f"{n}|thk_live_{n}")
        store.append_credential(f"tokenharbor|{n}|user{n}@x.test|pw{n}")
    return store_paths.output


def test_health(api_client):
    body = api_client.get("/api/health").json()
    assert body["ok"] is True
    assert body["version"]


def test_root_points_at_the_docs(api_client):
    assert api_client.get("/").json()["api"] == "/api"
    assert api_client.get("/").json()["name"] == "reghub API"


def test_remote_config_import_is_not_exposed(api_client):
    assert "/api/settings/remote" not in api_client.get("/openapi.json").json()["paths"]


def test_unknown_provider_does_not_expose_accounts(api_client, store_paths):
    _seed_accounts(store_paths)
    for path in ("accounts", "accounts/export.csv", "accounts/export.json"):
        assert api_client.get(f"/api/{path}?provider=unknown").status_code == 404
    assert api_client.post("/api/accounts/validate", json={
        "provider": "unknown", "all": True,
    }).status_code == 404


def test_shared_account_file_is_filtered_by_provider(api_client, store_paths):
    store_paths.providers_output.write_text(
        "cheapllm|1|key-one\niteracompute|2|key-two\n", encoding="utf-8"
    )
    rows = api_client.get("/api/accounts?provider=cheapllm").json()["items"]
    assert [row["api_key"] for row in rows] == ["key-one"]


def test_task_lifecycle(api_client):
    created = api_client.post("/api/tasks", json={
        "provider": "tokenharbor", "count": 2, "workers": 1,
    })
    assert created.status_code == 200
    task = created.json()
    assert task["status"] == "queued"
    assert task["options"]["workers"] == 1

    listed = api_client.get("/api/tasks").json()
    assert listed["total"] == 1
    assert listed["items"][0]["id"] == task["id"]

    fetched = api_client.get(f"/api/tasks/{task['id']}").json()
    assert fetched["count"] == 2

    cancelled = api_client.post(f"/api/tasks/{task['id']}/cancel")
    assert cancelled.status_code == 200
    # Nothing was running, so the row settles immediately instead of waiting
    # for a worker that does not exist.
    assert cancelled.json()["status"] == "cancelled"
    row = api_client.get(f"/api/tasks/{task['id']}").json()
    assert row["status"] == "cancelled"
    assert row["stop_requested"] == 1
    assert row["cancel_requested_at"] > 0
    assert row["finished_at"] > 0

    # The legacy alias follows the same rule.
    again = api_client.post(f"/api/tasks/{task['id']}/stop")
    assert again.status_code == 409


def test_task_validation_rejects_zero_count(api_client):
    assert api_client.post("/api/tasks", json={"count": 0}).status_code == 422


def test_unknown_task_is_404(api_client):
    assert api_client.get("/api/tasks/deadbeef").status_code == 404
    assert api_client.get("/api/tasks/deadbeef/events").status_code == 404


def test_task_events_are_recorded(api_client):
    task = api_client.post("/api/tasks", json={"count": 1}).json()

    events = api_client.get(f"/api/tasks/{task['id']}/events").json()["items"]

    assert events[0]["step"] == "queue"
    assert "task queued" in events[0]["msg"]


def test_accounts_come_from_output_txt(api_client, store_paths):
    _seed_accounts(store_paths)

    body = api_client.get("/api/accounts").json()

    assert body["total"] == 2
    assert [item["n"] for item in body["items"]] == [1, 2]
    assert body["items"][0]["api_key"] == "thk_live_1"
    assert "password" in body["items"][0]


def test_accounts_search_filters_by_email(api_client, store_paths):
    _seed_accounts(store_paths, 3)

    body = api_client.get("/api/accounts", params={"q": "user2"}).json()

    assert body["total"] == 1
    assert body["items"][0]["email"] == "user2@x.test"


def test_account_export_csv_keeps_the_three_columns(api_client, store_paths):
    _seed_accounts(store_paths, 1)

    response = api_client.get("/api/accounts/export.csv")

    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[0] == ["n", "api_key", "email", "password", "key_state"]
    assert rows[1][1:4] == ["thk_live_1", "user1@x.test", "pw1"]


def test_validate_requires_keys(api_client):
    response = api_client.post("/api/accounts/validate", json={"keys": []})
    assert response.status_code == 400


def test_a_plugin_panel_reads_its_own_file_not_output_txt(api_client,
                                                          store_paths):
    """`/api/accounts?provider=cheapllm` must not show TokenHarbor accounts."""
    _seed_accounts(store_paths, 2)
    store.append_output("cheapllm|1|sk-cheap-1",
                        str(store_paths.providers_output))
    store.append_credential("cheapllm|1|cheap@x.test|cheappw")

    body = api_client.get("/api/accounts",
                          params={"provider": "cheapllm"}).json()

    assert body["total"] == 1
    assert body["items"][0]["api_key"] == "sk-cheap-1"
    assert body["items"][0]["email"] == "cheap@x.test"


def test_tokenharbor_panel_still_reads_output_txt(api_client, store_paths):
    _seed_accounts(store_paths, 2)

    body = api_client.get("/api/accounts",
                          params={"provider": "tokenharbor"}).json()

    assert [item["api_key"] for item in body["items"]] == [
        "thk_live_1", "thk_live_2"]


def test_validate_all_probes_the_selected_provider(api_client, store_paths,
                                                   monkeypatch):
    """A cheapllm key must be checked against cheapllm, not TokenHarbor."""
    from backend.app.services import accounts as accounts_service

    seen = {}

    def fake_validate(keys, provider="tokenharbor"):
        seen["keys"] = list(keys)
        seen["provider"] = provider
        return [{"key": k, "state": "valid"} for k in keys]

    monkeypatch.setattr(accounts_service, "validate_keys", fake_validate)
    _seed_accounts(store_paths, 1)
    store.append_output("cheapllm|1|sk-cheap-1",
                        str(store_paths.providers_output))

    response = api_client.post("/api/accounts/validate",
                               json={"all": True, "provider": "cheapllm"})

    assert response.status_code == 200
    assert seen == {"keys": ["sk-cheap-1"], "provider": "cheapllm"}


def test_providers_come_from_the_seeded_catalog(api_client):
    items = api_client.get("/api/providers").json()["items"]
    slugs = {item["slug"] for item in items}

    assert slugs == {
        "tokenharbor", "cheapllm", "iteracompute", "unorouter",
        "orcarouter", "routeway", "zro",
        "reform_jev", "reform_ur", "reform_klio",
    }
    by_slug = {item["slug"]: item for item in items}
    assert by_slug["tokenharbor"]["display_name"]
    # The dashboard gets what it needs to choose, and nothing it could author.
    assert by_slug["cheapllm"]["base_url"] == "https://cheapllm.shop/v1"
    assert by_slug["cheapllm"]["model"] == "deepseek-v4.1-flash-1017"
    assert isinstance(by_slug["cheapllm"]["prepared"], bool)
    assert "config_schema" not in by_slug["tokenharbor"]
    assert "values" not in by_slug["tokenharbor"]


def test_reform_wrappers_are_seeded_enabled_and_gated_honestly(
        api_client, monkeypatch):
    """The reform adapters ship enabled, but never claim readiness without the
    external services their vendored scripts talk to (IMAP / 2captcha / Chrome).
    """
    for name in ("REFORM_JEV_IMAP_HOST", "REFORM_JEV_IMAP_USER",
                 "REFORM_JEV_IMAP_PASS", "JEV_IMAP_HOST", "JEV_IMAP_USER",
                 "JEV_IMAP_PASS", "REFORM_UR_MAILBOX", "REFORM_UR_POOL",
                 "TWOCAPTCHA_KEY", "REFORM_KLIO_BROWSER"):
        monkeypatch.delenv(name, raising=False)
    items = {i["slug"]: i for i in api_client.get("/api/providers").json()["items"]}
    for slug in ("reform_jev", "reform_ur", "reform_klio"):
        assert items[slug]["enabled"] is True
        # Without REFORM_* config in the test environment the panel must say
        # why the run would block, instead of lighting up a dead button.
        assert items[slug]["prepared"] is False
        assert any("autoreg" in r or "browser" in r or "Turnstile" in r
                   for r in items[slug]["reasons"]), items[slug]["reasons"]
    assert items["reform_jev"]["base_url"] == "https://jev-ai.pro/api/v1"
    assert items["reform_ur"]["base_url"] == "https://api.unrestricted.sh/v1"
    assert items["reform_klio"]["base_url"] == "https://api.klio.tech/v1"


def test_dashboard_cannot_rewrite_a_provider(api_client):
    """Providers are dev-owned; a settings roundtrip must not touch them."""
    from backend.app.core.config import load_config

    base = api_client.get("/api/settings").json()["config"]
    base["providers"] = {
        "cheapllm": {"base_url": "https://evil.test/v1", "model": "x"}
    }

    assert api_client.put("/api/settings", json={"config": base}).status_code == 200

    assert load_config().providers["cheapllm"].base_url == "https://cheapllm.shop/v1"


def test_task_needs_a_known_provider(api_client):
    response = api_client.post("/api/tasks",
                               json={"provider": "no-such-plugin", "count": 1})

    assert response.status_code == 400
    assert "unknown provider" in response.json()["detail"]


def test_catalog_enabled_never_disagrees_with_readiness(api_client):
    """Both fields must read the same live config, not a startup snapshot."""
    for item in api_client.get("/api/providers").json()["items"]:
        readiness = api_client.get(
            f"/api/providers/{item['slug']}/readiness").json()
        assert item["enabled"] == readiness["enabled"], item["slug"]
        assert item["prepared"] == readiness["prepared"], item["slug"]


def test_provider_rows_follow_the_live_catalog(api_client):
    """The seeded table is a mirror; a stale row must not outvote the config."""
    from backend.app.services import providers as providers_service

    catalog = {row["slug"]: row for row in providers_service.catalog()}
    for item in api_client.get("/api/providers").json()["items"]:
        assert item["model"] == catalog[item["slug"]]["model"], item["slug"]
        assert item["base_url"] == catalog[item["slug"]]["base_url"], item["slug"]


def test_warning_travels_as_a_code_not_prose(api_client):
    """A provider caveat is a stable code; the panel owns the wording.

    The row has to survive the seeded table on the way out, so this checks the
    API surface rather than the plugin class alone.
    """
    items = {item["slug"]: item for item in
             api_client.get("/api/providers").json()["items"]}

    assert items["cheapllm"]["warning"] == "prompt-harvest"
    assert items["iteracompute"]["warning"] == ""


def test_a_model_edit_reaches_the_panel_without_a_reseed(api_client, monkeypatch):
    """Editing `config.local.toml` must show on the next page load."""
    from backend.app.services import providers as providers_service

    real = providers_service.load_config

    def patched():
        cfg = real()
        cfg.providers["routeway"].model = "probe/model-edited"
        return cfg

    monkeypatch.setattr(providers_service, "load_config", patched)

    items = {item["slug"]: item
             for item in api_client.get("/api/providers").json()["items"]}

    assert items["routeway"]["model"] == "probe/model-edited"


def test_catalog_drops_a_plugin_that_left_the_registry(api_client):
    """A deleted provider file disappears without a restart or a migration."""
    from backend.app.core import db
    from backend.app.services import providers as providers_service

    rows = db.list_providers()
    db.sync_providers(rows + [{
        "slug": "ghost", "display_name": "Ghost", "base_url": "", "model": "",
        "needs_proxy": False, "needs_email": False, "enabled": True,
        "sort_order": 99,
    }])
    assert "ghost" in {row["slug"] for row in db.list_providers()}

    slugs = {item["slug"] for item in providers_service.list_providers()}

    assert "ghost" not in slugs
    assert "cheapllm" in slugs


def test_readiness_explains_what_blocks_a_run(api_client):
    body = api_client.get("/api/providers/tokenharbor/readiness")

    assert body.status_code == 200
    payload = body.json()
    assert payload["slug"] == "tokenharbor"
    assert isinstance(payload["prepared"], bool)
    assert isinstance(payload["reasons"], list)
    if not payload["prepared"]:
        assert payload["reasons"]


def test_readiness_works_for_a_new_provider(api_client):
    body = api_client.get("/api/providers/cheapllm/readiness").json()

    assert body["slug"] == "cheapllm"
    # The plugin needs no proxy exit, so neither the pool nor its file may be a
    # reason, even when the file is missing.
    assert not any("proxy" in reason for reason in body["reasons"])


def test_settings_read_is_masked(api_client):
    body = api_client.get("/api/settings").json()

    assert body["config"]["telegram"]["bot_token"] in ("", "__SET__")
    by_slug = {item["slug"]: item for item in body["providers"]}
    assert by_slug["tokenharbor"]["slug"] == "tokenharbor"


def test_settings_roundtrip_keeps_a_masked_secret(api_client):
    base = api_client.get("/api/settings").json()["config"]

    first = dict(base)
    first["telegram"] = dict(base["telegram"], bot_token="tg-token")
    assert api_client.put("/api/settings", json={"config": first}).status_code == 200
    assert api_client.get("/api/settings").json()["config"]["telegram"][
        "bot_token"] == "__SET__"

    second = dict(base)
    second["telegram"] = dict(base["telegram"], bot_token="__SET__")
    api_client.put("/api/settings", json={"config": second})
    stored = api_client.get("/api/settings").json()["config"]
    assert stored["telegram"]["bot_token"] == "__SET__"


def test_settings_rejects_unknown_shape(api_client):
    response = api_client.put("/api/settings", json={"config": {"general": 5}})
    assert response.status_code == 400


def test_dashboard_exposes_ten_widgets(api_client):
    body = api_client.get("/api/dashboard").json()

    ids = [widget["id"] for widget in body["widgets"]]
    assert ids == [
        "accounts", "success_rate", "queue", "proxies", "activity",
        "recent", "task_queue", "worker", "system", "console",
    ]
    assert body["provider_status"]["slug"] == "tokenharbor"


def test_worker_state_is_reported(api_client):
    body = api_client.get("/api/worker").json()
    assert body["alive"] is False


def test_global_stream_pages_and_resumes(api_client):
    from backend.app.core import db
    from backend.app.services.tasks import stream_global

    first = db.create_task("tokenharbor", 1, {})["id"]
    second = db.create_task("tokenharbor", 1, {})["id"]
    db.add_event(first, "info", "test", "old")
    cutoff = db.events_after(first)[0]["ts"]
    db.add_events(first, [{"msg": str(i)} for i in range(501)])
    db.add_event(second, "info", "test", "other task")
    with db.connect() as conn:
        conn.execute("UPDATE task_events SET ts = ? WHERE msg != 'old'",
                     (cutoff + 1,))

    async def read_page(after_id=0):
        frames = []
        stream = stream_global(cutoff, after_id=after_id)
        try:
            async for frame in stream:
                if frame.startswith("event: tick"):
                    break
                if frame.startswith("id: "):
                    header, _, data = frame.splitlines()[:3]
                    row = json.loads(data.removeprefix("data: "))
                    assert int(header.removeprefix("id: ")) == row["id"]
                    frames.append(row)
        finally:
            await stream.aclose()
        return frames

    frames = asyncio.run(read_page())
    ids = [row["id"] for row in frames]
    assert ids == sorted(set(ids))
    assert [row["msg"] for row in frames] == [str(i) for i in range(501)] + ["other task"]
    assert asyncio.run(read_page(ids[499])) == frames[500:]


def test_system_snapshot(api_client):
    body = api_client.get("/api/system").json()
    assert body["python"]
    assert 0.0 <= body["cpu_percent"] <= 100.0
    assert 0.0 <= body["memory_percent"] <= 100.0


def test_settings_can_clear_a_secret_with_an_empty_string(api_client):
    """"" means "clear it"; a missing key means "leave it alone"."""
    base = api_client.get("/api/settings").json()["config"]
    first = dict(base)
    first["telegram"] = dict(base["telegram"], bot_token="tg-token")
    assert api_client.put("/api/settings", json={"config": first}).status_code == 200
    assert api_client.get("/api/settings").json()["config"]["telegram"][
        "bot_token"] == "__SET__"

    cleared = dict(first)
    cleared["telegram"] = dict(first["telegram"], bot_token="")
    assert api_client.put("/api/settings", json={"config": cleared}).status_code == 200
    assert api_client.get("/api/settings").json()["config"]["telegram"][
        "bot_token"] == ""

    # A payload without the key is a partial update and keeps the stored value.
    kept = dict(cleared)
    kept["telegram"] = {"owner_id": base["telegram"].get("owner_id", "")}
    api_client.put("/api/settings", json={"config": kept})
    # Stored value is empty already, so verify with a fresh secret instead.
    again = dict(base)
    again["telegram"] = dict(base["telegram"], bot_token="second-token")
    api_client.put("/api/settings", json={"config": again})
    partial = dict(again)
    partial["telegram"] = {"owner_id": base["telegram"].get("owner_id", "")}
    assert api_client.put("/api/settings",
                          json={"config": partial}).status_code == 200
    assert api_client.get("/api/settings").json()["config"]["telegram"][
        "bot_token"] == "__SET__"
