# Business invariants

## Identity and audit

1. One source command produces at most one logical business event.
2. Branch sequence numbers increase monotonically per device and never resolve
   business conflicts by wall-clock order.
3. Accepted history is append-only. Corrections use linked compensating events.
4. Every manager adjustment records actor, reason, shift, causation, and audit
   metadata.

## Stock requests and transfers

1. A request begins at a shop and is approved by the kitchen.
2. Total dispatch quantity cannot exceed approved quantity.
3. A receipt references an existing dispatch and each dispatch is received at
   most once.
4. A discrepancy is explicit and never silently changes requested, approved,
   dispatched, or received quantities.
5. Each inventory movement belongs to exactly one branch ledger; central
   reconciliation cannot rewrite branch history.

Example: if shop A requests 20 units, the kitchen approves 15, and dispatches
10, a duplicate dispatch message still projects 10—not 20. If the shop reports
9 received, the one-unit discrepancy remains visible until an audited action.

## Sales and payments

1. A recorded sale is immutable and may be corrected only by a linked void.
2. Payment amount and method cannot be edited after recording.
3. A duplicate retry of the same sale command cannot create another sale.
4. Shadow projections never become authoritative without reconciliation and
   explicit approval.

## Rebuild

Replaying the immutable accepted event log into an empty projection must
produce the same balances and workflow states. Reordering transport delivery
must not change the result where causal prerequisites are satisfied; unmet
prerequisites remain rejected or pending and visible.

