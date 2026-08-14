# ADR 0005: Sales remain authoritative at the branch

- Status: accepted
- Date: 2026-08-14

## Decision

Treat the synthetic branch sales and payment transaction as authoritative.
Atomically emit `sale_recorded` and `payment_recorded` events beside it. Build
central sales and inventory projections only in shadow mode and compare totals
deterministically.

A correction emits `sale_voided`, retains the original sale/payment, and adds a
compensating inventory movement. Payment method and amount have no update path.

## Consequences

Partitions do not block branch sales. A central discrepancy is visible in the
comparison and cannot rewrite branch history. No authority switch is attempted
without real assets, an observation period, and explicit approval.

