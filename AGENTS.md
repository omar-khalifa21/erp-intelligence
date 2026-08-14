# SugarMesh — Codex Implementation Contract

## Purpose

Build SugarMesh: an offline-first synchronization layer for Sugar's kitchen and two shops. Each location must continue operating during internet outages and reconcile sales, inventory movements, and kitchen requests safely when connectivity returns.

This system touches real inventory and money. Correctness, recoverability, and understandable operational behavior take priority over clever distributed-systems techniques.

The existing Sugar POS and backend are assets. Integrate with them through explicit boundaries; do not rewrite working applications without a demonstrated need.

This file is the implementation authority for the repository. Read the entire repository and any more specific `AGENTS.md` files before changing code.

## Working rules

1. Map the current Flutter POS, FastAPI backend, PostgreSQL/SQLite schemas, deployment, and branch workflows before changing data flow.
2. Preserve real business behavior and user changes. Create migrations and adapters rather than destructive rewrites.
3. Keep `docs/implementation-status.md` and a business-invariant document current.
4. Record material design decisions in `docs/adr/`.
5. Never run experimental migration or reconciliation logic against production data without an explicit backup, dry run, and user approval.
6. Never fabricate deployment status, transaction volume, users, outage results, or business impact.
7. Do not use last-write-wins for money, sales, or stock quantities.
8. Every synchronization handler must be idempotent and safe under duplicate delivery.
9. Build a simulator before attempting live multi-branch rollout.
10. Do not mention employers, applications, or recruiting goals in repository documentation.

## Business context

- One kitchen acts as the production hub.
- Two shops are roughly 30 km apart.
- Shops must sell while disconnected.
- Each shop has its own operational inventory.
- Shops request stock from the kitchen.
- The kitchen dispatches stock and the receiving shop confirms receipt.
- Connectivity can be intermittent; reconnection may deliver duplicated or reordered data.
- Sales, payments, reservations, shifts, and inventory adjustments must remain auditable.

Validate this context against the current application and document any differences before implementation.

## Version 1 scope

### Included

- Local-first branch writes.
- Immutable business events with globally unique identifiers.
- Transactional outbox and inbox.
- Incremental bidirectional synchronization.
- Idempotent processing and replay.
- Explicit conflict semantics by data type.
- Kitchen request, dispatch, and receipt workflow.
- Reconciliation and operational status views.
- Network/failure simulator.
- Audit log, metrics, alerts, backup, and recovery procedures.
- Shadow-mode deployment before authoritative use.

### Excluded initially

- General-purpose ERP functionality.
- Multi-company tenancy.
- Peer-to-peer networking between shops.
- Automatic destructive conflict resolution.
- Treating a generic CRDT library as a substitute for business invariants.
- Replacing the current POS UI unless required for sync status/reconciliation.

## Preferred architecture

```text
apps/
  existing-pos/          Existing Flutter application or adapter boundary
  admin-web/             TypeScript operational/reconciliation UI
services/
  central-api/           Existing FastAPI service, extended carefully
  sync-gateway/          Sync protocol and central ingestion
packages/
  contracts/             Versioned events and protocol schemas
  branch-sync/           Local outbox/inbox and sync client
  reconciliation/       Deterministic projections and conflict handling
  simulator/             Network, clock, duplicate, reorder, crash scenarios
docs/
  adr/
  business-invariants.md
  implementation-status.md
```

Prefer SQLite at a branch and PostgreSQL centrally when consistent with the current system. Reuse FastAPI, SQLAlchemy, Alembic, Flutter, and existing authentication. Use TypeScript for a new administration surface only if one does not already exist.

## Data model

Separate immutable events from rebuildable projections.

Every event must include:

- globally unique event ID;
- branch ID and device ID;
- branch-local monotonic sequence;
- event type and schema version;
- aggregate ID and aggregate version where applicable;
- occurred-at and recorded-at timestamps;
- actor and shift identity;
- idempotency key or source command ID;
- payload checksum;
- causation and correlation IDs;
- sync/reconciliation metadata outside the signed business payload.

Use database time for authoritative central ordering, but never assume device clocks are accurate enough to resolve financial or inventory conflicts.

Candidate business events include:

- `sale_recorded`;
- `sale_voided`;
- `payment_recorded`;
- `reservation_created`;
- `stock_received_from_kitchen`;
- `stock_adjusted`;
- `transfer_requested`;
- `transfer_approved`;
- `transfer_dispatched`;
- `transfer_received`;
- `shift_opened` and `shift_closed`;
- master-data version events.

Finalize names only after mapping the existing schema and workflows.

## Business invariants

At minimum enforce and test:

- A recorded sale is immutable; correction occurs through a linked compensating event.
- A payment cannot silently change method or amount after recording.
- The same source command cannot produce two logical sales.
- A dispatch cannot exceed the approved transfer amount.
- A receipt references a real dispatch and cannot be counted twice.
- Branch inventory is owned by that branch while offline.
- Central reconciliation cannot rewrite branch history.
- Manager adjustments require actor, reason, and audit trail.
- Projection rebuild from the event log produces the same balances.
- Master-data changes are versioned and centrally authoritative.

Inventory is not a simple last-write-wins register. Prefer explicit branch allocation and append-only movements. If a bounded-counter or CRDT technique is introduced, write and test its mathematical invariants first.

## Sync protocol

Use a cursor/sequence-based protocol with bounded batches.

The branch client must:

1. commit the local business write and outbox record in one transaction;
2. continue operating without network access;
3. send unsynchronized events in branch sequence order;
4. retry safely after ambiguous timeout;
5. receive per-event acknowledgement or rejection;
6. persist inbound events before applying them;
7. apply each inbound event idempotently;
8. advance its cursor only after durable application;
9. surface conflicts and stale schema conditions to an operator.

