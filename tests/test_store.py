# language: Python, file: tests/test_store.py
"""`output.txt` contract: append-only, LF, monotonic numbering, old rows read."""

from reghub import config, store


def _rows():
    return store.parse_output_rows()


def test_append_output_is_append_only_lf(store_paths):
    store.append_output("1|k1")
    store.append_output("2|k2")

    raw = store_paths.output.read_bytes()
    assert raw == b"1|k1\n2|k2\n"
    assert b"\r" not in raw


def test_legacy_three_field_row_still_parses(store_paths):
    store_paths.output.write_text(
        "k1|a@x.test|pw1\n"
        "\n"
        "garbage-without-pipes\n"
        "k2|b@x.test|pw2|extra\n",
        encoding="utf-8",
    )

    rows = _rows()
    assert [r["n"] for r in rows] == [1, 2]
    assert rows[0] == {
        "index": 0, "n": 1, "api_key": "k1", "email": "a@x.test",
        "password": "pw1", "line": "k1|a@x.test|pw1",
    }
    # A fourth field is ignored, never re-joined into the password.
    assert rows[1]["password"] == "pw2"


def test_next_output_index_starts_at_one(tmp_path):
    assert store.next_output_index() == 1


def test_next_output_index_follows_line_count(store_paths):
    for n in range(1, 4):
        store.append_output(f"{n}|k{n}")
    assert store.next_output_index() == 4


def test_counter_survives_a_gap(store_paths):
    """A stranded account leaves a hole; the next number must not reuse it."""
    store.append_output("k1|a@x.test|pw")
    store.commit_index(5)

    assert store.max_assigned_index() == 5
    assert store.next_output_index() == 6


def test_commit_index_never_regresses(store_paths):
    store.commit_index(9)
    store.commit_index(3)
    assert store_paths.counter.read_text(encoding="utf-8").strip() == "9"


def test_append_does_not_touch_the_counter(store_paths):
    store.append_output("k1|a@x.test|pw")
    assert not store_paths.counter.exists()


def test_pending_rows_strip_bom_and_dedupe(store_paths):
    store_paths.pending.write_text(
        "\ufeffa@x.test|pw1\na@x.test|pw1\nb@x.test|pw2\n\n",
        encoding="utf-8",
    )
    assert store._pending_rows() == [("a@x.test", "pw1"), ("b@x.test", "pw2")]


def test_store_owns_the_only_row_append():
    """Every account row is written by one append with `newline=""`.

    The frozen format is LF-only, so the append is also the only place that
    sets `newline=""`; any second writer would announce itself here.  Other
    modules may append logs, the proxy archive or pending rows, but never a
    provider row.
    """
    import pathlib
    import re

    root = pathlib.Path(config.__file__).resolve().parent
    writers = []
    for path in root.rglob("*.py"):
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in re.finditer(r"open\([^)]*\"a\"[^)]*\)", text):
            if 'newline=""' in match.group(0):
                writers.append(path.name)

    assert writers == ["store.py"]