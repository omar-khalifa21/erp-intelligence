# Branch sync incident runbook

1. Keep the POS operating locally; do not delete or edit outbox rows.
2. Record the displayed branch/device identity, outbox depth, oldest sync age,
   rejection reason, and current shift.
3. Check local network and device revocation without rotating credentials in
   an untrusted channel.
4. Export a redacted status snapshot. Do not export customer/payment payloads
   into chat or logs.
5. If a sequence gap or schema rejection persists, stop retries for that device
   and escalate with the immutable event IDs. Never renumber events manually.
6. After service returns, drain bounded batches and verify outbox depth reaches
   zero or that every rejected event is visible for reconciliation.

