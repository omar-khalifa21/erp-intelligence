# Shadow rollout plan

Status: planned only; not executed.

## Entry gates

1. Pin and audit the real POS/backend revisions and schemas.
2. Complete an additive migration dry run against an anonymized restored copy.
3. Demonstrate encrypted backup restoration and data export in the target
   environment.
4. Configure real device identity, revocation, TLS, rate limits, secret custody,
   metrics, alerts, and on-call ownership.
5. Train one designated operator using the operator guide.

## Shadow sequence

1. Enable stock-request event emission for a non-production branch.
2. Keep the existing workflow authoritative; SugarMesh writes shadow state only.
3. Exercise disconnect, ambiguous retry, rejected schema, and reconciliation.
4. Export and investigate every discrepancy. Add anonymized regressions.
5. Observe for an explicitly agreed period and record actual metrics without
   extrapolation.

## Authority gate

Changing one workflow from shadow to authoritative requires explicit user
approval after a reviewed evidence packet, successful restore drill, operator
sign-off, rollback rehearsal, and no unexplained discrepancy. This repository
does not grant or imply that approval.

