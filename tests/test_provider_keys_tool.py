# language: Python, file: tests/test_provider_keys_tool.py
"""`tools/provider_keys.py add` — verify first, write second, never guess."""

import importlib.util
import pathlib

from reghub import config, store


def _tool():
    root = pathlib.Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "provider_keys_tool", root / "tools" / "provider_keys.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _StubProvider:
    slug = "cheapllm"
    base_url = "https://cheapllm.shop"
    model = "deepseek-v4.1-flash-1017"

    def __init__(self, kind: str):
        self.kind = kind

    def smoke_test(self, key, proxy=None):
        ok = self.kind == "valid"
        return {"ok": ok, "status": 200 if ok else 401, "kind": self.kind,
                "detail": "stub", "body": None}

    def account_row(self, n, key):
        return f"{self.slug}|{n}|{key}"

    def credential_row(self, n, email, password):
        return f"{self.slug}|{n}|{email}|{password}"

    def output_paths(self):
        return (config.PROVIDERS_OUTPUT_FILE, config.PROVIDERS_COUNTER_FILE)


def test_add_writes_only_a_verified_key(monkeypatch, store_paths, capsys):
    tool = _tool()
    monkeypatch.setattr(tool, "_instance", lambda slug: _StubProvider("valid"))
    monkeypatch.setattr(tool.sys, "argv", [
        "provider_keys", "add", "--provider=cheapllm", "--key=sk-live-1",
        "--email=a@x.test", "--password=pw1",
    ])

    assert tool.main() == 0

    raw = store_paths.providers_output.read_text(encoding="utf-8")
    assert raw == "cheapllm|1|sk-live-1\n"
    creds = store_paths.credentials.read_text(encoding="utf-8")
    assert creds == "cheapllm|1|a@x.test|pw1\n"
    assert not store_paths.output.exists()
    assert store.max_assigned_index(
        str(store_paths.providers_output),
        str(store_paths.providers_counter)) == 1


def test_add_refuses_an_invalid_key(monkeypatch, store_paths):
    tool = _tool()
    monkeypatch.setattr(tool, "_instance", lambda slug: _StubProvider("invalid"))
    monkeypatch.setattr(tool.sys, "argv", [
        "provider_keys", "add", "--provider=cheapllm", "--key=sk-dead",
    ])

    assert tool.main() == 1
    assert not store_paths.providers_output.exists()
    assert not store_paths.providers_counter.exists()


def test_add_refuses_an_unreachable_key(monkeypatch, store_paths):
    tool = _tool()
    monkeypatch.setattr(tool, "_instance",
                        lambda slug: _StubProvider("transport_error"))
    monkeypatch.setattr(tool.sys, "argv", [
        "provider_keys", "add", "--provider=cheapllm", "--key=sk-unknown",
    ])

    assert tool.main() == 1
    assert not store_paths.providers_output.exists()


def test_add_dedupes_an_existing_key(monkeypatch, store_paths):
    tool = _tool()
    store_paths.providers_output.write_text(
        "cheapllm|sk-live-1|a@x.test|pw1\n", encoding="utf-8")
    monkeypatch.setattr(tool, "_instance", lambda slug: _StubProvider("valid"))
    monkeypatch.setattr(tool.sys, "argv", [
        "provider_keys", "add", "--provider=cheapllm", "--key=sk-live-1",
    ])

    assert tool.main() == 0
    assert store_paths.providers_output.read_text(
        encoding="utf-8").count("sk-live-1") == 1


def test_probe_reports_invalid_rows(monkeypatch, store_paths):
    tool = _tool()
    store_paths.providers_output.write_text(
        "cheapllm|sk-live-1|a@x.test|pw1\n"
        "cheapllm|sk-dead-2|b@x.test|pw2\n",
        encoding="utf-8")
    monkeypatch.setattr(tool, "_instance", lambda slug: _StubProvider("invalid"))
    monkeypatch.setattr(tool.sys, "argv", ["provider_keys", "probe"])

    assert tool.main() == 1