The central gateway must deduplicate by stable identity, validate branch/device authorization, verify sequence continuity, store raw accepted events, update projections transactionally, and return resumable acknowledgements.

Do not promise exactly-once transport. Design for at-least-once delivery and exactly-once logical application through idempotency and database constraints.

## Conflict strategy

Document behavior per field/aggregate category:

- Sales and payments: append-only plus compensating events.
- Inventory movements: branch-owned events and explicit transfers.
- Manual adjustments: never auto-merge competing adjustments; flag for reconciliation.
- Product/catalog data: central authority with version checks.
- Non-critical presentation preferences: last-write-wins may be acceptable if documented.
- Reservations: explicit ownership and conflict state when capacity cannot be guaranteed offline.

Every conflict must remain visible and auditable. Silent data loss is unacceptable.

## Simulator and verification

Build a deterministic simulator capable of running multiple branch replicas and a central service under:

- complete network partition;
- delayed delivery;
- duplicate requests/responses;
- message reordering;
- dropped acknowledgements;
- branch and central process crashes;
- database restart;
- device clock skew;
- concurrent transfers/adjustments;
- schema-version mismatch.

After every scenario, assert business invariants, projection convergence where expected, absence of duplicate logical transactions, and a complete audit trail.

Use seeded randomized/property-based scenarios in addition to named regression cases.

## Security and operations

- Use per-device identity and revocation.
- Encrypt traffic and protect local credentials using platform facilities.
- Authorize every event by branch, role, and event type.
- Rate-limit and bound batch sizes.
- Redact sensitive data from logs.
- Provide encrypted, tested backups and restoration instructions.
- Expose branch sync age, outbox depth, rejected events, conflicts, projection lag, and last successful backup.
- Alert on growing unsent queues, sequence gaps, repeated rejection, or prolonged disconnect.

## Implementation milestones

### Phase 0 — Current-system audit

- Map current tables, APIs, offline behavior, roles, and deployment.
- Document business invariants with concrete examples.
- Build a migration/compatibility plan.
- Run all existing tests and record baseline behavior.

### Phase 1 — Local event/outbox vertical slice

- Choose one low-risk workflow, preferably a stock request rather than payment.
- Write local domain change and outbox event atomically.
- Sync to a development central service.
- Deduplicate and acknowledge it.
- Project it centrally and expose status to the branch.

### Phase 2 — Robust protocol

- Add cursor resumption, batching, schema versioning, retries, and rejected-event handling.
- Add inbox processing for central-to-branch data.
- Add cryptographic checksums/signatures only with a documented threat model and correct key handling.

### Phase 3 — Inventory transfers

- Implement request, approval, dispatch, receipt, and discrepancy states.
- Enforce invariants with database constraints and domain tests.
- Add operator reconciliation without silent auto-correction.

### Phase 4 — Sales shadow projection

- Emit events from existing sales transactions without changing the current authoritative path.
- Rebuild shadow sales/inventory projections centrally.
- Compare them against existing reports and investigate every discrepancy.
- Do not switch authority until reconciliation remains correct under the agreed observation period.

### Phase 5 — Failure simulator

- Implement named and randomized failure scenarios.
- Test duplicates, reorder, clock skew, crashes, and long partitions.
- Produce a reproducible correctness report from raw scenario outputs.

### Phase 6 — Observability and recovery

- Add correlated traces, metrics, structured logs, dashboards, and alerts.
- Test backup restoration and projection rebuild.
- Write branch and central incident runbooks.

### Phase 7 — Controlled rollout

- Deploy to a non-production or shadow environment.
- Train one operator on sync state and reconciliation.
- Define rollback and data-export procedures.
- Collect real operational feedback without claiming business impact prematurely.
- Move one workflow to authoritative mode only with explicit user approval.

## Testing requirements

- Unit tests for business invariants and event schema evolution.
- Database tests for uniqueness, idempotency, and transactional outbox behavior.
- Contract tests between branch client and central gateway.
- Property-based tests for duplicate/reordered event sequences.
- Projection rebuild tests from an empty database.
- Migration tests using anonymized realistic fixtures.
- Failure tests for timeout after commit, crash between stages, and lost acknowledgement.
- Security tests for cross-branch event submission and revoked devices.

Every production discrepancy must become an anonymized regression fixture when possible.

## Repository presentation

The README must include:

- the actual kitchen/two-shop connectivity problem;
- business invariants and delivery semantics;
- architecture and sync sequence;
- deterministic simulator demonstration;
- setup and migration instructions;
- measured failure-test results generated by scripts;
- security model, operational runbook links, and limitations;
- truthful rollout status.

Do not expose real customer, employee, order, payment, or credential data in screenshots, fixtures, logs, or repository history.

## Definition of done

SugarMesh version 1 is complete only when:

- a branch can create supported transactions throughout a simulated long partition;
- synchronization resumes without duplicate logical events after ambiguous retries;
- projection rebuild reproduces expected balances;
- inventory transfers obey request/dispatch/receipt invariants;
- conflicting or invalid events remain visible and auditable;
- simulator scenarios pass under duplication, reorder, crashes, and clock skew;
- backup restoration and operational rollback are tested;
- production rollout, if any, follows shadow mode and explicit approval;
- all reported results come from reproducible scripts or documented real observations.

## First instruction to Codex

Start with Phase 0. Inspect the current Sugar applications and databases. Write `docs/architecture/current-state.md`, `docs/business-invariants.md`, `docs/migration-plan.md`, and `docs/implementation-status.md`. Then define the smallest stock-request synchronization vertical slice. Do not modify production data or rewrite the existing POS.

