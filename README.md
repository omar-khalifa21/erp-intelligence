# SugarMesh

SugarMesh is an offline-first synchronization layer for a production kitchen
and two shops about 30 km apart. A shop must keep recording supported sales and
stock requests during an internet outage, then synchronize without duplicate
logical transactions or silent inventory changes when connectivity returns.

The supplied workspace contained no existing Flutter POS, FastAPI service,
database schema, deployment, or production fixture. This implementation uses
isolated SQLite replicas and synthetic data. It has **not** been integrated,
deployed, observed by real operators, or made authoritative.

## Business and delivery invariants

- A local business write and outbox event commit in one transaction.
- Transport is at least once; stable identities and constraints provide
  exactly-once logical application.
- Sales and payments are immutable. Corrections are linked compensating events.
- Dispatch cannot exceed approval; each dispatch is received at most once.
- Inventory is an append-only branch-owned movement ledger, not last-write-wins.
- Receipt mismatch remains an unresolved, auditable reconciliation conflict.
- Device time never resolves financial or inventory conflicts.
- Replaying the accepted event log reproduces the same projections.

The complete list and examples are in
[business invariants](docs/business-invariants.md).

## Architecture and synchronization

```text
branch SQLite                 central gateway / SQLite model
--------------                ------------------------------
business transaction
  + immutable outbox   --->   authorize device/role
                              verify schema/checksum/sequence
retry after ambiguity  --->   deduplicate stable identity
                              store accepted event + projection atomically
persist acknowledgement <--- per-event accepted/duplicate/rejected result
persist inbound event   <--- versioned central event in bounded cursor batch
apply idempotently
advance cursor after commit
```

The code is separated into versioned domain contracts, branch/central database
boundaries, gateway, branch client, reconciliation, simulator, observability,
and recovery modules. A future Flutter/FastAPI/PostgreSQL integration must use
the adapters and additive migration gates in the
[migration plan](docs/migration-plan.md); the existing applications must not be
rewritten from assumptions.

## Setup and verification

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
powershell -ExecutionPolicy Bypass -File tools/verify.ps1
```

Individual commands:

```powershell
python -m pytest
python -m ruff check .
python -m mypy sugarmesh
python -m sugarmesh.simulator --work artifacts/simulator `
  --output artifacts/simulator-report
```

No production migration command is provided. Follow the backup, restored-copy,
dry-run, shadow, and approval gates in the migration plan.

## Measured simulator results

The committed report is generated from raw scenario output, not hand-entered
claims: **15/15 scenarios passed**.

| Evidence | Measured result |
|---|---:|
| Long-partition business commands | 42 |
| Events accepted after reconnection | 82 |
| Ambiguous delivery attempts / logical event | 2 / 1 |
| Reordered events visibly rejected before recovery | 2 |
| Clock-skew span with sequence order preserved | 60 days |
| Transfer/adjustment movements | 5 |
| Visible receipt conflicts / silent merges | 1 / 0 |
| Seeded randomized runs | 8 |

See the [generated report](research/simulator-v1/report.md) and
[raw results](research/simulator-v1/raw-results.json).

## Security and operations

The local gateway models per-device branch/role authorization and revocation,
checksums, schema and sequence checks, bounded batches, and redacted correlated
trace records. It does not implement TLS termination, credential custody, key
rotation, or a production identity provider; see the
[threat model](docs/threat-model.md).

Operational material:

- [Branch incident runbook](docs/operations/branch-incident-runbook.md)
- [Central incident runbook](docs/operations/central-incident-runbook.md)
- [Dashboard and alerts](docs/operations/dashboard-and-alerts.md)
- [Encrypted backup and restore](docs/operations/backup-and-restore.md)
- [Shadow rollout plan](docs/deployment/shadow-rollout.md)
- [Operator guide](docs/deployment/operator-guide.md)
- [Rollback and data export](docs/deployment/rollback-and-export.md)

## Limitations and rollout status

- Synthetic SQLite tests do not validate Flutter, FastAPI, PostgreSQL, or real
  authentication integration.
- No anonymized realistic migration fixture was supplied.
- Local scenarios do not establish network capacity or production reliability.
- Backup keys are ephemeral in tests; real key custody and storage are absent.
- No operator has been trained and no real feedback has been collected.
- No shadow or authoritative deployment has occurred.

All locally testable phases through observability and recovery are verified.
Controlled rollout remains externally blocked and requires the real systems,
backup, non-production environment, operator, observation period, and explicit
approval.

## Project history

SugarMesh's initial offline synchronization model, recovery tooling, and seeded failure simulations were developed and verified in August 2026. The implementation and its generated local evidence were organized for clean GitHub publication later that month.
