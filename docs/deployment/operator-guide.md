# Operator guide for shadow mode

## Read sync state

- Outbox depth: locally committed events awaiting durable acknowledgement.
- Sync age: time since the last successful round.
- Rejected event: retained event that requires a reason-specific response.
- Conflict: business facts that cannot be safely merged automatically.
- Projection lag: local sequence distance from the acknowledged cursor.

## Safe actions

Continue supported local work during a disconnect. Record event IDs and reasons
when escalating. Retry normal transient failures in bounded batches. Use the
reconciliation view for a receipt mismatch and preserve both quantities.

## Never do

Do not delete outbox/inbox rows, edit sequence numbers, change payment data,
replace an event ID, resolve inventory by device clock, share credentials in
logs/chat, or mark a conflict resolved without an authorized audited action.

Training is not complete until a real operator performs the shadow exercises
and signs the local operating procedure. No such training has occurred here.

