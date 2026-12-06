# language: Python, file: tests/test_engine_commit.py
"""Commit order: out-of-order completion must still produce in-order lines."""

from reghub import store
from reghub.engine import CommitBuffer


def _lines():
    return store.parse_output_rows()


def test_rows_commit_in_account_number_order(store_paths):
    buffer = CommitBuffer(1)
    buffer.add(2, "k2|b@x.test|pw")
    buffer.add(3, "k3|c@x.test|pw")

    # Account 1 has not landed yet, so nothing may be written.
    assert not store_paths.output.exists()

    buffer.add(1, "k1|a@x.test|pw")

    assert [row["api_key"] for row in _lines()] == ["k1", "k2", "k3"]
    assert buffer.written == 3
    assert buffer.gaps == 0


def test_a_killed_slot_becomes_a_gap_not_a_stall(store_paths):
    buffer = CommitBuffer(1)
    buffer.add(2, "k2|b@x.test|pw")

    buffer.kill(1)
    buffer.add(3, "k3|c@x.test|pw")

    assert [row["api_key"] for row in _lines()] == ["k2", "k3"]
    assert buffer.gaps == 1
    assert buffer.written == 2
    # The hole is recorded so `key_api_1` is never minted again.
    assert int(store_paths.counter.read_text(encoding="utf-8")) == 3


def test_drain_flushes_whatever_is_left(store_paths):
    buffer = CommitBuffer(1)
    buffer.add(5, "k5|e@x.test|pw")

    buffer.drain()

    assert [row["n"] for row in _lines()] == [1]
    assert _lines()[0]["api_key"] == "k5"
    assert buffer.written == 1
    assert int(store_paths.counter.read_text(encoding="utf-8")) == 5


def test_buffer_starts_at_the_resumed_number(store_paths):
    store.append_output("k1|a@x.test|pw")
    buffer = CommitBuffer(store.next_output_index())

    buffer.add(2, "k2|b@x.test|pw")

    assert [row["api_key"] for row in _lines()] == ["k1", "k2"]