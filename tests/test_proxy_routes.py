# language: Python, file: tests/test_proxy_routes.py
"""Route-level smoke tests for the v2 proxy surface.

These exercise the HTTP contract the dashboard depends on: add -> list ->
stats -> sources -> validate/delete.  No socket is opened here; scraping and
probing are covered by tests/test_proxy_budget.py.
"""

from __future__ import annotations


def test_add_list_stats_delete(api_client):
    add = api_client.post("/api/proxies/add", json={
        "lines": "socks5://127.0.0.1:1080\nsocks5://127.0.0.2:1080"})
    assert add.status_code == 200, add.text
    assert add.json()["added"] == 2

    listed = api_client.get("/api/proxies")
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert body["total"] == 2
    assert {row["host_port"] for row in body["items"]} == {
        "127.0.0.1:1080", "127.0.0.2:1080"}
    assert all(row["status"] == "unknown" for row in body["items"])
    assert all(isinstance(row["id"], int) for row in body["items"])

    stats = api_client.get("/api/proxies/stats?days=7")
    assert stats.status_code == 200, stats.text
    stat = stats.json()
    assert stat["total"] == 2
    assert stat["unknown"] == 2
    assert stat["by_source"]
    assert isinstance(stat["series"], list)

    ids = [row["id"] for row in body["items"]]
    deleted = api_client.delete("/api/proxies", params={"ids": ids})
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["removed"] == 2
    assert api_client.get("/api/proxies").json()["total"] == 0


def test_status_filter_and_delete_dead(api_client):
    api_client.post("/api/proxies/add", json={
        "lines": "socks5://127.0.0.1:1080\nsocks5://127.0.0.2:1080"})
    from backend.app.services.proxy_pool import store

    row = api_client.get("/api/proxies").json()["items"][0]
    store.set_status(row["id"], "dead")

    dead = api_client.get("/api/proxies?status=dead")
    assert dead.status_code == 200
    # `total` is always the pool summary; the filter only narrows `items`.
    assert len(dead.json()["items"]) == 1
    assert dead.json()["items"][0]["status"] == "dead"

    removed = api_client.delete("/api/proxies", params={"status": "dead"})
    assert removed.status_code == 200, removed.text
    assert removed.json()["removed"] >= 1


def test_sources_endpoint_lists_registry(api_client):
    result = api_client.get("/api/proxies/sources")
    assert result.status_code == 200, result.text
    names = {row["name"] for row in result.json()}
    assert "static" in names
    for row in result.json():
        assert {"name", "enabled", "kind", "description", "available"} <= set(row)
