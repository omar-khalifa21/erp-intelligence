# ADR 0007: Authenticated encrypted backups and event-log rebuild

- Status: accepted
- Date: 2026-08-14

## Decision

Create consistent SQLite backup images through the database backup API and
encrypt/authenticate them with Fernet using an operator-supplied key. Store a
sidecar ciphertext checksum and metadata but never the key.

Independently rebuild a new central database by replaying accepted events in
authoritative central order. Compare deterministic request, dispatch,
inventory, sale, and payment projection snapshots.

## Consequences

Backup restoration and logical projection recovery are separately testable.
The local key is ephemeral; real key custody, backup storage, scheduling, and
retention require the deployment platform and explicit operational ownership.

