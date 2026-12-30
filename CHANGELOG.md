# Changelog

## 2026-12-30

### Fixed
- **Removing the newest records went unnoticed.** `verify` now compares the log with the last record the store wrote.
- `verify` exits 1 when the ledger does not verify. It used to exit 0.
- Appends take the exclusive lock the documentation promised. Two writers could fork the chain.
- A crash between writing a record and its head file no longer forks the chain.
- An unreadable line is reported as tampering instead of stopping the command.

### Added
- README section on what `verify` can and cannot see.

### Security
- GitHub Actions are pinned to commit hashes, and workflows run with read-only tokens unless a job needs more.
- The dependency lock file is committed, checked in CI and refreshed.

## [Unreleased]

### Added
- README: what the hash chain does not prove. The actor field is asserted by the calling agent; the chain guarantees integrity, not identity.
- A test that documents it: a record naming an actor who never acted verifies like any other.

## [0.1.0] - 2026-08-03

### Added
- Hash-chained evidence record with canonical, deterministic serialization
- Append-only JSONL store with a self-healing head sidecar (real local state)
- Chain verifier that pinpoints the first broken record and its cause
- Query, stats, and an optional governance-concern annotation layer
- MCP server exposing five tools (append, verify, get, query, stats) over stdio
- CLI for human inspection and verification
- Two runnable demo specs, including live tamper detection
- 27 tests, all offline
