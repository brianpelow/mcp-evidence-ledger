"""The append-only store on real (temp) local state."""

from __future__ import annotations

import multiprocessing

import pytest

from ledger.store import LedgerIntegrityError, LedgerStore
from ledger.verify import verify_store


@pytest.fixture
def store(tmp_path):
    return LedgerStore(tmp_path / "test.ledger.jsonl")


def test_append_returns_chained_records(store):
    r0 = store.append("a", "deploy", "svc", {})
    r1 = store.append("a", "rollback", "svc", {})
    assert r0.seq == 0 and r1.seq == 1
    assert r1.prev_hash == r0.record_hash


def test_persists_across_reopen(store, tmp_path):
    store.append("a", "act", "t", {})
    store.append("a", "act", "t", {})
    reopened = LedgerStore(tmp_path / "test.ledger.jsonl")
    assert len(reopened.read_all()) == 2


def test_head_tracks_tip(store):
    store.append("a", "act", "t", {})
    r1 = store.append("a", "act", "t", {})
    assert store.head().seq == 1
    assert store.head().head_hash == r1.record_hash


def test_head_rebuilds_if_sidecar_deleted(store):
    store.append("a", "act", "t", {})
    r1 = store.append("a", "act", "t", {})
    store._head_path.unlink()  # simulate lost sidecar
    # Reading head should rebuild from the log
    assert store.head().head_hash == r1.record_hash


def test_empty_ledger_reads_empty(store):
    assert store.read_all() == []
    assert store.head().is_empty


def test_get_by_seq(store):
    store.append("a", "first", "t", {})
    store.append("a", "second", "t", {})
    assert store.get(1).action == "second"
    assert store.get(99) is None


def test_the_raw_file_is_human_readable_jsonl(store, tmp_path):
    store.append("agent-a", "deploy", "svc-x", {"env": "prod"})
    text = (tmp_path / "test.ledger.jsonl").read_text(encoding="utf-8")
    assert '"action":"deploy"' in text
    assert text.count("\n") == 1  # one record, one line


def test_append_refuses_a_truncated_log(store, tmp_path):
    for n in range(3):
        store.append("a", "act", "t", {"n": n})
    path = tmp_path / "test.ledger.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    with pytest.raises(LedgerIntegrityError):
        store.append("a", "act", "t", {})


def test_append_recovers_from_a_stale_sidecar(store):
    """A crash between the log write and the sidecar write must not fork the chain."""
    store.append("a", "act", "t", {})
    stale = store._head_path.read_text(encoding="utf-8")
    store.append("a", "act", "t", {})
    store._head_path.write_text(stale, encoding="utf-8")
    assert store.append("a", "act", "t", {}).seq == 2
    assert verify_store(store).ok


def _append_many(path, count):
    s = LedgerStore(path)
    for n in range(count):
        s.append("a", "act", "t", {"n": n})


def test_concurrent_writers_do_not_fork_the_chain(tmp_path):
    path = tmp_path / "shared.jsonl"
    workers = [multiprocessing.Process(target=_append_many, args=(path, 20)) for _ in range(4)]
    for w in workers:
        w.start()
    for w in workers:
        w.join()
    result = verify_store(LedgerStore(path))
    assert result.ok, result.summary()
    assert result.records_checked == 80


def test_long_records_are_read_back_from_the_tail(store):
    store.append("a", "act", "t", {"blob": "x" * 20000})
    assert store.append("a", "act", "t", {"blob": "y" * 20000}).seq == 1
    assert verify_store(store).ok
