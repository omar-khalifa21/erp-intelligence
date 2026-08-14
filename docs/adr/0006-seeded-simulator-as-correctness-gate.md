# ADR 0006: Seeded simulator as a local correctness gate

- Status: accepted
- Date: 2026-08-14

## Decision

Exercise independent branch and central SQLite replicas through named failure
scenarios and seeded random command sequences. Persist only deterministic
observations and generate the Markdown report directly from raw JSON results.

The gate includes long partition, lost acknowledgement, duplicate retry,
reordered delivery, transaction crash/rollback, process and database restart,
clock skew, schema mismatch, concurrent transfers, adjustment, discrepancy,
and eight randomized seeds.

## Consequences

Protocol regressions produce a reproducible local failure. This does not model
real network throughput, PostgreSQL concurrency, device security, operator
behavior, or production deployment; those remain explicit external gates.

