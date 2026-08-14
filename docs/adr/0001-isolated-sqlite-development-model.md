# ADR 0001: Isolated SQLite replicas for the development model

- Status: accepted
- Date: 2026-08-14

## Decision

Build the protocol and invariants against separate SQLite branch and central
replicas with synthetic data. Keep persistence and command boundaries explicit
so the real branch database and PostgreSQL service can be adapted later.

## Rationale

No existing application or database was supplied. Inventing its schema or
claiming integration would be unsafe. SQLite provides transactional behavior
and constraint tests without touching external data.

## Consequences

Protocol correctness can be simulated locally. PostgreSQL-specific concurrency,
real authentication, Flutter integration, and deployment remain external gates.

