# Dashboard and alerts

The local status snapshot exposes branch sync age, outbox depth, rejected
outbox events, central rejection count, unresolved conflicts, projection lag,
inbound cursor, and last error.

Alerts are raised for a growing unsent queue, prolonged disconnect, repeated
rejection, sequence gap, and unresolved reconciliation. Thresholds must be
calibrated from real shadow traffic; local defaults are demonstrations, not
production service-level objectives.

