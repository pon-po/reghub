# language: Python, file: tests/test_cli.py
"""CLI contract: `python register.py <count> [workers] [--provider=slug]`."""

import pytest

from reghub import cli
from reghub.providers.tokenharbor import TokenHarborProvider


def test_usage_lists_the_available_plugins():
    usage = cli._usage()
    assert "--provider=<slug>" in usage
    assert "tokenharbor" in usage


def test_resolve_provider_returns_the_class():
    assert cli._resolve_provider("tokenharbor") is TokenHarborProvider


def test_unknown_provider_stops_before_any_network(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["register.py", "1", "--provider=nope"])

    assert cli.main() == 2
    assert "nope" in capsys.readouterr().err


def test_count_must_be_a_positive_integer(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["register.py", "0"])

    assert cli.main() == 2
    assert "count must be" in capsys.readouterr().err


def test_missing_count_prints_usage(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["register.py"])

    assert cli.main() == 2
    assert "usage:" in capsys.readouterr().err


def test_provider_flag_does_not_shift_the_positional_args(monkeypatch, capsys):
    """`--provider=` must not be parsed as the worker count."""
    monkeypatch.setattr(
        "sys.argv", ["register.py", "5", "--provider=nope", "--workers=2"])

    assert cli.main() == 2
    err = capsys.readouterr().err
    assert "count must be" not in err