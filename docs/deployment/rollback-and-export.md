# Rollback and data export procedure

Status: locally specified; target-environment rehearsal pending.

## Rollback

1. Stop new SugarMesh ingestion; do not delete local queues.
2. Keep or restore the existing POS/backend authoritative path.
3. Capture encrypted backups, status snapshots, cursor values, accepted events,
   rejections, conflicts, and software revisions.
4. Restore the last verified backup into an isolated target and rebuild
   projections from accepted events.
5. Compare deterministic snapshots and existing authoritative reports.
6. Resume only in shadow mode after the cause and every discrepancy are known.

## Data export

Export immutable accepted/rejected event envelopes, projection snapshots,
device/cursor status, reconciliation conflicts, and backup manifests. Encrypt
the export, restrict access, and redact customer/payment details from diagnostic
copies. Include SHA-256 checksums and schema/software versions.

An actual export tool must be adapted to the supplied schemas and privacy
policy. Do not point the synthetic SQLite scripts at a production database.

