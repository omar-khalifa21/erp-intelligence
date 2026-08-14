# ADR 0004: Append-only transfer movements and visible discrepancy

- Status: accepted
- Date: 2026-08-14

## Decision

Model approval, dispatch, and receipt as separate immutable events. Bound total
dispatch by approved quantity. Record a negative kitchen inventory movement on
dispatch and a positive shop movement for the quantity actually received.

Each dispatch accepts at most one receipt. If received quantity differs from
dispatch quantity, retain both measurements and create an unresolved
reconciliation conflict; do not change either side automatically.

## Consequences

Branch inventory ownership stays explicit and projection history is auditable.
Operators can see and resolve a mismatch through a future manager action rather
than losing it to last-write-wins behavior.

