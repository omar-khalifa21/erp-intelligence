# ADR 0002: At-least-once transport with logical idempotency

- Status: accepted
- Date: 2026-08-14

## Decision

Commit each supported branch business write and its immutable outbox event in
one SQLite transaction. Send events in device sequence order. The central
gateway deduplicates event IDs, device sequence numbers, and branch source
commands before projecting an accepted event transactionally.

## Consequences

An acknowledgement may be lost and the branch may safely send the event again.
The transport is explicitly at least once; uniqueness constraints and stable
identity provide exactly-once logical application. A sequence gap or conflicting
identity is visible as a rejection rather than silently merged.

