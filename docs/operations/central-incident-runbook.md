# Central sync incident runbook

1. Put ingestion in maintenance mode; branches continue offline.
2. Capture queue, rejection, conflict, projection-lag, and backup-age metrics.
3. Verify the most recent encrypted backup checksum and restore it into an
   isolated database before considering production recovery.
4. Rebuild projections from accepted events and compare deterministic snapshots.
5. Do not delete accepted/rejected events to make dashboards green.
6. Resume ingestion in shadow mode, observe retries and gaps, and roll back if
   cursor or projection invariants fail.

