# SugarMesh deterministic simulator report

> Synthetic isolated SQLite evidence only; no production system was tested.

Result: **15/15 scenarios passed**.

| Scenario | Seed | Result | Observations |
|---|---:|---|---|
| long_partition | 0 | pass | `{"accepted_events":82,"converged":true,"offline_business_commands":42}` |
| lost_ack_duplicate | 0 | pass | `{"delivery_attempts":2,"duplicate_safe":true,"logical_events":1}` |
| reordered_delivery | 0 | pass | `{"converged":true,"projected_requests":3,"reorder_rejections":2}` |
| crash_and_restart | 0 | pass | `{"restart_converged":true,"rolled_back_partial_commit":true,"simulated_crash":true}` |
| clock_skew | 0 | pass | `{"clock_skew_days":60,"sequence_order_preserved":true}` |
| schema_mismatch | 0 | pass | `{"accepted_events":0,"rejected_visible":true}` |
| transfer_and_adjustment | 0 | pass | `{"movements":5,"silent_merges":0,"visible_conflicts":1}` |
| seeded_random_11 | 11 | pass | `{"accepted_events":32,"commands":20,"converged":true,"projected_requests":8}` |
| seeded_random_23 | 23 | pass | `{"accepted_events":36,"commands":20,"converged":true,"projected_requests":4}` |
| seeded_random_37 | 37 | pass | `{"accepted_events":31,"commands":20,"converged":true,"projected_requests":9}` |
| seeded_random_51 | 51 | pass | `{"accepted_events":32,"commands":20,"converged":true,"projected_requests":8}` |
| seeded_random_73 | 73 | pass | `{"accepted_events":29,"commands":20,"converged":true,"projected_requests":11}` |
| seeded_random_101 | 101 | pass | `{"accepted_events":36,"commands":20,"converged":true,"projected_requests":4}` |
| seeded_random_131 | 131 | pass | `{"accepted_events":33,"commands":20,"converged":true,"projected_requests":7}` |
| seeded_random_173 | 173 | pass | `{"accepted_events":34,"commands":20,"converged":true,"projected_requests":6}` |

## Limitations

The simulator validates protocol and business invariants against synthetic SQLite
replicas. It does not validate app/database integration or real device security,
network throughput, deployment, operator behavior, or production recovery.
