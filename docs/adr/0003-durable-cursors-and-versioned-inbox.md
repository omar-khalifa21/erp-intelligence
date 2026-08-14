# ADR 0003: Durable cursors and persist-before-apply inbox

- Status: accepted
- Date: 2026-08-14

## Decision

Use bounded device-sequence batches for branch-to-central delivery and a
per-target central sequence for central-to-branch delivery. Persist an inbound
event before applying it, apply it in the same transaction, and advance the
cursor only after durable success.

Master data is centrally authoritative by explicit version. A stale version or
unsupported inbound event remains visible as an inbound conflict.

## Consequences

Both directions resume after restart. Duplicate delivery is harmless and gaps
stop cursor movement. Device clocks have no conflict-resolution authority.

