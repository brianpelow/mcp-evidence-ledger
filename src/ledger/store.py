"""The append-only ledger store: real local state on disk.

The ledger is a JSONL file -- one record per line -- chosen deliberately over a
binary store so the audit trail is human-inspectable. You can `cat` a ledger and
read every action an agent took. A sidecar `.head` file records the last sequence
and hash the store wrote. The log is the authority for appends; the sidecar is a
second witness, which is what makes removal of the newest records visible.

The store exposes append and read. It deliberately exposes NO update and NO
delete: append-only is the integrity guarantee. If a record is altered or
removed by editing the file directly -- outside this store -- the verifier
detects it. That is the point, not a weakness.

Concurrency note: appends take an exclusive lock on a `.lock` file so two writers
cannot interleave and fork the chain. This is a local-state tool, not a
distributed ledger; the lock covers the single-host multi-process case.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from ledger.record import GENESIS_HASH, Record


class LedgerIntegrityError(Exception):
    """The log does not match what the store last wrote. Appending would hide it."""


@contextmanager
def _exclusive(path: Path) -> Iterator[None]:
    """Hold an exclusive lock on `path` across processes on one host."""
    with open(path, "a+b") as fh:
        if os.name == "nt":
            import msvcrt

            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)
            try:
                yield
            finally:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


@dataclass
class Head:
    """The current tip of the chain."""

    seq: int          # sequence of the last record, -1 if empty
    head_hash: str    # hash of the last record, GENESIS_HASH if empty

    @property
    def is_empty(self) -> bool:
        return self.seq < 0


class LedgerStore:
    """Append-only, hash-chained ledger persisted as JSONL + a head sidecar."""

    def __init__(self, path: str | Path) -> None:
        self._path = Path(path)
        self._head_path = self._path.with_suffix(self._path.suffix + ".head")
        self._lock_path = self._path.with_suffix(self._path.suffix + ".lock")

    # --- head management ---------------------------------------------------

    def _read_head(self) -> Head:
        if not self._head_path.exists():
            # Sidecar missing: rebuild from the log rather than assuming empty.
            # A deleted sidecar must never silently reset the head, or an agent
            # could append a forked chain from genesis.
            return self._rebuild_head()
        try:
            data = json.loads(self._head_path.read_text(encoding="utf-8"))
            return Head(seq=data["seq"], head_hash=data["head_hash"])
        except Exception:
            # Head is a cache; if it is corrupt, rebuild from the log.
            return self._rebuild_head()

    def sidecar(self) -> Head | None:
        """The last head this store wrote, or None if the sidecar is missing or unreadable."""
        try:
            data = json.loads(self._head_path.read_text(encoding="utf-8"))
            return Head(seq=int(data["seq"]), head_hash=str(data["head_hash"]))
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def _write_head(self, head: Head) -> None:
        self._head_path.write_text(
            json.dumps({"seq": head.seq, "head_hash": head.head_hash}),
            encoding="utf-8",
        )

    def _rebuild_head(self) -> Head:
        """Read the head from the log's last line, seeking from the end of the file."""
        if not self._path.exists():
            return Head(seq=-1, head_hash=GENESIS_HASH)
        with open(self._path, "rb") as f:
            position = f.seek(0, os.SEEK_END)
            tail = b""
            while position > 0 and b"\n" not in tail.strip():
                step = min(4096, position)
                position -= step
                f.seek(position)
                tail = f.read(step) + tail
        last = tail.strip().rsplit(b"\n", 1)[-1]
        if not last:
            return Head(seq=-1, head_hash=GENESIS_HASH)
        rec = json.loads(last)
        return Head(seq=rec["seq"], head_hash=rec["record_hash"])

    def _head_for_append(self) -> Head:
        """The head to chain from.

        The log decides. If the sidecar is behind it, a previous writer stopped
        between the two writes and the log is right. If the sidecar is ahead, or
        disagrees about the same record, the log was changed outside the store,
        and appending would bury the evidence.
        """
        log_head = self._rebuild_head()
        seen = self.sidecar()
        if seen is not None and (
            seen.seq > log_head.seq
            or (seen.seq == log_head.seq and seen.head_hash != log_head.head_hash)
        ):
            raise LedgerIntegrityError(
                f"the store last wrote seq {seen.seq}, but the log now ends at seq "
                f"{log_head.seq} or its last record differs; run verify before appending"
            )
        return log_head

    # --- append ------------------------------------------------------------

    def append(self, actor: str, action: str, target: str, details: dict,
               timestamp: str | None = None) -> Record:
        """Append a new evidence record and return it with its receipt hash."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with _exclusive(self._lock_path):
            head = self._head_for_append()
            record = Record.create(
                seq=head.seq + 1,
                actor=actor,
                action=action,
                target=target,
                details=details,
                prev_hash=head.head_hash,
                timestamp=timestamp,
            )
            line = json.dumps(record.to_dict(), sort_keys=True, separators=(",", ":"))
            with open(self._path, "a", encoding="utf-8", newline="\n") as f:
                f.write(line + "\n")
                f.flush()
                os.fsync(f.fileno())
            self._write_head(Head(seq=record.seq, head_hash=record.record_hash))
        return record

    # --- read --------------------------------------------------------------

    def read_all(self) -> list[Record]:
        """Read every record in order. Used by verify and query."""
        if not self._path.exists():
            return []
        records: list[Record] = []
        with open(self._path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    records.append(Record.from_dict(json.loads(line)))
        return records

    def get(self, seq: int) -> Record | None:
        for rec in self.read_all():
            if rec.seq == seq:
                return rec
        return None

    def head(self) -> Head:
        return self._read_head()

    @property
    def path(self) -> Path:
        return self._path