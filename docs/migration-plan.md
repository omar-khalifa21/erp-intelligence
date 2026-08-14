# Migration and compatibility plan

## Gate 1: asset delivery and backup

Obtain the real repositories, schema dumps, role matrix, deployment topology,
an anonymized realistic fixture, and a tested backup. Pin revisions and record
checksums. No migration is run against production during development.

## Gate 2: dry-run mapping

Map existing sale, payment, shift, product, inventory, request, and user keys to
versioned SugarMesh contracts. Run additive migrations against a restored copy:
outbox, inbox, device sequence, sync cursor, accepted-event, rejection, and
shadow-projection tables. Record row counts and rollback SQL.

## Gate 3: development adapter

Wire only the stock-request command to the transactional outbox. Exercise
ambiguous timeout, duplicate delivery, rejection, and cursor resumption in an
isolated environment. Existing POS behavior remains authoritative.

## Gate 4: shadow sales

Emit immutable events beside current sales without changing their success path.
Rebuild shadow projections and compare every discrepancy with existing reports
for an agreed observation period.

## Gate 5: controlled authority

After backup restoration, data export, operator training, monitoring, and
rollback are demonstrated, request explicit approval for one workflow in a
non-production or shadow environment. Production authority is not part of the
current local implementation.

